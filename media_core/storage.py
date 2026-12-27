import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid

BASE_TMP_DIR = "/tmp/my_media_studio" if os.environ.get("VERCEL") else ""
DOWNLOAD_FOLDER = os.path.join(BASE_TMP_DIR, "downloads") if BASE_TMP_DIR else "downloads"
SHORTS_FOLDER = os.path.join(BASE_TMP_DIR, "shorts") if BASE_TMP_DIR else "shorts"
OUTPUTS_FOLDER = os.path.join(BASE_TMP_DIR, "outputs") if BASE_TMP_DIR else "outputs"
UPLOADS_FOLDER = os.path.join(DOWNLOAD_FOLDER, "uploads")

JOB_ID_RE = re.compile(r"^[a-f0-9]{8}$")
LOCAL_ID_RE = re.compile(r"^[a-f0-9]{12}$")
LOCAL_THUMB_RE = re.compile(r"^([a-f0-9]{12})\.jpg$")
OUTPUT_FILE_RE = re.compile(r"^[A-Za-z0-9._-]+$")

ALLOWED_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
ALLOWED_AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".opus", ".wma"}
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff", ".tif"}
ALLOWED_SUB_EXTS = {".srt", ".vtt"}

MAX_AGE_SECONDS = 7200  # 2 hours

JOBS = {}
JOBS_LOCK = threading.Lock()


def ensure_folders():
    for folder in (DOWNLOAD_FOLDER, SHORTS_FOLDER, OUTPUTS_FOLDER, UPLOADS_FOLDER):
        os.makedirs(folder, exist_ok=True)


def format_timestamp(seconds):
    """Convert numeric seconds (including 0) into 'MM:SS' or 'HH:MM:SS'."""
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_duration(seconds):
    """Convert numeric seconds into 'MM:SS' or 'HH:MM:SS', or None if missing."""
    if not seconds:
        return None
    return format_timestamp(seconds)


def format_filesize(num_bytes):
    """Human-readable file size string."""
    size = float(max(0, num_bytes or 0))
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} GB"


def sanitize_filename(name, fallback="media"):
    """Make a safe single-segment filename base."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", (name or "").strip())
    cleaned = cleaned.strip(". ")[:80]
    return cleaned or fallback


def parse_timestamp(value):
    """Convert 'HH:MM:SS', 'MM:SS', or plain seconds (int/float) into float seconds."""
    value = (value or "").strip()
    if not value:
        return None
    parts = value.split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        raise ValueError(f"Invalid timestamp '{value}'. Use MM:SS, HH:MM:SS, or seconds.")
    if any(n < 0 for n in nums):
        raise ValueError(f"Invalid timestamp '{value}'. Negative values are not allowed.")
    if len(nums) == 1:
        return nums[0]
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    raise ValueError(f"Invalid timestamp '{value}'. Use MM:SS, HH:MM:SS, or seconds.")


def is_valid_job_id(job_id):
    return bool(job_id and JOB_ID_RE.fullmatch(job_id))


def is_safe_filename(filename):
    return bool(filename and ".." not in filename and OUTPUT_FILE_RE.fullmatch(filename))


def new_job_id():
    return uuid.uuid4().hex[:8]


def set_job(job_id, **updates):
    with JOBS_LOCK:
        if job_id not in JOBS:
            JOBS[job_id] = {"job_id": job_id, "created_at": time.time()}
        JOBS[job_id].update(updates)


def get_job(job_id):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        return dict(job) if job else None


def list_recent_outputs(limit=24):
    """Return recent generated output jobs from OUTPUTS_FOLDER and SHORTS_FOLDER."""
    items = []
    now = time.time()

    # Check outputs/<job_id>/manifest.json
    if os.path.isdir(OUTPUTS_FOLDER):
        for name in os.listdir(OUTPUTS_FOLDER):
            if not is_valid_job_id(name):
                continue
            mpath = os.path.join(OUTPUTS_FOLDER, name, "manifest.json")
            if not os.path.isfile(mpath):
                continue
            try:
                with open(mpath, "r", encoding="utf-8") as f:
                    data = json.load(f)
                data["job_id"] = name
                data["mtime"] = os.path.getmtime(mpath)
                items.append(data)
            except (OSError, json.JSONDecodeError):
                pass

    items.sort(key=lambda x: x.get("created_at", x.get("mtime", now)), reverse=True)
    return items[:limit]


def save_output_manifest(job_id, category, title, files):
    """Persist metadata for a completed studio job so it shows in the Outputs Library."""
    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    manifest = {
        "job_id": job_id,
        "category": category,
        "title": title,
        "created_at": time.time(),
        "files": files,
    }
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f)
    return manifest


def run_background_job(job_id, worker_fn, output_cleanup_dir=None):
    """Execute worker_fn(progress_cb) on a daemon thread and store status in JOBS."""
    def progress_cb(percent, message):
        set_job(job_id, progress=int(max(0, min(100, percent))), message=str(message))

    def _target():
        try:
            result = worker_fn(progress_cb)
            payload = {"status": "done", "progress": 100, "message": "Done!"}
            if isinstance(result, dict):
                payload.update(result)
            set_job(job_id, **payload)
        except Exception as e:
            if output_cleanup_dir and os.path.isdir(output_cleanup_dir):
                shutil.rmtree(output_cleanup_dir, ignore_errors=True)
            set_job(job_id, status="error", progress=0, message="Failed", error=str(e))

    set_job(job_id, status="running", progress=1, message="Starting job...")
    thread = threading.Thread(target=_target, daemon=True)
    thread.start()
    return thread


def save_uploaded_file(file_storage, allowed_exts, prefix="up"):
    """Validate and save an uploaded file into UPLOADS_FOLDER. Returns (path, orig_stem, ext)."""
    if not file_storage or not file_storage.filename:
        raise ValueError("Please choose a file to upload.")
    orig_stem, ext = os.path.splitext(file_storage.filename)
    ext = ext.lower()
    if ext not in allowed_exts:
        allowed = ", ".join(sorted(allowed_exts))
        raise ValueError(f"Unsupported file type '{ext or 'none'}'. Allowed: {allowed}")
    os.makedirs(UPLOADS_FOLDER, exist_ok=True)
    safe_stem = sanitize_filename(orig_stem, prefix)[:40]
    path = os.path.join(UPLOADS_FOLDER, f"{prefix}_{uuid.uuid4().hex[:10]}_{safe_stem}{ext}")
    file_storage.save(path)
    return path, (orig_stem or prefix), ext


def cleanup_old_files(max_age_seconds=MAX_AGE_SECONDS, protect_url=None):
    """Delete expired files, folders, and job records while protecting active requests."""
    now = time.time()
    protected_prefixes = set()
    if protect_url:
        if protect_url.startswith("local://"):
            uid = protect_url[len("local://"):]
            if LOCAL_ID_RE.fullmatch(uid):
                protected_prefixes.add(f"local_{uid}")
        else:
            key = hashlib.sha256(protect_url.encode("utf-8")).hexdigest()[:12]
            protected_prefixes.add(f"src_{key}")
            protected_prefixes.add(f"sub_{key}")

    with JOBS_LOCK:
        running_job_ids = {jid for jid, job in JOBS.items() if job.get("status") == "running"}
        stale = [
            jid for jid, job in JOBS.items()
            if jid not in running_job_ids and now - job.get("created_at", now) > max_age_seconds
        ]
        for jid in stale:
            JOBS.pop(jid, None)

    for folder in (DOWNLOAD_FOLDER, SHORTS_FOLDER, OUTPUTS_FOLDER):
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            if folder in (SHORTS_FOLDER, OUTPUTS_FOLDER) and name in running_job_ids:
                continue
            if folder == DOWNLOAD_FOLDER and name == "uploads":
                continue
            if folder == DOWNLOAD_FOLDER and any(name.startswith(p) for p in protected_prefixes):
                continue
            path = os.path.join(folder, name)
            try:
                if now - os.path.getmtime(path) > max_age_seconds:
                    if os.path.isdir(path):
                        shutil.rmtree(path, ignore_errors=True)
                    else:
                        os.remove(path)
            except OSError:
                pass

    if os.path.isdir(UPLOADS_FOLDER):
        for name in os.listdir(UPLOADS_FOLDER):
            path = os.path.join(UPLOADS_FOLDER, name)
            try:
                if now - os.path.getmtime(path) > max_age_seconds:
                    os.remove(path)
            except OSError:
                pass
