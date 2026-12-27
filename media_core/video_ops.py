import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import textwrap
import urllib.request
import uuid
import yt_dlp

from .storage import (
    ALLOWED_SUB_EXTS,
    ALLOWED_VIDEO_EXTS,
    DOWNLOAD_FOLDER,
    LOCAL_ID_RE,
    OUTPUTS_FOLDER,
    SHORTS_FOLDER,
    format_duration,
    format_filesize,
    format_timestamp,
    parse_timestamp,
    sanitize_filename,
    save_output_manifest,
)

VALID_ASPECTS = {
    "vertical": "9:16 Crop",
    "vertical_blur": "9:16 Blur",
    "original": "Original",
}
VALID_OUTPUT_FORMATS = {"mp4", "gif"}
MAX_GIF_SECONDS = 30
MAX_HOOK_CHARS = 80
BANNER_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
)


def find_banner_font():
    for path in BANNER_FONT_CANDIDATES:
        if os.path.isfile(path):
            return path
    return None


def escape_ffmpeg_filter_path(path):
    return path.replace("\\", "/").replace(":", r"\:")


def _run_ffmpeg(cmd, cwd=None, err_prefix="FFmpeg failed"):
    result = subprocess.run(cmd, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if result.returncode != 0:
        err_tail = (result.stderr or "").strip()[-400:]
        raise RuntimeError(f"{err_prefix}: {err_tail or 'unknown error'}")


def probe_media(filepath):
    """Return dict with duration, width, height, has_video, has_audio."""
    info = {"duration": None, "width": None, "height": None, "has_video": False, "has_audio": False}
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error", "-print_format", "json",
                "-show_format", "-show_streams", filepath,
            ],
            stderr=subprocess.DEVNULL,
            text=True,
        )
        data = json.loads(out)
        fmt_dur = (data.get("format") or {}).get("duration")
        if fmt_dur:
            info["duration"] = float(fmt_dur)
        for s in data.get("streams") or []:
            ctype = s.get("codec_type")
            if ctype == "video" and not info["has_video"]:
                info["has_video"] = True
                info["width"] = s.get("width")
                info["height"] = s.get("height")
            elif ctype == "audio":
                info["has_audio"] = True
    except Exception:
        pass
    return info


def build_video_context(info, url):
    heights = sorted(
        {
            f["height"]
            for f in info.get("formats", [])
            if f.get("height") and f.get("vcodec") != "none"
        },
        reverse=True,
    )
    chapters = []
    for ch in info.get("chapters") or []:
        start = ch.get("start_time")
        end = ch.get("end_time")
        if start is None or end is None or end <= start:
            continue
        chapters.append(
            {
                "title": ch.get("title") or f"Chapter {len(chapters) + 1}",
                "start": int(start),
                "end": int(end),
                "start_label": format_timestamp(start),
                "end_label": format_timestamp(end),
            }
        )
    duration_seconds = int(info["duration"]) if info.get("duration") else None
    has_subtitles = bool(info.get("subtitles") or info.get("automatic_captions"))
    return {
        "url": url,
        "title": info.get("title", "Video"),
        "thumbnail": info.get("thumbnail"),
        "duration": format_duration(duration_seconds),
        "duration_seconds": duration_seconds,
        "heights": heights,
        "chapters": chapters,
        "has_subtitles": has_subtitles,
    }


def fetch_video_info(url):
    ydl_opts = {"quiet": True, "no_color": True, "noplaylist": True}
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        raise ValueError("No video information returned for this link.")
    return build_video_context(info, url)


def download_url_media(url, quality="best"):
    os.makedirs(DOWNLOAD_FOLDER, exist_ok=True)
    req_id = uuid.uuid4().hex[:8]
    prefix = f"{req_id}_"
    if quality == "mp3":
        ydl_opts = {
            "format": "ba/b",
            "no_color": True,
            "noplaylist": True,
            "windowsfilenames": True,
            "outtmpl": os.path.join(DOWNLOAD_FOLDER, f"{prefix}%(title)s.%(ext)s"),
            "postprocessors": [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}
            ],
        }
    else:
        fmt = "bv*+ba/b" if quality == "best" else f"bv*[height<={quality}]+ba/b[height<={quality}]/b"
        ydl_opts = {
            "format": fmt,
            "merge_output_format": "mp4",
            "no_color": True,
            "noplaylist": True,
            "windowsfilenames": True,
            "outtmpl": os.path.join(DOWNLOAD_FOLDER, f"{prefix}%(title)s.%(ext)s"),
        }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        if not info:
            raise ValueError("No video information returned for this link.")
        filepath = ydl.prepare_filename(info)

    base, _ = os.path.splitext(filepath)
    target_ext = ".mp3" if quality == "mp3" else ".mp4"
    if os.path.exists(base + target_ext):
        filepath = base + target_ext

    download_name = os.path.basename(filepath)
    if download_name.startswith(prefix):
        download_name = download_name[len(prefix):]
    return filepath, download_name


def download_url_thumbnail(url):
    with yt_dlp.YoutubeDL({"quiet": True, "no_color": True, "noplaylist": True}) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        raise ValueError("No video information returned for this link.")
    thumb_url = info.get("thumbnail")
    if not thumb_url or not thumb_url.startswith(("http://", "https://")):
        return None, None, None, build_video_context(info, url)
    req = urllib.request.Request(thumb_url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = resp.read()
        content_type = (resp.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip()
    ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}.get(content_type, ".jpg")
    filename = f"{sanitize_filename(info.get('title'), 'thumbnail')}_thumbnail{ext}"
    return io.BytesIO(data), content_type, filename, build_video_context(info, url)


def save_local_upload(video_file, subtitle_file=None):
    if not video_file or not video_file.filename:
        raise ValueError("Please choose a video file to upload.")
    orig_stem, ext = os.path.splitext(video_file.filename)
    ext = ext.lower()
    if ext not in ALLOWED_VIDEO_EXTS:
        raise ValueError(f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(ALLOWED_VIDEO_EXTS))}")

    os.makedirs(DOWNLOAD_FOLDER, exist_ok=True)
    upload_id = uuid.uuid4().hex[:12]
    video_path = os.path.join(DOWNLOAD_FOLDER, f"local_{upload_id}{ext}")
    video_file.save(video_path)

    meta = probe_media(video_path)
    if not meta["has_video"]:
        try:
            os.remove(video_path)
        except OSError:
            pass
        raise ValueError("Uploaded file does not contain a readable video track.")

    duration_seconds = int(meta["duration"]) if meta["duration"] else None
    thumb_path = os.path.join(DOWNLOAD_FOLDER, f"local_{upload_id}.jpg")
    thumb_ok = False
    try:
        seek_at = "0" if not duration_seconds else str(min(1, duration_seconds // 2))
        subprocess.run(
            ["ffmpeg", "-y", "-ss", seek_at, "-i", video_path, "-frames:v", "1", "-q:v", "4", thumb_path],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        thumb_ok = os.path.isfile(thumb_path) and os.path.getsize(thumb_path) > 0
    except Exception:
        pass

    srt_path = None
    if subtitle_file and subtitle_file.filename:
        _, sub_ext = os.path.splitext(subtitle_file.filename)
        sub_ext = sub_ext.lower()
        if sub_ext in ALLOWED_SUB_EXTS:
            raw_sub = os.path.join(DOWNLOAD_FOLDER, f"local_{upload_id}_raw{sub_ext}")
            target_srt = os.path.join(DOWNLOAD_FOLDER, f"local_{upload_id}.srt")
            subtitle_file.save(raw_sub)
            try:
                convert_to_srt_file(raw_sub, target_srt)
                if os.path.isfile(target_srt) and os.path.getsize(target_srt) > 0:
                    srt_path = target_srt
            except Exception:
                pass
            finally:
                if raw_sub != target_srt and os.path.exists(raw_sub):
                    os.remove(raw_sub)

    video_ctx = {
        "url": f"local://{upload_id}",
        "title": orig_stem or "Uploaded Video",
        "thumbnail": f"/local-thumb/{upload_id}.jpg" if thumb_ok else None,
        "duration": format_duration(duration_seconds),
        "duration_seconds": duration_seconds,
        "heights": [],
        "chapters": [],
        "has_subtitles": bool(srt_path),
        "is_local": True,
    }
    meta_path = os.path.join(DOWNLOAD_FOLDER, f"local_{upload_id}.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump({"filepath": video_path, "video": video_ctx, "srt_path": srt_path}, f)
    return video_ctx


def get_source_video(url, progress_cb=None):
    os.makedirs(DOWNLOAD_FOLDER, exist_ok=True)
    if url.startswith("local://"):
        upload_id = url[len("local://"):]
        if not LOCAL_ID_RE.fullmatch(upload_id):
            raise ValueError("Invalid local video reference.")
        meta_path = os.path.join(DOWNLOAD_FOLDER, f"local_{upload_id}.json")
        if not os.path.isfile(meta_path):
            raise ValueError("Uploaded video has expired or was deleted. Please upload it again.")
        with open(meta_path, "r", encoding="utf-8") as f:
            cached = json.load(f)
        cached_file = cached.get("filepath")
        if not cached_file or not os.path.isfile(cached_file):
            raise ValueError("Uploaded video file is missing. Please upload it again.")
        os.utime(cached_file, None)
        os.utime(meta_path, None)
        srt_path = cached.get("srt_path")
        if srt_path and os.path.isfile(srt_path):
            os.utime(srt_path, None)
        if progress_cb:
            progress_cb(55, "Using uploaded video...")
        return cached_file, cached["video"]

    key = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
    meta_path = os.path.join(DOWNLOAD_FOLDER, f"src_{key}.json")
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                cached = json.load(f)
            cached_file = cached.get("filepath")
            if cached_file and os.path.isfile(cached_file) and os.path.getsize(cached_file) > 0:
                os.utime(cached_file, None)
                os.utime(meta_path, None)
                if progress_cb:
                    progress_cb(55, "Using cached source video...")
                return cached_file, cached["video"]
        except (OSError, KeyError, json.JSONDecodeError):
            pass

    def ydl_hook(d):
        if not progress_cb:
            return
        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            if total > 0:
                pct = int(min(50, (downloaded / total) * 50))
                progress_cb(max(5, pct), f"Downloading source video... {int((downloaded / total) * 100)}%")
            else:
                progress_cb(15, "Downloading source video...")
        elif status == "finished":
            progress_cb(52, "Preparing video file...")

    ydl_opts = {
        "format": "bv*[height<=720]+ba/b[height<=720]/b",
        "merge_output_format": "mp4",
        "no_color": True,
        "noplaylist": True,
        "windowsfilenames": True,
        "outtmpl": os.path.join(DOWNLOAD_FOLDER, f"src_{key}.%(ext)s"),
        "progress_hooks": [ydl_hook],
    }
    if progress_cb:
        progress_cb(3, "Fetching video metadata...")

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        if not info:
            raise ValueError("No video information returned for this link.")
        filepath = ydl.prepare_filename(info)

    base, _ = os.path.splitext(filepath)
    if os.path.exists(base + ".mp4"):
        filepath = base + ".mp4"
    video_ctx = build_video_context(info, url)
    try:
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump({"filepath": filepath, "video": video_ctx}, f)
    except OSError:
        pass
    if progress_cb:
        progress_cb(55, "Source ready. Processing...")
    return filepath, video_ctx


# ---- Subtitle helpers ----

def _parse_srt_seconds(ts):
    ts = ts.strip().replace(",", ".")
    parts = ts.split(":")
    if len(parts) != 3:
        return None
    try:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except ValueError:
        return None


def _format_srt_seconds(sec):
    sec = max(0.0, sec)
    ms_total = int(round(sec * 1000))
    hours, rem = divmod(ms_total, 3600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def subtitle_to_text(raw_content):
    lines = []
    seen_last = None
    tag_re = re.compile(r"<[^>]+>")
    time_re = re.compile(r"\d{2}:\d{2}:\d{2}[.,]\d{3}\s*-->")
    for line in raw_content.splitlines():
        s = line.strip()
        if not s or s.upper() == "WEBVTT" or s.isdigit() or time_re.search(s):
            continue
        if s.startswith(("Kind:", "Language:", "NOTE", "STYLE")):
            continue
        cleaned = tag_re.sub("", s).replace("&nbsp;", " ").strip()
        if not cleaned or cleaned == seen_last:
            continue
        lines.append(cleaned)
        seen_last = cleaned
    return "\n".join(lines) + ("\n" if lines else "")


def slice_srt(src_srt, out_srt, start_sec, clip_length):
    try:
        with open(src_srt, "r", encoding="utf-8-sig", errors="replace") as f:
            raw = f.read()
    except OSError:
        return False
    end_sec = start_sec + clip_length
    blocks = re.split(r"\r?\n\r?\n+", raw.strip())
    out_blocks = []
    cue_num = 1
    time_re = re.compile(r"^(\d{2}:\d{2}:\d{2}[.,]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[.,]\d{3})")
    for block in blocks:
        lines = [ln.rstrip() for ln in block.splitlines()]
        if not lines:
            continue
        t_idx = next((i for i, ln in enumerate(lines) if time_re.match(ln.strip())), None)
        if t_idx is None:
            continue
        m = time_re.match(lines[t_idx].strip())
        c_start = _parse_srt_seconds(m.group(1))
        c_end = _parse_srt_seconds(m.group(2))
        if c_start is None or c_end is None or c_end <= start_sec or c_start >= end_sec:
            continue
        text_lines = [ln for ln in lines[t_idx + 1:] if ln.strip()]
        if not text_lines:
            continue
        new_start = max(0.0, c_start - start_sec)
        new_end = min(float(clip_length), c_end - start_sec)
        if new_end <= new_start:
            continue
        out_blocks.append(
            f"{cue_num}\n{_format_srt_seconds(new_start)} --> {_format_srt_seconds(new_end)}\n"
            + "\n".join(text_lines)
        )
        cue_num += 1
    if not out_blocks:
        return False
    with open(out_srt, "w", encoding="utf-8") as f:
        f.write("\n\n".join(out_blocks) + "\n")
    return True


def fetch_url_subtitles(url, out_dir):
    with yt_dlp.YoutubeDL({"quiet": True, "no_color": True, "noplaylist": True}) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        raise ValueError("No video information returned for this link.")
    manual = info.get("subtitles") or {}
    auto = info.get("automatic_captions") or {}
    available = manual or auto
    if not available:
        return info, None, None
    lang = next((k for k in ("en", "en-US", "en-GB", "en-orig") if k in available), None)
    if not lang:
        lang = next((k for k in available if k.startswith("en")), next(iter(available)))
    ydl_opts = {
        "quiet": True,
        "no_color": True,
        "noplaylist": True,
        "skip_download": True,
        "writesubtitles": lang in manual,
        "writeautomaticsub": lang not in manual,
        "subtitleslangs": [lang],
        "subtitlesformat": "srt/vtt/best",
        "outtmpl": os.path.join(out_dir, "subs.%(ext)s"),
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([url])
    sub_files = [os.path.join(out_dir, n) for n in os.listdir(out_dir) if n.endswith((".srt", ".vtt"))]
    return info, lang, (sub_files[0] if sub_files else None)


def convert_to_srt_file(src_sub, dst_srt):
    if src_sub.endswith(".srt"):
        shutil.copyfile(src_sub, dst_srt)
    else:
        _run_ffmpeg(["ffmpeg", "-y", "-i", src_sub, dst_srt], err_prefix="Subtitle conversion failed")


def get_cached_subtitles_srt(url):
    os.makedirs(DOWNLOAD_FOLDER, exist_ok=True)
    if url.startswith("local://"):
        upload_id = url[len("local://"):]
        if not LOCAL_ID_RE.fullmatch(upload_id):
            return None
        meta_path = os.path.join(DOWNLOAD_FOLDER, f"local_{upload_id}.json")
        if not os.path.isfile(meta_path):
            return None
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                srt_path = json.load(f).get("srt_path")
            return srt_path if srt_path and os.path.isfile(srt_path) else None
        except (OSError, json.JSONDecodeError):
            return None

    key = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
    cached_srt = os.path.join(DOWNLOAD_FOLDER, f"sub_{key}.srt")
    if os.path.isfile(cached_srt) and os.path.getsize(cached_srt) > 0:
        os.utime(cached_srt, None)
        return cached_srt
    tmp_dir = os.path.join(DOWNLOAD_FOLDER, f"subtmp_{uuid.uuid4().hex[:8]}")
    os.makedirs(tmp_dir, exist_ok=True)
    try:
        _, _, src_sub = fetch_url_subtitles(url, tmp_dir)
        if not src_sub:
            return None
        convert_to_srt_file(src_sub, cached_srt)
        return cached_srt if os.path.isfile(cached_srt) and os.path.getsize(cached_srt) > 0 else None
    except Exception:
        return None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


# ---- Shorts & GIF renderer ----

def _wrap_hook_text(text, aspect, output_format="mp4"):
    text = re.sub(r"\s+", " ", (text or "").strip())[:MAX_HOOK_CHARS]
    if not text:
        return ""
    wrap_width = 24 if aspect.startswith("vertical") else 36
    if output_format == "gif":
        wrap_width = 20 if aspect.startswith("vertical") else 30
    return "\n".join(textwrap.wrap(text, width=wrap_width, break_long_words=True)[:3])


def render_short_clip(
    src_path,
    out_path,
    start_sec,
    clip_length,
    aspect,
    output_format="mp4",
    burn_srt_path=None,
    hook_text=None,
):
    if output_format == "gif" and clip_length > MAX_GIF_SECONDS:
        raise ValueError(f"GIF clips must be {MAX_GIF_SECONDS} seconds or shorter.")

    src_abs = os.path.abspath(src_path)
    out_abs = os.path.abspath(out_path)
    out_dir = os.path.dirname(out_abs)
    os.makedirs(out_dir, exist_ok=True)
    run_cwd = None
    extra_filters = []
    temp_hook_path = None

    try:
        if output_format == "mp4" and burn_srt_path and os.path.isfile(burn_srt_path):
            srt_abs = os.path.abspath(burn_srt_path)
            if os.path.dirname(srt_abs) == out_dir:
                srt_ref = os.path.basename(srt_abs)
            else:
                srt_ref = f"'{escape_ffmpeg_filter_path(srt_abs)}'"
            run_cwd = out_dir
            margin_v = 70 if aspect.startswith("vertical") else 24
            style = (
                "FontSize=18,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
                f"BorderStyle=1,Outline=2,Shadow=1,Alignment=2,MarginV={margin_v}"
            )
            extra_filters.append(f"subtitles={srt_ref}:force_style='{style}'")

        wrapped_hook = _wrap_hook_text(hook_text, aspect, output_format)
        if wrapped_hook:
            run_cwd = out_dir
            hook_name = f"_hook_{uuid.uuid4().hex[:6]}.txt"
            temp_hook_path = os.path.join(out_dir, hook_name)
            with open(temp_hook_path, "w", encoding="utf-8") as f:
                f.write(wrapped_hook)
            font_path = find_banner_font()
            font_opt = f"fontfile='{escape_ffmpeg_filter_path(font_path)}':" if font_path else ""
            if output_format == "gif":
                font_size = 18 if aspect.startswith("vertical") else 20
                box_border = 8
            else:
                font_size = 34 if aspect.startswith("vertical") else 28
                box_border = 14
            y_pos = "h*0.07" if aspect.startswith("vertical") else "h*0.06"
            extra_filters.append(
                f"drawtext={font_opt}textfile={hook_name}:expansion=none:"
                f"fontcolor=white:fontsize={font_size}:line_spacing=6:"
                f"box=1:boxcolor=black@0.72:boxborderw={box_border}:"
                f"x=(w-text_w)/2:y={y_pos}"
            )

        extra_chain = ",".join(extra_filters)
        cmd = ["ffmpeg", "-y", "-ss", str(start_sec), "-i", src_abs, "-t", str(clip_length)]

        if output_format == "gif":
            tail = f",{extra_chain}" if extra_chain else ""
            palette = "split[s0][s1];[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer"
            if aspect == "vertical_blur":
                filter_complex = (
                    "[0:v]fps=12,scale=360:640:force_original_aspect_ratio=increase,"
                    "crop=360:640,boxblur=12:3[bg];"
                    "[0:v]fps=12,scale=360:640:force_original_aspect_ratio=decrease:"
                    "force_divisible_by=2[fg];"
                    f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1{tail},{palette}[v]"
                )
                cmd += ["-filter_complex", filter_complex, "-map", "[v]", "-an", out_abs]
            elif aspect == "vertical":
                vf = (
                    "fps=12,crop=min(iw\\,ih*9/16):min(ih\\,iw*16/9),"
                    f"scale=360:640:flags=lanczos,setsar=1{tail},{palette}"
                )
                cmd += ["-vf", vf, "-an", out_abs]
            else:
                vf = f"fps=12,scale=480:-2:flags=lanczos{tail},{palette}"
                cmd += ["-vf", vf, "-an", out_abs]
        else:
            if aspect == "vertical_blur":
                tail = f",{extra_chain}" if extra_chain else ""
                filter_complex = (
                    "[0:v]scale=720:1280:force_original_aspect_ratio=increase,"
                    "crop=720:1280,boxblur=20:5[bg];"
                    "[0:v]scale=720:1280:force_original_aspect_ratio=decrease:"
                    "force_divisible_by=2[fg];"
                    f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1{tail},format=yuv420p[v]"
                )
                cmd += ["-filter_complex", filter_complex, "-map", "[v]", "-map", "0:a?"]
            elif aspect == "vertical":
                tail = f",{extra_chain}" if extra_chain else ""
                cmd += [
                    "-vf", f"crop=min(iw\\,ih*9/16):min(ih\\,iw*16/9),scale=720:1280,setsar=1{tail}",
                    "-pix_fmt", "yuv420p",
                ]
            else:
                even_scale = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
                vf = f"{even_scale},{extra_chain}" if extra_chain else even_scale
                cmd += ["-vf", vf, "-pix_fmt", "yuv420p"]
            cmd += [
                "-c:v", "libx264", "-c:a", "aac",
                "-preset", "ultrafast", "-movflags", "+faststart", out_abs,
            ]

        _run_ffmpeg(cmd, cwd=run_cwd, err_prefix="FFmpeg failed while creating clip")
    finally:
        if temp_hook_path and os.path.exists(temp_hook_path):
            try:
                os.remove(temp_hook_path)
            except OSError:
                pass


def validate_batch_params(form):
    url = form.get("url", "").strip()
    aspect = form.get("aspect", "vertical_blur")
    burn_captions = form.get("burn_captions") in ("1", "true", "on", "yes")
    hook_text = (form.get("hook_text") or "").strip()[:MAX_HOOK_CHARS]
    if aspect not in VALID_ASPECTS:
        aspect = "vertical_blur"
    if not url:
        raise ValueError("Missing video link.")
    try:
        clip_length = int(form.get("clip_length", 30))
        max_clips = int(form.get("max_clips", 3))
    except (TypeError, ValueError):
        raise ValueError("Clip length and number of clips must be whole numbers.")
    if clip_length < 1 or clip_length > 600:
        raise ValueError("Clip length must be between 1 and 600 seconds.")
    if max_clips < 1 or max_clips > 20:
        raise ValueError("Number of clips must be between 1 and 20.")
    return url, clip_length, max_clips, aspect, burn_captions, hook_text


def validate_custom_params(form):
    url = form.get("url", "").strip()
    start_raw = form.get("start_time", "")
    end_raw = form.get("end_time", "")
    aspect = form.get("aspect", "vertical_blur")
    output_format = form.get("output_format", "mp4").strip().lower()
    burn_captions = form.get("burn_captions") in ("1", "true", "on", "yes")
    hook_text = (form.get("hook_text") or "").strip()[:MAX_HOOK_CHARS]
    if aspect not in VALID_ASPECTS:
        aspect = "vertical_blur"
    if output_format not in VALID_OUTPUT_FORMATS:
        output_format = "mp4"
    if not url:
        raise ValueError("Missing video link.")
    start_sec = parse_timestamp(start_raw)
    end_sec = parse_timestamp(end_raw)
    if start_sec is None or end_sec is None:
        raise ValueError("Please enter both a start time and an end time.")
    if start_sec < 0 or end_sec <= start_sec:
        raise ValueError("End time must be greater than start time.")
    if output_format == "gif" and (end_sec - start_sec) > MAX_GIF_SECONDS:
        raise ValueError(f"GIF clips must be {MAX_GIF_SECONDS} seconds or shorter.")
    return url, start_sec, end_sec, aspect, output_format, burn_captions, hook_text


def execute_batch_shorts(
    job_id, url, clip_length, max_clips, aspect, burn_captions=False, hook_text="", progress_cb=None
):
    job_dir = os.path.join(SHORTS_FOLDER, job_id)
    os.makedirs(job_dir, exist_ok=True)
    filepath, video_ctx = get_source_video(url, progress_cb=progress_cb)
    duration = video_ctx.get("duration_seconds") or 0
    clips = []
    shape = VALID_ASPECTS[aspect]

    src_srt = None
    if burn_captions:
        if progress_cb:
            progress_cb(56, "Checking captions for burn-in...")
        src_srt = get_cached_subtitles_srt(url)

    planned = []
    for i in range(max_clips):
        start = i * clip_length
        if duration and start >= duration:
            break
        planned.append((i, start))

    total = max(1, len(planned))
    for idx, (i, start) in enumerate(planned):
        if progress_cb:
            pct = 58 + int((idx / total) * 38)
            progress_cb(pct, f"Encoding clip {idx + 1} of {total}...")
        filename = f"short_{i + 1}.mp4"
        out_path = os.path.join(job_dir, filename)
        temp_srt = os.path.join(job_dir, f"_cap_{i + 1}.srt")
        burned = False
        clip_hook = hook_text.replace("{n}", str(i + 1)) if hook_text else ""
        try:
            if src_srt and slice_srt(src_srt, temp_srt, start, clip_length):
                burned = True
            render_short_clip(
                filepath, out_path, start, clip_length, aspect,
                output_format="mp4",
                burn_srt_path=temp_srt if burned else None,
                hook_text=clip_hook,
            )
        finally:
            if os.path.exists(temp_srt):
                os.remove(temp_srt)
        end = min(start + clip_length, duration) if duration else start + clip_length
        cc_tag = " · CC" if burned else ""
        clips.append({
            "job_id": job_id,
            "filename": filename,
            "format": "mp4",
            "label": f"Short {i + 1} · {format_timestamp(start)}–{format_timestamp(end)} · {shape}{cc_tag}",
        })
    return clips, video_ctx


def execute_custom_short(
    job_id, url, start_sec, end_sec, aspect, output_format, burn_captions=False, hook_text="", progress_cb=None
):
    job_dir = os.path.join(SHORTS_FOLDER, job_id)
    os.makedirs(job_dir, exist_ok=True)
    filepath, video_ctx = get_source_video(url, progress_cb=progress_cb)
    duration = video_ctx.get("duration_seconds")
    if duration and start_sec >= duration:
        raise ValueError(
            f"Start time ({format_timestamp(start_sec)}) is past the video duration ({video_ctx['duration']})."
        )
    effective_end = min(end_sec, duration) if duration else end_sec
    clip_length = effective_end - start_sec
    if output_format == "gif" and clip_length > MAX_GIF_SECONDS:
        raise ValueError(f"GIF clips must be {MAX_GIF_SECONDS} seconds or shorter (selected {clip_length:.0f}s).")

    temp_srt = os.path.join(job_dir, "_cap_custom.srt")
    burned = False
    try:
        if burn_captions and output_format == "mp4":
            if progress_cb:
                progress_cb(58, "Checking captions for burn-in...")
            src_srt = get_cached_subtitles_srt(url)
            if src_srt and slice_srt(src_srt, temp_srt, start_sec, clip_length):
                burned = True
        if progress_cb:
            progress_cb(65, "Encoding animated GIF..." if output_format == "gif" else "Encoding custom clip...")
        ext = "gif" if output_format == "gif" else "mp4"
        filename = f"custom_short.{ext}"
        out_path = os.path.join(job_dir, filename)
        render_short_clip(
            filepath, out_path, start_sec, clip_length, aspect,
            output_format=output_format,
            burn_srt_path=temp_srt if burned else None,
            hook_text=hook_text,
        )
    finally:
        if os.path.exists(temp_srt):
            os.remove(temp_srt)
    shape = VALID_ASPECTS[aspect]
    kind = "GIF" if output_format == "gif" else "Custom Short"
    cc_tag = " · CC" if burned else ""
    return [{
        "job_id": job_id,
        "filename": filename,
        "format": output_format,
        "label": f"{kind} · {format_timestamp(start_sec)}–{format_timestamp(effective_end)} · {shape}{cc_tag}",
    }], video_ctx


# ---- AI Video Editor-inspired tools (Auto-cut Silence, Loudnorm, Transform, Merge, Slideshow, Mix) ----

def _detect_speech_segments(src_path, noise_db=-32, min_silence=0.5, pad=0.25):
    """Detect non-silent segments via FFmpeg silencedetect and return list of (start, end)."""
    meta = probe_media(src_path)
    total = meta["duration"] or 0.0
    if total <= 0 or not meta["has_audio"]:
        return [(0.0, total)] if total > 0 else [], total

    cmd = [
        "ffmpeg", "-hide_banner", "-i", src_path,
        "-af", f"silencedetect=noise={noise_db}dB:d={min_silence}",
        "-f", "null", "-",
    ]
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    sil_starts = [float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", res.stderr or "")]
    sil_ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", res.stderr or "")]

    silences = []
    for idx, st in enumerate(sil_starts):
        en = sil_ends[idx] if idx < len(sil_ends) else total
        if en > st:
            silences.append((st, min(en, total)))

    # Invert silences into kept speech intervals with padding
    keep = []
    cursor = 0.0
    for s_start, s_end in silences:
        seg_start = max(0.0, cursor - (pad if cursor > 0 else 0.0))
        seg_end = min(total, s_start + pad)
        if seg_end - seg_start > 0.12:
            if keep and seg_start <= keep[-1][1] + 0.05:
                keep[-1] = (keep[-1][0], max(keep[-1][1], seg_end))
            else:
                keep.append((seg_start, seg_end))
        cursor = s_end

    if cursor < total - 0.1:
        seg_start = max(0.0, cursor - (pad if cursor > 0 else 0.0))
        if keep and seg_start <= keep[-1][1] + 0.05:
            keep[-1] = (keep[-1][0], total)
        else:
            keep.append((seg_start, total))

    return keep or [(0.0, total)], total


def auto_cut_silence(job_id, src_path, title, noise_db=-32, min_silence=0.5, pace="natural", normalize_lufs=True, progress_cb=None):
    """Remove silent gaps from a talking-head video (ai-video-editor style)."""
    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    pad = 0.15 if pace == "tight" else 0.30

    if progress_cb:
        progress_cb(15, "Scanning audio for silent gaps...")
    segments, total = _detect_speech_segments(src_path, noise_db=noise_db, min_silence=min_silence, pad=pad)
    if not segments or total <= 0:
        raise ValueError("Could not read duration of input video.")

    kept_dur = sum(e - s for s, e in segments)
    removed = max(0.0, total - kept_dur)
    pct_cut = (removed / total * 100.0) if total else 0.0

    # Cap segments to avoid absurd FFmpeg filter graphs on noisy recordings
    if len(segments) > 60:
        segments = segments[:60]

    if progress_cb:
        progress_cb(45, f"Cutting {len(segments)} speech segments (removing {removed:.1f}s)...")

    out_name = f"{sanitize_filename(title, 'video')}_autocut.mp4"
    out_path = os.path.join(out_dir, out_name)

    meta = probe_media(src_path)
    if len(segments) == 1 and removed < 0.25:
        af = "loudnorm=I=-14:TP=-1.5:LRA=11" if (normalize_lufs and meta["has_audio"]) else None
        cmd = ["ffmpeg", "-y", "-i", src_path, "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-pix_fmt", "yuv420p"]
        if af:
            cmd += ["-af", af]
        cmd += ["-c:v", "libx264", "-preset", "fast", "-c:a", "aac", "-movflags", "+faststart", out_path]
        _run_ffmpeg(cmd, err_prefix="Auto-cut failed")
    else:
        parts = []
        concat_inputs = []
        for i, (st, en) in enumerate(segments):
            parts.append(f"[0:v]trim=start={st:.3f}:end={en:.3f},setpts=PTS-STARTPTS,scale=trunc(iw/2)*2:trunc(ih/2)*2[v{i}]")
            if meta["has_audio"]:
                parts.append(f"[0:a]atrim=start={st:.3f}:end={en:.3f},asetpts=PTS-STARTPTS[a{i}]")
                concat_inputs.append(f"[v{i}][a{i}]")
            else:
                concat_inputs.append(f"[v{i}]")

        if meta["has_audio"]:
            parts.append(f"{''.join(concat_inputs)}concat=n={len(segments)}:v=1:a=1[cv][ca]")
            if normalize_lufs:
                parts.append("[ca]loudnorm=I=-14:TP=-1.5:LRA=11[oa]")
                amap = "[oa]"
            else:
                amap = "[ca]"
            cmd = [
                "ffmpeg", "-y", "-i", src_path,
                "-filter_complex", ";".join(parts),
                "-map", "[cv]", "-map", amap,
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-movflags", "+faststart", out_path,
            ]
        else:
            parts.append(f"{''.join(concat_inputs)}concat=n={len(segments)}:v=1:a=0[cv]")
            cmd = [
                "ffmpeg", "-y", "-i", src_path,
                "-filter_complex", ";".join(parts),
                "-map", "[cv]",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", out_path,
            ]
        _run_ffmpeg(cmd, err_prefix="Auto-cut failed")

    files = [{
        "job_id": job_id,
        "filename": out_name,
        "kind": "video",
        "mime": "video/mp4",
        "size": format_filesize(os.path.getsize(out_path)),
        "label": f"Auto-Cut MP4 · {kept_dur:.1f}s (removed {removed:.1f}s / {pct_cut:.0f}%)",
    }]
    summary = f"Kept {len(segments)} segments ({kept_dur:.1f}s of {total:.1f}s). Removed {removed:.1f}s ({pct_cut:.0f}%) of silence."
    save_output_manifest(job_id, "Video Auto-Cut", title, files)
    return {"files": files, "summary": summary}


def transform_video(
    job_id, src_path, title, out_format="mp4", resolution="keep", speed=1.0,
    mute=False, reverse=False, normalize_lufs=False, compress="balanced",
    start_sec=None, end_sec=None, progress_cb=None,
):
    """Convert, compress, resize, speed-change, reverse, mute, trim, or normalize a video."""
    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    out_format = out_format.lower()
    if out_format not in ("mp4", "webm", "mov", "mkv", "gif"):
        out_format = "mp4"

    meta = probe_media(src_path)
    out_name = f"{sanitize_filename(title, 'video')}_edit.{out_format}"
    out_path = os.path.join(out_dir, out_name)

    cmd = ["ffmpeg", "-y"]
    if start_sec is not None and start_sec >= 0:
        cmd += ["-ss", str(start_sec)]
    cmd += ["-i", src_path]
    if end_sec is not None and (start_sec is None or end_sec > start_sec):
        dur = end_sec - (start_sec or 0)
        cmd += ["-t", str(dur)]

    vf_parts = []
    if resolution in ("480", "720", "1080"):
        vf_parts.append(f"scale=-2:{resolution}")
    else:
        vf_parts.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")

    speed = max(0.25, min(4.0, float(speed or 1.0)))
    if abs(speed - 1.0) > 0.01:
        vf_parts.append(f"setpts={1.0 / speed:.4f}*PTS")
    if reverse:
        vf_parts.append("reverse")

    af_parts = []
    if not mute and meta["has_audio"]:
        if abs(speed - 1.0) > 0.01:
            # Chain atempo filters since each supports [0.5, 2.0]
            rem = speed
            while rem > 2.0:
                af_parts.append("atempo=2.0")
                rem /= 2.0
            while rem < 0.5:
                af_parts.append("atempo=0.5")
                rem *= 2.0
            af_parts.append(f"atempo={rem:.4f}")
        if reverse:
            af_parts.append("areverse")
        if normalize_lufs:
            af_parts.append("loudnorm=I=-14:TP=-1.5:LRA=11")

    if progress_cb:
        progress_cb(45, f"Processing video ({out_format.upper()})...")

    if out_format == "gif":
        vf_parts.append("fps=12,split[s0][s1];[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer")
        cmd += ["-vf", ",".join(vf_parts), "-an", out_path]
    else:
        cmd += ["-vf", ",".join(vf_parts)]
        crf_map = {"high": "18", "balanced": "23", "small": "30"}
        crf = crf_map.get(compress, "23")
        if out_format == "webm":
            cmd += ["-c:v", "libvpx-vp9", "-crf", crf, "-b:v", "0", "-pix_fmt", "yuv420p"]
            if mute or not meta["has_audio"]:
                cmd += ["-an"]
            else:
                if af_parts:
                    cmd += ["-af", ",".join(af_parts)]
                cmd += ["-c:a", "libopus"]
        else:
            cmd += ["-c:v", "libx264", "-crf", crf, "-preset", "fast", "-pix_fmt", "yuv420p"]
            if mute or not meta["has_audio"]:
                cmd += ["-an"]
            else:
                if af_parts:
                    cmd += ["-af", ",".join(af_parts)]
                cmd += ["-c:a", "aac", "-b:a", "160k"]
            if out_format in ("mp4", "mov"):
                cmd += ["-movflags", "+faststart"]
        cmd += [out_path]

    _run_ffmpeg(cmd, err_prefix="Video processing failed")
    in_size = os.path.getsize(src_path)
    out_size = os.path.getsize(out_path)
    mime = "image/gif" if out_format == "gif" else f"video/{'x-matroska' if out_format == 'mkv' else out_format}"
    files = [{
        "job_id": job_id,
        "filename": out_name,
        "kind": "image" if out_format == "gif" else "video",
        "mime": mime,
        "size": format_filesize(out_size),
        "label": f"Download {out_format.upper()} ({format_filesize(out_size)})",
    }]
    summary = f"Converted from {format_filesize(in_size)} to {format_filesize(out_size)} ({out_format.upper()})."
    save_output_manifest(job_id, "Video Tool", title, files)
    return {"files": files, "summary": summary}


def merge_videos(job_id, paths, aspect="16:9", progress_cb=None):
    """Concatenate 2+ video files into one normalized MP4."""
    if len(paths) < 2:
        raise ValueError("Please upload at least 2 videos to merge.")
    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    target_w, target_h = (720, 1280) if aspect == "9:16" else (1280, 720)
    if aspect == "1:1":
        target_w, target_h = 1080, 1080

    cmd = ["ffmpeg", "-y"]
    for p in paths:
        cmd += ["-i", p]

    fc_parts = []
    concat_refs = []
    for i, p in enumerate(paths):
        meta = probe_media(p)
        dur = meta["duration"] or 1.0
        fc_parts.append(
            f"[{i}:v]scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
            f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p[v{i}]"
        )
        if meta["has_audio"]:
            fc_parts.append(f"[{i}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a{i}]")
        else:
            fc_parts.append(f"anullsrc=r=44100:cl=stereo:d={dur:.3f}[a{i}]")
        concat_refs.append(f"[v{i}][a{i}]")

    fc_parts.append(f"{''.join(concat_refs)}concat=n={len(paths)}:v=1:a=1[cv][ca]")
    out_name = "merged_video.mp4"
    out_path = os.path.join(out_dir, out_name)

    if progress_cb:
        progress_cb(50, f"Merging {len(paths)} clips...")

    cmd += [
        "-filter_complex", ";".join(fc_parts),
        "-map", "[cv]", "-map", "[ca]",
        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-movflags", "+faststart", out_path,
    ]
    _run_ffmpeg(cmd, err_prefix="Video merge failed")
    files = [{
        "job_id": job_id,
        "filename": out_name,
        "kind": "video",
        "mime": "video/mp4",
        "size": format_filesize(os.path.getsize(out_path)),
        "label": f"Download Merged MP4 ({len(paths)} clips · {format_filesize(os.path.getsize(out_path))})",
    }]
    save_output_manifest(job_id, "Video Merge", f"{len(paths)} clips merged", files)
    return {"files": files, "summary": f"Merged {len(paths)} clips into {target_w}×{target_h} MP4."}


def mix_audio_into_video(job_id, video_path, audio_path, title, mode="mix", music_vol=0.35, orig_vol=1.0, progress_cb=None):
    """Replace or mix an audio track (music/voiceover) into a video."""
    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    meta = probe_media(video_path)
    out_name = f"{sanitize_filename(title, 'video')}_audio.mp4"
    out_path = os.path.join(out_dir, out_name)

    if progress_cb:
        progress_cb(50, "Mixing audio track into video...")

    if mode == "replace" or not meta["has_audio"]:
        cmd = [
            "ffmpeg", "-y", "-i", video_path, "-stream_loop", "-1", "-i", audio_path,
            "-map", "0:v:0", "-map", "1:a:0",
            "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
            "-af", f"volume={music_vol:.2f}",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", "-movflags", "+faststart", out_path,
        ]
    else:
        fc = (
            f"[0:a]volume={orig_vol:.2f}[a0];"
            f"[1:a]volume={music_vol:.2f}[a1];"
            "[a0][a1]amix=inputs=2:duration=first:dropout_transition=2[aout]"
        )
        cmd = [
            "ffmpeg", "-y", "-i", video_path, "-stream_loop", "-1", "-i", audio_path,
            "-filter_complex", fc,
            "-map", "0:v:0", "-map", "[aout]",
            "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", "-movflags", "+faststart", out_path,
        ]

    _run_ffmpeg(cmd, err_prefix="Audio mix into video failed")
    files = [{
        "job_id": job_id,
        "filename": out_name,
        "kind": "video",
        "mime": "video/mp4",
        "size": format_filesize(os.path.getsize(out_path)),
        "label": f"Download Video ({format_filesize(os.path.getsize(out_path))})",
    }]
    save_output_manifest(job_id, "Video Audio Mix", title, files)
    return {"files": files, "summary": f"Applied audio ({mode}) onto {title}."}


def extract_video_frames(job_id, video_path, title, count=6, progress_cb=None):
    """Extract evenly spaced PNG frames plus a contact sheet image."""
    from PIL import Image, ImageDraw

    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    meta = probe_media(video_path)
    dur = meta["duration"] or 1.0
    count = max(2, min(12, int(count or 6)))

    if progress_cb:
        progress_cb(30, f"Extracting {count} frames...")

    frame_paths = []
    files = []
    for i in range(count):
        t = (dur * i) / max(1, count)
        fname = f"frame_{i + 1:02d}.png"
        fpath = os.path.join(out_dir, fname)
        _run_ffmpeg(
            ["ffmpeg", "-y", "-ss", f"{t:.2f}", "-i", video_path, "-frames:v", "1", fpath],
            err_prefix="Frame extraction failed",
        )
        if os.path.isfile(fpath):
            frame_paths.append((t, fpath))
            files.append({
                "job_id": job_id,
                "filename": fname,
                "kind": "image",
                "mime": "image/png",
                "size": format_filesize(os.path.getsize(fpath)),
                "label": f"Frame {i + 1} ({format_timestamp(t)})",
            })

    if frame_paths:
        cols = 3 if len(frame_paths) >= 3 else len(frame_paths)
        rows = (len(frame_paths) + cols - 1) // cols
        cell_w, cell_h, pad = 420, 236, 12
        sheet = Image.new("RGB", (cols * cell_w + (cols + 1) * pad, rows * cell_h + (rows + 1) * pad), (15, 23, 42))
        draw = ImageDraw.Draw(sheet)
        for idx, (t, fp) in enumerate(frame_paths):
            with Image.open(fp) as im:
                im = im.convert("RGB")
                im.thumbnail((cell_w, cell_h))
                r, c = divmod(idx, cols)
                x = pad + c * (cell_w + pad) + (cell_w - im.width) // 2
                y = pad + r * (cell_h + pad) + (cell_h - im.height) // 2
                sheet.paste(im, (x, y))
                draw.rectangle([x + 6, y + 6, x + 68, y + 26], fill=(0, 0, 0))
                draw.text((x + 12, y + 10), format_timestamp(t), fill=(255, 255, 255))
        sheet_name = "contact_sheet.jpg"
        sheet_path = os.path.join(out_dir, sheet_name)
        sheet.save(sheet_path, "JPEG", quality=92)
        files.insert(0, {
            "job_id": job_id,
            "filename": sheet_name,
            "kind": "image",
            "mime": "image/jpeg",
            "size": format_filesize(os.path.getsize(sheet_path)),
            "label": f"Contact Sheet ({len(frame_paths)} frames)",
        })

    save_output_manifest(job_id, "Frames", title, files)
    return {"files": files, "summary": f"Extracted {len(frame_paths)} frames + contact sheet."}


def create_image_slideshow(job_id, image_paths, audio_path=None, seconds_per_slide=3.0, aspect="16:9", ken_burns=True, progress_cb=None):
    """Turn 1+ images into a smooth MP4 slideshow (optional Ken Burns zoom + audio track)."""
    from PIL import Image, ImageFilter, ImageOps

    if not image_paths:
        raise ValueError("Please upload at least 1 image.")
    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    seconds_per_slide = max(1.0, min(15.0, float(seconds_per_slide or 3.0)))

    if aspect == "9:16":
        w, h = 720, 1280
    elif aspect == "1:1":
        w, h = 1080, 1080
    else:
        w, h = 1280, 720

    # Prepare normalized slides with blurred backdrop fill so nothing looks stretched
    slide_clips = []
    fps = 24
    frames_per_slide = max(fps, int(round(seconds_per_slide * fps)))

    for idx, ip in enumerate(image_paths):
        if progress_cb:
            progress_cb(10 + int((idx / len(image_paths)) * 65), f"Rendering slide {idx + 1} of {len(image_paths)}...")
        with Image.open(ip) as raw_im:
            im = ImageOps.exif_transpose(raw_im).convert("RGB")
            bg = ImageOps.fit(im, (w, h), method=Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(24))
            fg = im.copy()
            fg.thumbnail((w, h), Image.Resampling.LANCZOS)
            bg.paste(fg, ((w - fg.width) // 2, (h - fg.height) // 2))
            slide_png = os.path.join(out_dir, f"_slide_{idx}.png")
            bg.save(slide_png, "PNG")

        clip_path = os.path.join(out_dir, f"_clip_{idx}.mp4")
        if ken_burns:
            vf = (
                f"zoompan=z='min(zoom+0.0012,1.12)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                f":d={frames_per_slide}:s={w}x{h}:fps={fps},format=yuv420p"
            )
            cmd = [
                "ffmpeg", "-y", "-i", slide_png,
                "-vf", vf, "-c:v", "libx264", "-preset", "ultrafast", "-t", str(seconds_per_slide), clip_path,
            ]
        else:
            cmd = [
                "ffmpeg", "-y", "-loop", "1", "-i", slide_png,
                "-t", str(seconds_per_slide), "-vf", f"scale={w}:{h},format=yuv420p",
                "-r", str(fps), "-c:v", "libx264", "-preset", "ultrafast", clip_path,
            ]
        _run_ffmpeg(cmd, err_prefix="Slide render failed")
        slide_clips.append(clip_path)
        os.remove(slide_png)

    list_file = os.path.join(out_dir, "_concat.txt")
    with open(list_file, "w", encoding="utf-8") as f:
        for cp in slide_clips:
            safe_cp = cp.replace("\\", "/").replace("'", "'\\''")
            f.write(f"file '{os.path.abspath(cp).replace(chr(92), '/')}'\n")

    out_name = "slideshow.mp4"
    out_path = os.path.join(out_dir, out_name)
    if progress_cb:
        progress_cb(85, "Assembling slideshow video...")

    if audio_path and os.path.isfile(audio_path):
        _run_ffmpeg([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_file,
            "-stream_loop", "-1", "-i", audio_path,
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", "-movflags", "+faststart", out_path,
        ], err_prefix="Slideshow mux failed")
    else:
        _run_ffmpeg([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_file,
            "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", out_path,
        ], err_prefix="Slideshow concat failed")

    for cp in slide_clips:
        if os.path.exists(cp):
            os.remove(cp)
    if os.path.exists(list_file):
        os.remove(list_file)

    files = [{
        "job_id": job_id,
        "filename": out_name,
        "kind": "video",
        "mime": "video/mp4",
        "size": format_filesize(os.path.getsize(out_path)),
        "label": f"Download Slideshow MP4 ({len(image_paths)} slides · {format_filesize(os.path.getsize(out_path))})",
    }]
    save_output_manifest(job_id, "Slideshow", f"{len(image_paths)} images slideshow", files)
    return {"files": files, "summary": f"Built {w}×{h} slideshow from {len(image_paths)} image(s)."}
