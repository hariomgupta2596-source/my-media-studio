import io
import mimetypes
import os
import secrets
import shutil
import time
import zipfile

from dotenv import load_dotenv
from flask import Flask, abort, jsonify, redirect, render_template, request, send_file, send_from_directory, session, url_for

from media_core import agent_ops, audio_ops, auth_store, image_ops, skills_hub, video_ops

load_dotenv()
from media_core.storage import (
    ALLOWED_AUDIO_EXTS,
    ALLOWED_IMAGE_EXTS,
    ALLOWED_VIDEO_EXTS,
    DOWNLOAD_FOLDER,
    LOCAL_THUMB_RE,
    OUTPUTS_FOLDER,
    SHORTS_FOLDER,
    cleanup_old_files,
    ensure_folders,
    get_job,
    is_safe_filename,
    is_valid_job_id,
    list_recent_outputs,
    new_job_id,
    parse_timestamp,
    run_background_job,
    sanitize_filename,
    save_uploaded_file,
)

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32)
app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024  # 500 MB upload limit
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
ASSET_VERSION = str(int(time.time()))

ensure_folders()
auth_store.init_db()


def _get_current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    user = auth_store.get_user(uid)
    if not user:
        session.pop("user_id", None)
        return None
    return user


def _get_user_gemini_key():
    hdr = (request.headers.get("X-Gemini-Key") or "").strip()
    if hdr:
        return hdr
    sess_key = (session.get("gemini_api_key") or "").strip()
    if sess_key:
        return sess_key
    user = _get_current_user()
    if user:
        return auth_store.get_user_gemini_key(user["id"])
    return ""


def _google_redirect_uri():
    override = (os.environ.get("GOOGLE_REDIRECT_URI") or "").strip()
    if override:
        return override
    return url_for("auth_google_callback", _external=True)


def _github_redirect_uri():
    override = (os.environ.get("GITHUB_REDIRECT_URI") or "").strip()
    if override:
        return override
    return url_for("auth_github_callback", _external=True)


def _safe_next_url(raw_next):
    target = (raw_next or "").strip()
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return url_for("agent_page")


def _record_job_owner(job_id, category="", title=""):
    user = _get_current_user()
    if user:
        auth_store.record_user_output(job_id, user["id"], category=category, title=title)


def _page_context(**extra):
    user = _get_current_user()
    settings = auth_store.get_user_settings(user["id"] if user else None)
    key = _get_user_gemini_key()
    ctx = {
        "asset_ver": ASSET_VERSION,
        "tts_voices": audio_ops.TTS_VOICES,
        "eq_presets": audio_ops.EQ_PRESETS,
        "image_presets": image_ops.IMAGE_PRESETS,
        "image_filters": image_ops.IMAGE_FILTERS,
        "skills": skills_hub.get_skills_catalog(),
        "agent_models": agent_ops.RECOMMENDED_CHAT_MODELS,
        "agent_image_models": agent_ops.IMAGE_MODELS,
        "agent_connected": bool(key),
        "agent_masked_key": agent_ops.mask_api_key(key),
        "current_user": user,
        "user_settings": settings,
        "google_oauth_configured": auth_store.is_google_oauth_configured(),
        "google_redirect_uri": _google_redirect_uri(),
        "github_oauth_configured": auth_store.is_github_oauth_configured(),
        "github_redirect_uri": _github_redirect_uri(),
        "smtp_configured": auth_store.is_smtp_configured(),
        "auth_setup_notice": request.args.get("auth_setup") == "1",
        "auth_error_notice": (request.args.get("auth_error") or "").strip(),
    }
    ctx.update(extra)
    return ctx


def _auth_page_context(mode, **extra):
    ctx = {
        "asset_ver": ASSET_VERSION,
        "mode": mode,
        "google_oauth_configured": auth_store.is_google_oauth_configured(),
        "google_redirect_uri": _google_redirect_uri(),
        "github_oauth_configured": auth_store.is_github_oauth_configured(),
        "github_redirect_uri": _github_redirect_uri(),
        "smtp_configured": auth_store.is_smtp_configured(),
        "setup_provider": (request.args.get("setup") or "").strip().lower(),
        "error_message": (request.args.get("error") or "").strip(),
        "info_message": (request.args.get("info") or "").strip(),
        "next_url": _safe_next_url(request.args.get("next")),
        "reset_token": "",
        "reset_valid": True,
    }
    ctx.update(extra)
    return ctx


@app.route("/favicon.ico")
def favicon_ico():
    return send_from_directory(os.path.join(app.root_path, "static"), "favicon.ico", mimetype="image/vnd.microsoft.icon")


@app.errorhandler(413)
def file_too_large(_e):
    if request.path.startswith("/api/") or request.path.startswith("/start-"):
        return jsonify({"error": "Uploaded file is too large (max 500 MB)."}), 413
    return render_template("pages/shorts.html", **_page_context(active_page="shorts", error="Uploaded file is too large (max 500 MB).")), 413


# ============================================================
# Multi-Page Website & Dedicated Studio Routes
# ============================================================

@app.route("/", methods=["GET", "POST"])
def home():
    if request.method == "POST":
        return shorts_page()
    return render_template("home.html", **_page_context(active_page="home"))


@app.route("/studio")
def studio_redirect():
    return redirect(url_for("agent_page"))


@app.route("/agent")
def agent_page():
    return render_template("pages/agent.html", **_page_context(active_page="agent"))


@app.route("/shorts", methods=["GET", "POST"])
def shorts_page():
    video = None
    error = None
    if request.method == "POST":
        cleanup_old_files()
        url = request.form.get("url", "").strip()
        if not url:
            error = "Please paste a video link first."
        else:
            try:
                video = video_ops.fetch_video_info(url)
            except Exception as e:
                error = f"Could not fetch video info: {e}"
    return render_template("pages/shorts.html", **_page_context(active_page="shorts", video=video, error=error))


@app.route("/video")
def video_page():
    return render_template("pages/video.html", **_page_context(active_page="video"))


@app.route("/audio")
def audio_page():
    return render_template("pages/audio.html", **_page_context(active_page="audio"))


@app.route("/image")
def image_page():
    return render_template("pages/image.html", **_page_context(active_page="image"))


@app.route("/skills")
def skills_page():
    return render_template("pages/skills.html", **_page_context(active_page="skills"))


@app.route("/library")
def library_page():
    return render_template("pages/library.html", **_page_context(active_page="library"))


@app.route("/profile")
def profile_page():
    return render_template("pages/profile.html", **_page_context(active_page="profile"))


@app.route("/settings")
def settings_page():
    return render_template("pages/settings.html", **_page_context(active_page="settings"))


# ============================================================
# Classic Video Downloader, Shorts Slicer & Custom Clip Routes
# ============================================================

@app.route("/upload", methods=["POST"])
def upload_video():
    cleanup_old_files()
    try:
        video_ctx = video_ops.save_local_upload(
            request.files.get("video_file"),
            request.files.get("subtitle_file"),
        )
        return render_template("pages/shorts.html", **_page_context(active_page="shorts", video=video_ctx))
    except Exception as e:
        return render_template("pages/shorts.html", **_page_context(active_page="shorts", error=str(e)))


@app.route("/local-thumb/<filename>")
def local_thumb(filename):
    m = LOCAL_THUMB_RE.fullmatch(filename)
    if not m:
        abort(404)
    return send_from_directory(os.path.abspath(DOWNLOAD_FOLDER), f"local_{m.group(1)}.jpg", mimetype="image/jpeg")


@app.route("/download", methods=["POST"])
def download():
    cleanup_old_files()
    url = request.form.get("url", "").strip()
    quality = request.form.get("quality", "best").strip()
    if not url:
        return render_template("pages/shorts.html", **_page_context(active_page="shorts", error="Missing video link."))
    if quality not in ("best", "mp3") and not quality.isdigit():
        return render_template("pages/shorts.html", **_page_context(active_page="shorts", error="Invalid download quality selected."))
    try:
        filepath, download_name = video_ops.download_url_media(url, quality)
        return send_file(filepath, as_attachment=True, download_name=download_name)
    except Exception as e:
        return render_template("pages/shorts.html", **_page_context(active_page="shorts", error=f"Could not download: {e}"))


@app.route("/download-thumbnail", methods=["POST"])
def download_thumbnail():
    cleanup_old_files()
    url = request.form.get("url", "").strip()
    if not url:
        return render_template("pages/shorts.html", **_page_context(active_page="shorts", error="Missing video link."))
    try:
        buf, content_type, filename, video_ctx = video_ops.download_url_thumbnail(url)
        if not buf:
            return render_template("pages/shorts.html", **_page_context(active_page="shorts", video=video_ctx, error="No thumbnail available for this video."))
        return send_file(buf, mimetype=content_type, as_attachment=True, download_name=filename)
    except Exception as e:
        return render_template("pages/shorts.html", **_page_context(active_page="shorts", error=f"Could not download thumbnail: {e}"))


@app.route("/download-subtitles", methods=["POST"])
def download_subtitles():
    cleanup_old_files()
    url = request.form.get("url", "").strip()
    fmt = request.form.get("sub_format", "txt").strip().lower()
    if fmt not in ("txt", "srt"):
        fmt = "txt"
    if not url:
        return render_template("pages/shorts.html", **_page_context(active_page="shorts", error="Missing video link."))

    os.makedirs(DOWNLOAD_FOLDER, exist_ok=True)
    sub_dir = os.path.join(DOWNLOAD_FOLDER, f"sub_{new_job_id()}")
    os.makedirs(sub_dir, exist_ok=True)
    try:
        info, lang, src_sub = video_ops.fetch_url_subtitles(url, sub_dir)
        if not lang:
            return render_template(
                "pages/shorts.html",
                **_page_context(
                    active_page="shorts",
                    video=video_ops.build_video_context(info, url),
                    error="No subtitles or captions were found for this video.",
                ),
            )
        if not src_sub:
            raise RuntimeError("Subtitle file was not produced by yt-dlp.")
        base_name = sanitize_filename(info.get("title"), "transcript")
        if fmt == "srt":
            srt_path = os.path.join(sub_dir, "converted.srt")
            video_ops.convert_to_srt_file(src_sub, srt_path)
            with open(srt_path, "rb") as f:
                data = f.read()
            return send_file(
                io.BytesIO(data),
                mimetype="application/x-subrip",
                as_attachment=True,
                download_name=f"{base_name}.{lang}.srt",
            )
        with open(src_sub, "r", encoding="utf-8", errors="replace") as f:
            text = video_ops.subtitle_to_text(f.read())
        return send_file(
            io.BytesIO(text.encode("utf-8")),
            mimetype="text/plain; charset=utf-8",
            as_attachment=True,
            download_name=f"{base_name}.{lang}.txt",
        )
    except Exception as e:
        return render_template("pages/shorts.html", **_page_context(active_page="shorts", error=f"Could not download transcript: {e}"))
    finally:
        shutil.rmtree(sub_dir, ignore_errors=True)


@app.route("/start-shorts", methods=["POST"])
def start_shorts():
    try:
        url, clip_length, max_clips, aspect, burn_captions, hook_text = video_ops.validate_batch_params(request.form)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    cleanup_old_files(protect_url=url)
    job_id = new_job_id()

    def _work(cb):
        clips, video_ctx = video_ops.execute_batch_shorts(
            job_id, url, clip_length, max_clips, aspect, burn_captions, hook_text, cb
        )
        return {"shorts": clips, "source_title": video_ctx["title"]}

    run_background_job(job_id, _work, output_cleanup_dir=os.path.join(SHORTS_FOLDER, job_id))
    _record_job_owner(job_id)
    return jsonify({"job_id": job_id})


@app.route("/start-custom-short", methods=["POST"])
def start_custom_short():
    try:
        url, start_sec, end_sec, aspect, output_format, burn_captions, hook_text = video_ops.validate_custom_params(
            request.form
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    cleanup_old_files(protect_url=url)
    job_id = new_job_id()

    def _work(cb):
        clips, video_ctx = video_ops.execute_custom_short(
            job_id, url, start_sec, end_sec, aspect, output_format, burn_captions, hook_text, cb
        )
        return {"shorts": clips, "source_title": video_ctx["title"]}

    run_background_job(job_id, _work, output_cleanup_dir=os.path.join(SHORTS_FOLDER, job_id))
    _record_job_owner(job_id)
    return jsonify({"job_id": job_id})


@app.route("/job-status/<job_id>")
def job_status(job_id):
    if not is_valid_job_id(job_id):
        abort(404)
    job = get_job(job_id)
    if not job:
        return jsonify({"error": "Job not found or expired."}), 404
    return jsonify(job)


@app.route("/create-shorts", methods=["POST"])
def create_shorts():
    try:
        url, clip_length, max_clips, aspect, burn_captions, hook_text = video_ops.validate_batch_params(request.form)
    except ValueError as e:
        return render_template("pages/shorts.html", **_page_context(active_page="shorts", error=str(e)))
    cleanup_old_files(protect_url=url)
    job_id = new_job_id()
    try:
        clips, video_ctx = video_ops.execute_batch_shorts(
            job_id, url, clip_length, max_clips, aspect, burn_captions, hook_text
        )
        return render_template(
            "pages/shorts.html",
            **_page_context(active_page="shorts", video=video_ctx, shorts=clips, source_title=video_ctx["title"], job_id=job_id),
        )
    except Exception as e:
        shutil.rmtree(os.path.join(SHORTS_FOLDER, job_id), ignore_errors=True)
        return render_template("pages/shorts.html", **_page_context(active_page="shorts", error=f"Could not create shorts: {e}"))


@app.route("/create-custom-short", methods=["POST"])
def create_custom_short():
    try:
        url, start_sec, end_sec, aspect, output_format, burn_captions, hook_text = video_ops.validate_custom_params(
            request.form
        )
    except ValueError as e:
        return render_template("pages/shorts.html", **_page_context(active_page="shorts", error=str(e)))
    cleanup_old_files(protect_url=url)
    job_id = new_job_id()
    try:
        clips, video_ctx = video_ops.execute_custom_short(
            job_id, url, start_sec, end_sec, aspect, output_format, burn_captions, hook_text
        )
        return render_template(
            "pages/shorts.html",
            **_page_context(active_page="shorts", video=video_ctx, shorts=clips, source_title=video_ctx["title"], job_id=job_id),
        )
    except Exception as e:
        shutil.rmtree(os.path.join(SHORTS_FOLDER, job_id), ignore_errors=True)
        return render_template("pages/shorts.html", **_page_context(active_page="shorts", error=f"Could not create custom short: {e}"))


@app.route("/shorts/<job_id>/<filename>")
def download_short(job_id, filename):
    if not is_valid_job_id(job_id) or not is_safe_filename(filename) or not filename.endswith((".mp4", ".gif")):
        abort(404)
    return send_from_directory(os.path.abspath(os.path.join(SHORTS_FOLDER, job_id)), filename, as_attachment=True)


@app.route("/preview/<job_id>/<filename>")
def preview_short(job_id, filename):
    if not is_valid_job_id(job_id) or not is_safe_filename(filename) or not filename.endswith((".mp4", ".gif")):
        abort(404)
    mime = "image/gif" if filename.endswith(".gif") else "video/mp4"
    return send_from_directory(os.path.abspath(os.path.join(SHORTS_FOLDER, job_id)), filename, mimetype=mime)


@app.route("/shorts/<job_id>/all.zip")
def download_all_shorts(job_id):
    if not is_valid_job_id(job_id):
        abort(404)
    job_dir = os.path.abspath(os.path.join(SHORTS_FOLDER, job_id))
    if not os.path.isdir(job_dir):
        return render_template("pages/shorts.html", **_page_context(active_page="shorts", error="Shorts folder not found."))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for name in sorted(os.listdir(job_dir)):
            if name.endswith((".mp4", ".gif")):
                zf.write(os.path.join(job_dir, name), arcname=name)
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name=f"shorts_{job_id}.zip")


# ============================================================
# Unified Video Studio APIs (ai-video-editor + FFmpeg Suite)
# ============================================================

def _resolve_video_input(form, files, field="video_file"):
    """Accept either an uploaded video file or an existing source URL / local:// ref."""
    uploaded = files.get(field)
    if uploaded and uploaded.filename:
        path, stem, _ = save_uploaded_file(uploaded, ALLOWED_VIDEO_EXTS, prefix="vid")
        return path, stem, None
    source_url = (form.get("source_url") or "").strip()
    if source_url:
        return None, None, source_url
    raise ValueError("Please upload a video file (or paste a source URL).")


@app.route("/api/video/autocut", methods=["POST"])
def api_video_autocut():
    try:
        path, stem, source_url = _resolve_video_input(request.form, request.files)
        noise_db = float(request.form.get("noise_db", -32))
        min_silence = max(0.2, min(5.0, float(request.form.get("min_silence", 0.5))))
        pace = request.form.get("pace", "natural")
        normalize_lufs = request.form.get("normalize_lufs") in ("1", "true", "on", "yes")
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    cleanup_old_files(protect_url=source_url)
    job_id = new_job_id()

    def _work(cb):
        src_path, title = path, stem
        if not src_path:
            src_path, vctx = video_ops.get_source_video(source_url, progress_cb=cb)
            title = vctx["title"]
        return video_ops.auto_cut_silence(
            job_id, src_path, title, noise_db=noise_db, min_silence=min_silence,
            pace=pace, normalize_lufs=normalize_lufs, progress_cb=cb,
        )

    run_background_job(job_id, _work, output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, job_id))
    _record_job_owner(job_id)
    return jsonify({"job_id": job_id})


@app.route("/api/video/transform", methods=["POST"])
def api_video_transform():
    try:
        path, stem, _ = _resolve_video_input(request.form, request.files)
        if not path:
            raise ValueError("Please upload a video file to transform.")
        out_format = request.form.get("out_format", "mp4")
        resolution = request.form.get("resolution", "keep")
        speed = float(request.form.get("speed", 1.0))
        mute = request.form.get("mute") in ("1", "true", "on", "yes")
        reverse = request.form.get("reverse") in ("1", "true", "on", "yes")
        normalize_lufs = request.form.get("normalize_lufs") in ("1", "true", "on", "yes")
        compress = request.form.get("compress", "balanced")
        start_sec = parse_timestamp(request.form.get("start_time", ""))
        end_sec = parse_timestamp(request.form.get("end_time", ""))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    cleanup_old_files()
    job_id = new_job_id()
    run_background_job(
        job_id,
        lambda cb: video_ops.transform_video(
            job_id, path, stem, out_format=out_format, resolution=resolution, speed=speed,
            mute=mute, reverse=reverse, normalize_lufs=normalize_lufs, compress=compress,
            start_sec=start_sec, end_sec=end_sec, progress_cb=cb,
        ),
        output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, job_id),
    )
    _record_job_owner(job_id)
    return jsonify({"job_id": job_id})


@app.route("/api/video/merge", methods=["POST"])
def api_video_merge():
    try:
        uploads = [f for f in request.files.getlist("video_files") if f and f.filename]
        if len(uploads) < 2:
            raise ValueError("Please select at least 2 video files to merge.")
        paths = [save_uploaded_file(f, ALLOWED_VIDEO_EXTS, prefix="mrg")[0] for f in uploads[:8]]
        aspect = request.form.get("aspect", "16:9")
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    cleanup_old_files()
    job_id = new_job_id()
    run_background_job(
        job_id,
        lambda cb: video_ops.merge_videos(job_id, paths, aspect=aspect, progress_cb=cb),
        output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, job_id),
    )
    _record_job_owner(job_id)
    return jsonify({"job_id": job_id})


@app.route("/api/video/mix-audio", methods=["POST"])
def api_video_mix_audio():
    try:
        vpath, vstem, _ = save_uploaded_file(request.files.get("video_file"), ALLOWED_VIDEO_EXTS, prefix="va")
        apath, _, _ = save_uploaded_file(request.files.get("audio_file"), ALLOWED_AUDIO_EXTS, prefix="au")
        mode = request.form.get("mode", "mix")
        music_vol = max(0.05, min(2.5, float(request.form.get("music_vol", 0.35))))
        orig_vol = max(0.0, min(2.5, float(request.form.get("orig_vol", 1.0))))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    cleanup_old_files()
    job_id = new_job_id()
    run_background_job(
        job_id,
        lambda cb: video_ops.mix_audio_into_video(
            job_id, vpath, apath, vstem, mode=mode, music_vol=music_vol, orig_vol=orig_vol, progress_cb=cb
        ),
        output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, job_id),
    )
    _record_job_owner(job_id)
    return jsonify({"job_id": job_id})


@app.route("/api/video/frames", methods=["POST"])
def api_video_frames():
    try:
        vpath, vstem, _ = save_uploaded_file(request.files.get("video_file"), ALLOWED_VIDEO_EXTS, prefix="frm")
        count = int(request.form.get("count", 6))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    cleanup_old_files()
    job_id = new_job_id()
    run_background_job(
        job_id,
        lambda cb: video_ops.extract_video_frames(job_id, vpath, vstem, count=count, progress_cb=cb),
        output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, job_id),
    )
    _record_job_owner(job_id)
    return jsonify({"job_id": job_id})


@app.route("/api/video/slideshow", methods=["POST"])
def api_video_slideshow():
    try:
        uploads = [f for f in request.files.getlist("image_files") if f and f.filename]
        if not uploads:
            raise ValueError("Please upload at least 1 image for the slideshow.")
        img_paths = [save_uploaded_file(f, ALLOWED_IMAGE_EXTS, prefix="sld")[0] for f in uploads[:20]]
        audio_file = request.files.get("audio_file")
        audio_path = save_uploaded_file(audio_file, ALLOWED_AUDIO_EXTS, prefix="sld_a")[0] if (audio_file and audio_file.filename) else None
        secs = float(request.form.get("seconds_per_slide", 3.0))
        aspect = request.form.get("aspect", "16:9")
        ken_burns = request.form.get("ken_burns") in ("1", "true", "on", "yes")
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    cleanup_old_files()
    job_id = new_job_id()
    run_background_job(
        job_id,
        lambda cb: video_ops.create_image_slideshow(
            job_id, img_paths, audio_path=audio_path, seconds_per_slide=secs,
            aspect=aspect, ken_burns=ken_burns, progress_cb=cb,
        ),
        output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, job_id),
    )
    _record_job_owner(job_id)
    return jsonify({"job_id": job_id})


# ============================================================
# Audio Studio APIs (TTS, Whisper Transcribe, Edit, Mix, Visualizer)
# ============================================================

@app.route("/api/audio/tts", methods=["POST"])
def api_audio_tts():
    text = (request.form.get("text") or "").strip()
    if not text:
        return jsonify({"error": "Please enter some text for the voiceover."}), 400
    try:
        voice = request.form.get("voice", "en-US-AndrewNeural")
        rate_pct = int(request.form.get("rate_pct", 0))
        pitch_hz = int(request.form.get("pitch_hz", 0))
        out_format = request.form.get("out_format", "mp3")
    except ValueError:
        return jsonify({"error": "Rate and pitch must be whole numbers."}), 400

    cleanup_old_files()
    job_id = new_job_id()
    run_background_job(
        job_id,
        lambda cb: audio_ops.generate_tts(
            job_id, text, voice=voice, rate_pct=rate_pct, pitch_hz=pitch_hz, out_format=out_format, progress_cb=cb
        ),
        output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, job_id),
    )
    _record_job_owner(job_id)
    return jsonify({"job_id": job_id})


@app.route("/api/audio/transcribe", methods=["POST"])
def api_audio_transcribe():
    try:
        path, stem, _ = save_uploaded_file(
            request.files.get("media_file"), ALLOWED_VIDEO_EXTS | ALLOWED_AUDIO_EXTS, prefix="whp"
        )
        language = request.form.get("language", "auto")
        model_size = request.form.get("model_size", "tiny")
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    cleanup_old_files()
    job_id = new_job_id()
    run_background_job(
        job_id,
        lambda cb: audio_ops.transcribe_media(
            job_id, path, stem, language=language, model_size=model_size, progress_cb=cb
        ),
        output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, job_id),
    )
    _record_job_owner(job_id)
    return jsonify({"job_id": job_id})


@app.route("/api/audio/process", methods=["POST"])
def api_audio_process():
    try:
        path, stem, _ = save_uploaded_file(
            request.files.get("audio_file"), ALLOWED_AUDIO_EXTS | ALLOWED_VIDEO_EXTS, prefix="aud"
        )
        out_format = request.form.get("out_format", "mp3")
        bitrate = request.form.get("bitrate", "192k")
        start_sec = parse_timestamp(request.form.get("start_time", ""))
        end_sec = parse_timestamp(request.form.get("end_time", ""))
        speed = float(request.form.get("speed", 1.0))
        volume = float(request.form.get("volume", 1.0))
        fade_in = float(request.form.get("fade_in", 0.0) or 0.0)
        fade_out = float(request.form.get("fade_out", 0.0) or 0.0)
        normalize_lufs = request.form.get("normalize_lufs") in ("1", "true", "on", "yes")
        eq_preset = request.form.get("eq_preset", "none")
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    cleanup_old_files()
    job_id = new_job_id()
    run_background_job(
        job_id,
        lambda cb: audio_ops.process_audio(
            job_id, path, stem, out_format=out_format, bitrate=bitrate,
            start_sec=start_sec, end_sec=end_sec, speed=speed, volume=volume,
            fade_in=fade_in, fade_out=fade_out, normalize_lufs=normalize_lufs,
            eq_preset=eq_preset, progress_cb=cb,
        ),
        output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, job_id),
    )
    _record_job_owner(job_id)
    return jsonify({"job_id": job_id})


@app.route("/api/audio/mix", methods=["POST"])
def api_audio_mix():
    try:
        path_a, _, _ = save_uploaded_file(request.files.get("audio_a"), ALLOWED_AUDIO_EXTS, prefix="mxa")
        path_b, _, _ = save_uploaded_file(request.files.get("audio_b"), ALLOWED_AUDIO_EXTS, prefix="mxb")
        mode = request.form.get("mode", "mix")
        vol_a = max(0.05, min(2.5, float(request.form.get("vol_a", 1.0))))
        vol_b = max(0.05, min(2.5, float(request.form.get("vol_b", 0.4))))
        out_format = request.form.get("out_format", "mp3")
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    cleanup_old_files()
    job_id = new_job_id()
    run_background_job(
        job_id,
        lambda cb: audio_ops.mix_or_join_audio(
            job_id, path_a, path_b, mode=mode, vol_a=vol_a, vol_b=vol_b, out_format=out_format, progress_cb=cb
        ),
        output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, job_id),
    )
    _record_job_owner(job_id)
    return jsonify({"job_id": job_id})


@app.route("/api/audio/visualizer", methods=["POST"])
def api_audio_visualizer():
    try:
        path, stem, _ = save_uploaded_file(request.files.get("audio_file"), ALLOWED_AUDIO_EXTS, prefix="viz")
        title = (request.form.get("title") or stem).strip()
        style = request.form.get("style", "bars")
        color = request.form.get("color", "#38bdf8")
        aspect = request.form.get("aspect", "16:9")
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    cleanup_old_files()
    job_id = new_job_id()
    run_background_job(
        job_id,
        lambda cb: audio_ops.create_waveform_video(
            job_id, path, title, style=style, color=color, aspect=aspect, progress_cb=cb
        ),
        output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, job_id),
    )
    _record_job_owner(job_id)
    return jsonify({"job_id": job_id})


# ============================================================
# Image Studio APIs (Edit, Grade, Text Designer, Tile, Collage)
# ============================================================

@app.route("/api/image/process", methods=["POST"])
def api_image_process():
    try:
        path, stem, _ = save_uploaded_file(request.files.get("image_file"), ALLOWED_IMAGE_EXTS, prefix="img")
        preset = request.form.get("preset", "custom")
        width = request.form.get("width") or None
        height = request.form.get("height") or None
        fit_mode = request.form.get("fit_mode", "cover")
        out_format = request.form.get("out_format", "png")
        quality = int(request.form.get("quality", 88))
        filter_name = request.form.get("filter_name", "none")
        brightness = float(request.form.get("brightness", 1.0))
        contrast = float(request.form.get("contrast", 1.0))
        saturation = float(request.form.get("saturation", 1.0))
        sharpness = float(request.form.get("sharpness", 1.0))
        rotate = int(request.form.get("rotate", 0))
        flip_h = request.form.get("flip_h") in ("1", "true", "on", "yes")
        headline = request.form.get("headline", "")
        subtitle = request.form.get("subtitle", "")
        badge_text = request.form.get("badge_text", "")
        accent_color = request.form.get("accent_color", "#6366f1")
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    cleanup_old_files()
    job_id = new_job_id()
    run_background_job(
        job_id,
        lambda cb: image_ops.process_image(
            job_id, path, stem, preset=preset, width=width, height=height, fit_mode=fit_mode,
            out_format=out_format, quality=quality, filter_name=filter_name,
            brightness=brightness, contrast=contrast, saturation=saturation, sharpness=sharpness,
            rotate=rotate, flip_h=flip_h, headline=headline, subtitle=subtitle,
            badge_text=badge_text, accent_color=accent_color, progress_cb=cb,
        ),
        output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, job_id),
    )
    _record_job_owner(job_id)
    return jsonify({"job_id": job_id})


@app.route("/api/image/seamless", methods=["POST"])
def api_image_seamless():
    try:
        path, stem, _ = save_uploaded_file(request.files.get("image_file"), ALLOWED_IMAGE_EXTS, prefix="tex")
        size = int(request.form.get("size", 512))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    cleanup_old_files()
    job_id = new_job_id()
    run_background_job(
        job_id,
        lambda cb: image_ops.make_seamless_tile(job_id, path, stem, size=size, progress_cb=cb),
        output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, job_id),
    )
    _record_job_owner(job_id)
    return jsonify({"job_id": job_id})


@app.route("/api/image/collage", methods=["POST"])
def api_image_collage():
    try:
        uploads = [f for f in request.files.getlist("image_files") if f and f.filename]
        if len(uploads) < 2:
            raise ValueError("Please upload at least 2 images for a collage.")
        paths = [save_uploaded_file(f, ALLOWED_IMAGE_EXTS, prefix="col")[0] for f in uploads[:9]]
        cols = int(request.form.get("cols", 2))
        cell_size = int(request.form.get("cell_size", 480))
        gap = int(request.form.get("gap", 12))
        bg_color = request.form.get("bg_color", "#0f172a")
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    cleanup_old_files()
    job_id = new_job_id()
    run_background_job(
        job_id,
        lambda cb: image_ops.create_collage(
            job_id, paths, cols=cols, cell_size=cell_size, gap=gap, bg_color=bg_color, progress_cb=cb
        ),
        output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, job_id),
    )
    _record_job_owner(job_id)
    return jsonify({"job_id": job_id})


# ============================================================
# Unified Outputs Library & Skills Hub APIs
# ============================================================

@app.route("/outputs/<job_id>/<filename>")
def serve_output(job_id, filename):
    if not is_valid_job_id(job_id) or not is_safe_filename(filename) or filename == "manifest.json":
        abort(404)
    as_dl = request.args.get("dl") == "1"
    mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return send_from_directory(
        os.path.abspath(os.path.join(OUTPUTS_FOLDER, job_id)),
        filename,
        as_attachment=as_dl,
        mimetype=mime,
    )


@app.route("/outputs/<job_id>/all.zip")
def download_all_outputs(job_id):
    if not is_valid_job_id(job_id):
        abort(404)
    out_dir = os.path.abspath(os.path.join(OUTPUTS_FOLDER, job_id))
    if not os.path.isdir(out_dir):
        abort(404)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for name in sorted(os.listdir(out_dir)):
            if name != "manifest.json" and os.path.isfile(os.path.join(out_dir, name)):
                zf.write(os.path.join(out_dir, name), arcname=name)
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name=f"media_{job_id}.zip")


@app.route("/api/outputs")
def api_outputs_list():
    items = list_recent_outputs(limit=40)
    user = _get_current_user()
    if user:
        owned = auth_store.get_user_output_ids(user["id"])
        items = [it for it in items if it["job_id"] in owned]
    return jsonify({"items": items[:24]})


@app.route("/api/outputs/<job_id>", methods=["DELETE"])
def api_outputs_delete(job_id):
    if not is_valid_job_id(job_id):
        abort(404)
    user = _get_current_user()
    if user and job_id not in auth_store.get_user_output_ids(user["id"]):
        return jsonify({"error": "Not found in your library."}), 404
    out_dir = os.path.abspath(os.path.join(OUTPUTS_FOLDER, job_id))
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir, ignore_errors=True)
    return jsonify({"deleted": True})


@app.route("/api/skills")
def api_skills():
    return jsonify(skills_hub.get_skills_catalog())


@app.route("/api/skills/prompt", methods=["POST"])
def api_skills_prompt():
    data = request.get_json(silent=True) or request.form
    return jsonify(
        skills_hub.build_skill_prompt(
            skill_type=data.get("skill_type", "scenario"),
            topic=data.get("topic", ""),
            style=data.get("style", ""),
            language=data.get("language", "en"),
            extra=data.get("extra", ""),
        )
    )


@app.route("/api/skills/launch-sam", methods=["POST"])
def api_skills_launch_sam():
    try:
        return jsonify(skills_hub.launch_sam())
    except Exception as e:
        return jsonify({"error": str(e)}), 404


# ============================================================
# Studio AI Agent APIs (Per-User Google Gemini Account)
# ============================================================

@app.route("/api/agent/status")
def api_agent_status():
    key = _get_user_gemini_key()
    return jsonify({
        "connected": bool(key),
        "masked_key": agent_ops.mask_api_key(key),
        "default_model": agent_ops.DEFAULT_CHAT_MODEL,
        "models": agent_ops.RECOMMENDED_CHAT_MODELS,
        "image_models": agent_ops.IMAGE_MODELS,
    })


@app.route("/api/agent/connect", methods=["POST"])
def api_agent_connect():
    data = request.get_json(silent=True) or request.form
    api_key = (data.get("api_key") or "").strip()
    if not api_key:
        return jsonify({"error": "Please paste your Google Gemini API key."}), 400
    try:
        info = agent_ops.validate_and_list_models(api_key)
    except Exception as e:
        return jsonify({"error": str(e)}), 400
    session["gemini_api_key"] = api_key
    user = _get_current_user()
    saved_to_profile = False
    if user:
        auth_store.save_user_gemini_key(user["id"], api_key)
        saved_to_profile = True
    return jsonify({
        "connected": True,
        "saved_to_profile": saved_to_profile,
        "masked_key": info["masked_key"],
        "models": info["models"],
        "account_model_count": info["account_model_count"],
    })


@app.route("/api/agent/disconnect", methods=["POST"])
def api_agent_disconnect():
    session.pop("gemini_api_key", None)
    user = _get_current_user()
    if user and (request.get_json(silent=True) or {}).get("forget", True):
        auth_store.save_user_gemini_key(user["id"], "")
    return jsonify({"connected": False})


@app.route("/api/agent/upload", methods=["POST"])
def api_agent_upload():
    uploads = [f for f in request.files.getlist("files") if f and f.filename]
    if not uploads:
        return jsonify({"error": "Please select at least one file to attach."}), 400
    allowed = ALLOWED_VIDEO_EXTS | ALLOWED_AUDIO_EXTS | ALLOWED_IMAGE_EXTS
    attached = []
    try:
        for f in uploads[:10]:
            path, orig_name, ext = save_uploaded_file(f, allowed, prefix="agt")
            attached.append(agent_ops.register_agent_file(path, orig_name + ext, ext))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"files": attached})


@app.route("/api/agent/chat", methods=["POST"])
def api_agent_chat():
    api_key = _get_user_gemini_key()
    if not api_key:
        return jsonify({"error": "Please connect your Google Gemini account (API key) first."}), 401
    data = request.get_json(silent=True) or {}
    message = (data.get("message") or "").strip()
    model = (data.get("model") or agent_ops.DEFAULT_CHAT_MODEL).strip()
    prev_id = data.get("previous_interaction_id") or None
    attachments = data.get("attachments") or []
    try:
        result = agent_ops.run_agent_turn(
            api_key=api_key,
            message=message,
            model=model,
            previous_interaction_id=prev_id,
            attachments=attachments,
        )
        for _ev in result.get("tool_events") or []:
            if _ev.get("job_id"):
                _record_job_owner(_ev["job_id"], category=_ev.get("tool", ""), title=_ev.get("label", ""))
        return jsonify(result)
    except Exception as e:
        return jsonify({"error": f"Agent error: {e}"}), 500


# ============================================================
# Multi-Provider Auth (Supabase-Style), Profile & Settings
# ============================================================

def _complete_login_session(user, next_url=None):
    session["user_id"] = user["id"]
    saved_key = auth_store.get_user_gemini_key(user["id"])
    if saved_key:
        session["gemini_api_key"] = saved_key
    return {
        "authenticated": True,
        "user": user,
        "settings": auth_store.get_user_settings(user["id"]),
        "gemini": {"connected": bool(saved_key), "masked_key": agent_ops.mask_api_key(saved_key)},
        "redirect": _safe_next_url(next_url),
    }


@app.route("/login")
def login_page():
    if _get_current_user():
        return redirect(_safe_next_url(request.args.get("next")))
    return render_template("auth.html", **_auth_page_context("login"))


@app.route("/signup")
def signup_page():
    if _get_current_user():
        return redirect(_safe_next_url(request.args.get("next")))
    return render_template("auth.html", **_auth_page_context("signup"))


@app.route("/forgot-password")
def forgot_password_page():
    return render_template("auth.html", **_auth_page_context("forgot"))


@app.route("/reset-password/<token>")
def reset_password_page(token):
    valid = auth_store.is_valid_reset_token(token)
    return render_template("auth.html", **_auth_page_context("reset", reset_token=token, reset_valid=valid))


@app.route("/auth/email/signup", methods=["POST"])
def auth_email_signup():
    data = request.get_json(silent=True) or request.form
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    next_url = data.get("next")
    try:
        user = auth_store.register_email_user(name, email, password)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    payload = _complete_login_session(user, next_url)
    payload["provider"] = "email"
    return jsonify(payload), 201


@app.route("/auth/email/login", methods=["POST"])
def auth_email_login():
    data = request.get_json(silent=True) or request.form
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    next_url = data.get("next")
    try:
        user = auth_store.authenticate_email_user(email, password)
    except ValueError as e:
        return jsonify({"error": str(e)}), 401
    payload = _complete_login_session(user, next_url)
    payload["provider"] = "email"
    return jsonify(payload)


@app.route("/auth/email/forgot", methods=["POST"])
def auth_email_forgot():
    data = request.get_json(silent=True) or request.form
    email = (data.get("email") or "").strip().lower()
    try:
        raw_token, user_email = auth_store.create_password_reset(email)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    # Generic message avoids leaking whether an email is registered
    generic_msg = "If an account exists for that email, a password reset link is ready."
    if not raw_token:
        return jsonify({"ok": True, "message": generic_msg, "email_sent": False})

    reset_url = url_for("reset_password_page", token=raw_token, _external=True)
    if auth_store.is_smtp_configured():
        try:
            auth_store.send_password_reset_email(user_email, reset_url)
            return jsonify({"ok": True, "message": generic_msg, "email_sent": True})
        except Exception:
            return jsonify({"error": "Could not send reset email right now. Please check SMTP configuration."}), 500

    if not os.environ.get("VERCEL"):
        return jsonify({
            "ok": True,
            "message": "SMTP is not configured locally. Use this one-time local reset link (valid for 1 hour):",
            "email_sent": False,
            "dev_reset_url": reset_url,
        })

    return jsonify({
        "ok": True,
        "message": "Password reset emails require SMTP_HOST / SMTP_FROM environment variables on this deployment. Add them in Vercel settings or sign in via an OAuth provider.",
        "email_sent": False,
    })


@app.route("/auth/email/reset", methods=["POST"])
def auth_email_reset():
    data = request.get_json(silent=True) or request.form
    token = (data.get("token") or "").strip()
    new_password = data.get("password") or ""
    try:
        user = auth_store.reset_password_with_token(token, new_password)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    payload = _complete_login_session(user, data.get("next"))
    payload["provider"] = "email"
    return jsonify(payload)


@app.route("/auth/google/login")
def auth_google_login():
    if not auth_store.is_google_oauth_configured():
        return redirect(url_for("login_page", setup="google"))
    state = secrets.token_urlsafe(24)
    verifier, challenge = auth_store.build_pkce_pair()
    session["oauth_state"] = state
    session["oauth_code_verifier"] = verifier
    session["oauth_next"] = _safe_next_url(request.args.get("next"))
    auth_url = auth_store.build_google_auth_url(_google_redirect_uri(), state, challenge)
    return redirect(auth_url)


@app.route("/auth/google/callback")
def auth_google_callback():
    err = request.args.get("error")
    if err:
        return redirect(url_for("login_page", error=f"Google sign-in cancelled: {err}"))
    state = request.args.get("state") or ""
    expected_state = session.pop("oauth_state", "")
    verifier = session.pop("oauth_code_verifier", "")
    next_url = session.pop("oauth_next", None)
    code = request.args.get("code") or ""

    if not expected_state or not secrets.compare_digest(state, expected_state):
        return redirect(url_for("login_page", error="Invalid OAuth state. Please try signing in again."))
    if not code or not verifier:
        return redirect(url_for("login_page", error="Missing authorization code from Google."))

    try:
        profile = auth_store.exchange_google_code(code, _google_redirect_uri(), verifier)
        user = auth_store.upsert_user(profile)
        _complete_login_session(user, next_url)
        resp = redirect(_safe_next_url(next_url))
        resp.set_cookie("mms_last_provider", "google", max_age=60 * 60 * 24 * 90, samesite="Lax")
        return resp
    except Exception as e:
        return redirect(url_for("login_page", error=f"Google sign-in failed: {e}"))


@app.route("/auth/github/login")
def auth_github_login():
    if not auth_store.is_github_oauth_configured():
        return redirect(url_for("login_page", setup="github"))
    state = secrets.token_urlsafe(24)
    session["gh_oauth_state"] = state
    session["oauth_next"] = _safe_next_url(request.args.get("next"))
    return redirect(auth_store.build_github_auth_url(_github_redirect_uri(), state))


@app.route("/auth/github/callback")
def auth_github_callback():
    err = request.args.get("error")
    if err:
        return redirect(url_for("login_page", error=f"GitHub sign-in cancelled: {err}"))
    state = request.args.get("state") or ""
    expected_state = session.pop("gh_oauth_state", "")
    next_url = session.pop("oauth_next", None)
    code = request.args.get("code") or ""

    if not expected_state or not secrets.compare_digest(state, expected_state):
        return redirect(url_for("login_page", error="Invalid GitHub OAuth state. Please try again."))
    if not code:
        return redirect(url_for("login_page", error="Missing authorization code from GitHub."))

    try:
        profile = auth_store.exchange_github_code(code, _github_redirect_uri())
        user = auth_store.upsert_user(profile)
        _complete_login_session(user, next_url)
        resp = redirect(_safe_next_url(next_url))
        resp.set_cookie("mms_last_provider", "github", max_age=60 * 60 * 24 * 90, samesite="Lax")
        return resp
    except Exception as e:
        return redirect(url_for("login_page", error=f"GitHub sign-in failed: {e}"))


@app.route("/auth/local/login", methods=["POST"])
def auth_local_login():
    data = request.get_json(silent=True) or request.form
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    if not email:
        return jsonify({"error": "Please enter your email address."}), 400
    try:
        user = auth_store.upsert_user({"name": name or email.split("@")[0], "email": email, "provider": "local"})
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify(_complete_login_session(user, data.get("next")))


@app.route("/auth/logout", methods=["POST"])
def auth_logout():
    session.pop("user_id", None)
    session.pop("gemini_api_key", None)
    session.pop("oauth_state", None)
    session.pop("gh_oauth_state", None)
    session.pop("oauth_code_verifier", None)
    session.pop("oauth_next", None)
    return jsonify({"authenticated": False})


@app.route("/api/account/me")
def api_account_me():
    user = _get_current_user()
    settings = auth_store.get_user_settings(user["id"] if user else None)
    key = _get_user_gemini_key()
    return jsonify({
        "authenticated": bool(user),
        "google_oauth_configured": auth_store.is_google_oauth_configured(),
        "github_oauth_configured": auth_store.is_github_oauth_configured(),
        "smtp_configured": auth_store.is_smtp_configured(),
        "redirect_uri": _google_redirect_uri(),
        "github_redirect_uri": _github_redirect_uri(),
        "user": user,
        "settings": settings,
        "gemini": {"connected": bool(key), "masked_key": agent_ops.mask_api_key(key)},
    })


@app.route("/api/account/password", methods=["POST"])
def api_account_password():
    user = _get_current_user()
    if not user:
        return jsonify({"error": "Please sign in first."}), 401
    data = request.get_json(silent=True) or request.form
    current_pw = data.get("current_password") or ""
    new_pw = data.get("new_password") or ""
    try:
        auth_store.change_user_password(user["id"], current_pw, new_pw)
        return jsonify({"ok": True})
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/account/profile", methods=["POST"])
def api_account_profile():
    user = _get_current_user()
    if not user:
        return jsonify({"error": "Please sign in first."}), 401
    data = request.get_json(silent=True) or request.form
    try:
        updated = auth_store.update_user_profile(user["id"], data.get("name", ""))
        return jsonify({"user": updated})
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/account/settings", methods=["POST"])
def api_account_settings():
    user = _get_current_user()
    if not user:
        return jsonify({"error": "Please sign in to save your settings."}), 401
    data = request.get_json(silent=True) or request.form.to_dict()
    settings = auth_store.update_user_settings(user["id"], data)
    return jsonify({"settings": settings})


@app.route("/api/account/gemini-key", methods=["POST"])
def api_account_save_gemini_key():
    user = _get_current_user()
    if not user:
        return jsonify({"error": "Please sign in first."}), 401
    data = request.get_json(silent=True) or request.form
    api_key = (data.get("api_key") or "").strip()
    if not api_key:
        return jsonify({"error": "Please paste your Google Gemini API key."}), 400
    try:
        info = agent_ops.validate_and_list_models(api_key)
    except Exception as e:
        return jsonify({"error": str(e)}), 400
    auth_store.save_user_gemini_key(user["id"], api_key)
    session["gemini_api_key"] = api_key
    return jsonify({
        "connected": True,
        "masked_key": info["masked_key"],
        "models": info["models"],
    })


@app.route("/api/account/gemini-key", methods=["DELETE"])
def api_account_delete_gemini_key():
    user = _get_current_user()
    if not user:
        return jsonify({"error": "Please sign in first."}), 401
    auth_store.save_user_gemini_key(user["id"], "")
    session.pop("gemini_api_key", None)
    return jsonify({"connected": False})


@app.route("/api/account/me", methods=["DELETE"])
def api_account_delete_me():
    user = _get_current_user()
    if not user:
        return jsonify({"error": "Please sign in first."}), 401
    auth_store.delete_user_account(user["id"])
    session.clear()
    return jsonify({"deleted": True})


if __name__ == "__main__":
    app.run(debug=True)
