import base64
import json
import mimetypes
import os
import threading
import time
import uuid

from . import audio_ops, image_ops, skills_hub, video_ops
from .storage import (
    ALLOWED_AUDIO_EXTS,
    ALLOWED_IMAGE_EXTS,
    ALLOWED_VIDEO_EXTS,
    OUTPUTS_FOLDER,
    SHORTS_FOLDER,
    UPLOADS_FOLDER,
    format_filesize,
    list_recent_outputs,
    new_job_id,
    parse_timestamp,
    run_background_job,
    sanitize_filename,
    save_output_manifest,
)

# Current recommended Gemini models (per gemini-api-dev skill)
DEFAULT_CHAT_MODEL = "gemini-3.8-flash"
RECOMMENDED_CHAT_MODELS = [
    {"id": "gemini-3.8-flash", "label": "Gemini 3.8 Flash (Balanced Agent · Default)"},
    {"id": "gemini-4-argon", "label": "Gemini 4 Argon (Fast Frontier Reasoning)"},
    {"id": "gemini-4-carbon", "label": "Gemini 4 Carbon (Strongest Reasoning)"},
    {"id": "gemini-3.5-flash-lite", "label": "Gemini 3.5 Flash-Lite (Fastest · Lowest Cost)"},
    {"id": "gemini-3.1-flash-lite", "label": "Gemini 3.1 Flash-Lite (Lightweight)"},
]

DEFAULT_IMAGE_MODEL = "gemini-nano-banana-2.1"
IMAGE_MODELS = [
    {"id": "gemini-nano-banana-2.1", "label": "Nano Banana 2.1 (Default)"},
    {"id": "gemini-3-pro-image", "label": "Nano Banana Pro (High Quality)"},
    {"id": "gemini-3.1-flash-lite-image", "label": "Nano Banana 2 Lite (Ultra-Fast)"},
]

DEFAULT_VIDEO_MODEL = "gemini-omni-1.2-flash"
DEFAULT_TTS_MODEL = "gemini-3.8-flash-tts"

# Registry mapping opaque file IDs (att_xxxxxxxx) -> uploaded file metadata
_AGENT_FILES = {}
_AGENT_FILES_LOCK = threading.Lock()

SYSTEM_INSTRUCTION = (
    "You are the AI Creative Director & Studio Agent inside 'My Media Studio' — a Higgsfield-style "
    "local video, audio, and image production studio. You run through the user's own Google Gemini account.\n"
    "You can both plan creative work AND execute real tools immediately:\n"
    "- Generate AI images (Nano Banana 2.1 / Pro / Lite) and edit attached images conversationally.\n"
    "- Generate AI videos with synchronized native audio (Gemini Omni 1.2 Flash, 3s–15s, 16:9 or 9:16).\n"
    "- Generate expressive voiceovers with Gemini 3.8 TTS or free Edge-TTS (English/Hindi/Spanish/French).\n"
    "- Download/inspect public video URLs, slice 9:16 blur-background Shorts, create GIFs with hook banners & captions.\n"
    "- Auto-cut silences from talking-head videos, normalize loudness to -14 LUFS, convert/speed/trim videos, extract frame sheets.\n"
    "- Transcribe audio/video locally with Whisper (.txt & .srt), apply audio EQ presets, create MP4 waveform visualizers.\n"
    "- Resize/color-grade images, design thumbnails with headline/subtitle/badge, create seamless textures, collages, and Ken Burns slideshows.\n"
    "- Build briefs/commands for the user's installed skills (ai-video-editor, faceless-shorts, cinematic-film, Scenario MCP) and launch SAM Stickman desktop app.\n\n"
    "Rules:\n"
    "1. When the user asks to create, edit, cut, transcribe, convert, or generate something and you have the needed inputs "
    "(prompt, URL, or attached file_id), CALL the appropriate tool right away — don't just give instructions.\n"
    "2. Never invent file_ids or URLs. If a required attachment or URL is missing, ask the user briefly to attach it or paste the link.\n"
    "3. When a tool returns a job_id, briefly tell the user what you started — the studio UI automatically shows the live progress bar and playable preview right in chat.\n"
    "4. Keep replies concise, energetic, creative, and helpful. When generating images/videos, craft vivid, specific shot-directed prompts (framing, lighting, camera move, action, style)."
)


def register_agent_file(path, orig_name, ext):
    """Register an uploaded chat attachment and return its public metadata dict."""
    if ext in ALLOWED_VIDEO_EXTS:
        kind = "video"
    elif ext in ALLOWED_AUDIO_EXTS:
        kind = "audio"
    elif ext in ALLOWED_IMAGE_EXTS:
        kind = "image"
    else:
        kind = "file"
    fid = f"att_{uuid.uuid4().hex[:8]}"
    info = {
        "file_id": fid,
        "name": orig_name,
        "kind": kind,
        "ext": ext,
        "size": format_filesize(os.path.getsize(path)) if os.path.isfile(path) else "0 B",
        "path": os.path.abspath(path),
        "created_at": time.time(),
    }
    with _AGENT_FILES_LOCK:
        _AGENT_FILES[fid] = info
    return {k: v for k, v in info.items() if k != "path"}


def resolve_agent_file(file_id):
    """Look up an attached file path by opaque file_id (returns info dict or raises ValueError)."""
    if not file_id:
        raise ValueError("Missing file_id.")
    with _AGENT_FILES_LOCK:
        info = _AGENT_FILES.get(file_id)
    if not info or not os.path.isfile(info["path"]):
        raise ValueError(f"Attachment '{file_id}' was not found or has expired. Please attach the file again.")
    os.utime(info["path"], None)
    return info


def mask_api_key(key):
    key = (key or "").strip()
    if len(key) <= 8:
        return "••••" if key else ""
    return f"{key[:4]}••••{key[-4:]}"


def make_client(api_key):
    """Create a google-genai client strictly bound to the user's own API key."""
    key = (api_key or "").strip()
    if not key:
        raise ValueError("Please connect your Google Gemini API key first.")
    from google import genai
    return genai.Client(api_key=key)


def validate_and_list_models(api_key):
    """Validate the user's Gemini API key and return available models merged with curated picks."""
    client = make_client(api_key)
    account_models = []
    try:
        for m in client.models.list():
            name = getattr(m, "name", "") or ""
            short = name.replace("models/", "")
            if "gemini" in short.lower() and not any(x in short.lower() for x in ("embedding", "aqa", "bisect")):
                account_models.append(short)
    except Exception as e:
        raise ValueError(f"Could not verify Gemini API key: {e}")

    # Curated recommended list first, followed by extra models visible to the user's account
    seen = {m["id"] for m in RECOMMENDED_CHAT_MODELS}
    merged = list(RECOMMENDED_CHAT_MODELS)
    for mid in sorted(set(account_models)):
        if mid not in seen and "image" not in mid and "tts" not in mid and "omni" not in mid and "transcribe" not in mid:
            merged.append({"id": mid, "label": mid})
            seen.add(mid)
    return {
        "valid": True,
        "masked_key": mask_api_key(api_key),
        "models": merged,
        "account_model_count": len(account_models),
    }


# ---- Gemini Native Generative Jobs (Higgsfield-style!) ----

def _gemini_generate_image_job(job_id, api_key, prompt, model=DEFAULT_IMAGE_MODEL, source_path=None, aspect_ratio="1:1", progress_cb=None):
    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    if model not in {m["id"] for m in IMAGE_MODELS}:
        model = DEFAULT_IMAGE_MODEL

    if progress_cb:
        progress_cb(20, f"Generating image with {model}...")
    client = make_client(api_key)

    if source_path and os.path.isfile(source_path):
        mime = mimetypes.guess_type(source_path)[0] or "image/png"
        with open(source_path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("utf-8")
        interaction_input = [
            {"type": "image", "data": b64, "mime_type": mime},
            {"type": "text", "text": prompt},
        ]
    else:
        ratio_hint = f" Aspect ratio: {aspect_ratio}." if aspect_ratio and aspect_ratio != "1:1" else ""
        interaction_input = f"{prompt}{ratio_hint}"

    interaction = client.interactions.create(model=model, input=interaction_input, store=False)
    out_img = getattr(interaction, "output_image", None)
    if not out_img or not getattr(out_img, "data", None):
        raise RuntimeError(getattr(interaction, "output_text", None) or "Gemini did not return an image.")

    img_bytes = base64.b64decode(out_img.data) if isinstance(out_img.data, str) else bytes(out_img.data)
    mime = getattr(out_img, "mime_type", None) or "image/png"
    ext = {"image/jpeg": ".jpg", "image/webp": ".webp", "image/png": ".png"}.get(mime, ".png")
    fname = f"ai_image_{sanitize_filename(prompt[:28], 'art')}{ext}"
    fpath = os.path.join(out_dir, fname)
    with open(fpath, "wb") as f:
        f.write(img_bytes)

    files = [{
        "job_id": job_id,
        "filename": fname,
        "kind": "image",
        "mime": mime,
        "size": format_filesize(len(img_bytes)),
        "label": f"Download AI Image ({ext.lstrip('.').upper()} · {format_filesize(len(img_bytes))})",
    }]
    title = prompt[:48] + ("…" if len(prompt) > 48 else "")
    save_output_manifest(job_id, "AI Image (Gemini)", title, files)
    return {"files": files, "summary": f"Generated with {model}."}


def _gemini_generate_video_job(job_id, api_key, prompt, duration="10s", aspect_ratio="16:9", resolution="720p", progress_cb=None):
    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    if aspect_ratio not in ("16:9", "9:16"):
        aspect_ratio = "16:9"
    if resolution not in ("360p", "720p", "1080p", "4k"):
        resolution = "720p"
    dur_str = str(duration).strip().lower()
    if not dur_str.endswith("s"):
        dur_str = f"{dur_str}s"
    try:
        dur_num = max(3, min(15, int(dur_str[:-1])))
    except ValueError:
        dur_num = 10
    dur_str = f"{dur_num}s"

    if progress_cb:
        progress_cb(20, f"Generating {dur_str} {aspect_ratio} AI video with {DEFAULT_VIDEO_MODEL}...")
    client = make_client(api_key)
    interaction = client.interactions.create(
        model=DEFAULT_VIDEO_MODEL,
        input=prompt,
        response_format={
            "type": "video",
            "duration": dur_str,
            "aspect_ratio": aspect_ratio,
            "resolution": resolution,
        },
        store=False,
    )
    out_vid = getattr(interaction, "output_video", None)
    if not out_vid or not getattr(out_vid, "data", None):
        raise RuntimeError(getattr(interaction, "output_text", None) or "Gemini did not return video data.")

    vid_bytes = base64.b64decode(out_vid.data) if isinstance(out_vid.data, str) else bytes(out_vid.data)
    fname = f"ai_video_{sanitize_filename(prompt[:24], 'clip')}.mp4"
    fpath = os.path.join(out_dir, fname)
    with open(fpath, "wb") as f:
        f.write(vid_bytes)

    files = [{
        "job_id": job_id,
        "filename": fname,
        "kind": "video",
        "mime": "video/mp4",
        "size": format_filesize(len(vid_bytes)),
        "label": f"Download AI Video ({dur_str} · {aspect_ratio} · {format_filesize(len(vid_bytes))})",
    }]
    title = prompt[:48] + ("…" if len(prompt) > 48 else "")
    save_output_manifest(job_id, "AI Video (Gemini Omni)", title, files)
    return {"files": files, "summary": f"Generated {dur_str} {resolution} {aspect_ratio} video with {DEFAULT_VIDEO_MODEL}."}


def _gemini_generate_tts_job(job_id, api_key, text, model=DEFAULT_TTS_MODEL, progress_cb=None):
    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    if progress_cb:
        progress_cb(25, f"Generating expressive speech with {model}...")
    client = make_client(api_key)
    interaction = client.interactions.create(model=model, input=text, store=False)
    out_aud = getattr(interaction, "output_audio", None)
    if not out_aud or not getattr(out_aud, "data", None):
        raise RuntimeError(getattr(interaction, "output_text", None) or "Gemini TTS did not return audio data.")

    aud_bytes = base64.b64decode(out_aud.data) if isinstance(out_aud.data, str) else bytes(out_aud.data)
    mime = getattr(out_aud, "mime_type", None) or "audio/wav"
    ext = ".mp3" if "mpeg" in mime or "mp3" in mime else ".wav"
    fname = f"gemini_voiceover{ext}"
    fpath = os.path.join(out_dir, fname)
    with open(fpath, "wb") as f:
        f.write(aud_bytes)

    files = [{
        "job_id": job_id,
        "filename": fname,
        "kind": "audio",
        "mime": mime,
        "size": format_filesize(len(aud_bytes)),
        "label": f"Download Gemini TTS ({ext.lstrip('.').upper()} · {format_filesize(len(aud_bytes))})",
    }]
    save_output_manifest(job_id, "AI Voiceover (Gemini)", text[:42], files)
    return {"files": files, "summary": f"Generated expressive voiceover with {model}."}


# ---- Tool Declarations for Gemini Interactions API ----

TOOL_DECLARATIONS = [
    {
        "type": "function",
        "name": "generate_ai_image",
        "description": "Generate a brand new AI image using Gemini Nano Banana through the user's Gemini account.",
        "parameters": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Detailed visual prompt describing subject, composition, lighting, and style."},
                "aspect_ratio": {"type": "string", "description": "Desired ratio: 1:1, 16:9, 9:16, 4:3, or 3:4."},
                "model": {"type": "string", "description": "gemini-nano-banana-2.1 (default), gemini-3-pro-image, or gemini-3.1-flash-lite-image."},
            },
            "required": ["prompt"],
        },
    },
    {
        "type": "function",
        "name": "edit_ai_image",
        "description": "Conversationally edit or restyle an attached image using Gemini Nano Banana.",
        "parameters": {
            "type": "object",
            "properties": {
                "file_id": {"type": "string", "description": "Opaque file_id of the attached image (e.g. att_12345678)."},
                "prompt": {"type": "string", "description": "What to change while keeping the rest consistent."},
                "model": {"type": "string", "description": "Optional image model id."},
            },
            "required": ["file_id", "prompt"],
        },
    },
    {
        "type": "function",
        "name": "generate_ai_video",
        "description": "Generate a cinematic AI video clip (3s–15s) with synchronized native audio using Gemini Omni 1.2 Flash.",
        "parameters": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Shot direction: shot size, setting, subject action, camera move, lighting, and diegetic audio."},
                "duration": {"type": "string", "description": "Duration like '5s', '10s', or '15s' (3s–15s)."},
                "aspect_ratio": {"type": "string", "description": "'16:9' or '9:16'."},
                "resolution": {"type": "string", "description": "'360p', '720p', or '1080p'."},
            },
            "required": ["prompt"],
        },
    },
    {
        "type": "function",
        "name": "generate_voiceover",
        "description": "Generate speech/voiceover audio from text using free Edge-TTS (supports English, Hindi, Spanish, French) or Gemini 3.8 TTS.",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "The script to speak."},
                "engine": {"type": "string", "description": "'edge' (default free neural) or 'gemini' (Gemini 3.8 Flash TTS)."},
                "voice": {"type": "string", "description": "Edge-TTS voice id, e.g. en-US-AndrewNeural, hi-IN-SwaraNeural, hi-IN-MadhurNeural."},
                "out_format": {"type": "string", "description": "'mp3' or 'wav'."},
            },
            "required": ["text"],
        },
    },
    {
        "type": "function",
        "name": "inspect_video_url",
        "description": "Fetch metadata (title, duration, resolutions, chapters, captions) for a public video URL.",
        "parameters": {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
    },
    {
        "type": "function",
        "name": "create_shorts",
        "description": "Slice a video URL or attached video into multiple vertical Shorts/Reels clips.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Public video URL or local:// ref."},
                "file_id": {"type": "string", "description": "Or attached video file_id."},
                "clip_length": {"type": "integer", "description": "Seconds per clip (default 30)."},
                "max_clips": {"type": "integer", "description": "Number of clips (default 3)."},
                "aspect": {"type": "string", "description": "'vertical_blur' (default), 'vertical', or 'original'."},
                "burn_captions": {"type": "boolean", "description": "Burn captions into clips if available."},
                "hook_text": {"type": "string", "description": "Optional top banner text; supports {n} for clip number."},
            },
        },
    },
    {
        "type": "function",
        "name": "create_custom_clip",
        "description": "Create one custom trimmed MP4 clip or animated GIF (max 30s) from a video URL or attached video.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "file_id": {"type": "string"},
                "start_time": {"type": "string", "description": "Start time like '00:15'."},
                "end_time": {"type": "string", "description": "End time like '00:35'."},
                "aspect": {"type": "string", "description": "'vertical_blur', 'vertical', or 'original'."},
                "output_format": {"type": "string", "description": "'mp4' or 'gif'."},
                "burn_captions": {"type": "boolean"},
                "hook_text": {"type": "string"},
            },
            "required": ["start_time", "end_time"],
        },
    },
    {
        "type": "function",
        "name": "auto_cut_silence",
        "description": "Remove silent pauses from a talking-head video and optionally normalize loudness to -14 LUFS.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "file_id": {"type": "string"},
                "pace": {"type": "string", "description": "'natural' (0.3s pad) or 'tight' (0.15s pad)."},
                "noise_db": {"type": "number", "description": "Silence threshold dB, default -32."},
                "min_silence": {"type": "number", "description": "Min silence duration in seconds, default 0.5."},
                "normalize_lufs": {"type": "boolean"},
            },
        },
    },
    {
        "type": "function",
        "name": "transform_video",
        "description": "Convert, compress, resize, speed-change, mute, reverse, or trim an attached video.",
        "parameters": {
            "type": "object",
            "properties": {
                "file_id": {"type": "string"},
                "out_format": {"type": "string", "description": "mp4, webm, mov, mkv, or gif."},
                "resolution": {"type": "string", "description": "keep, 480, 720, or 1080."},
                "speed": {"type": "number"},
                "mute": {"type": "boolean"},
                "reverse": {"type": "boolean"},
                "normalize_lufs": {"type": "boolean"},
                "compress": {"type": "string", "description": "high, balanced, or small."},
                "start_time": {"type": "string"},
                "end_time": {"type": "string"},
            },
            "required": ["file_id"],
        },
    },
    {
        "type": "function",
        "name": "extract_video_frames",
        "description": "Extract evenly spaced PNG frames and a timestamped contact sheet JPG from an attached video.",
        "parameters": {
            "type": "object",
            "properties": {
                "file_id": {"type": "string"},
                "count": {"type": "integer", "description": "Number of frames (2–12)."},
            },
            "required": ["file_id"],
        },
    },
    {
        "type": "function",
        "name": "transcribe_media",
        "description": "Transcribe an attached audio or video file locally with faster-whisper into .txt and .srt.",
        "parameters": {
            "type": "object",
            "properties": {
                "file_id": {"type": "string"},
                "language": {"type": "string", "description": "'auto', 'en', 'hi', 'es', 'fr'."},
                "model_size": {"type": "string", "description": "'tiny', 'base', or 'small'."},
            },
            "required": ["file_id"],
        },
    },
    {
        "type": "function",
        "name": "process_audio",
        "description": "Convert, trim, normalize (-14 LUFS), apply EQ presets (podcast, bass, warm, telephone, bright), or fade an attached audio/video.",
        "parameters": {
            "type": "object",
            "properties": {
                "file_id": {"type": "string"},
                "out_format": {"type": "string", "description": "mp3, wav, m4a, ogg, or flac."},
                "eq_preset": {"type": "string", "description": "none, podcast, bass, warm, telephone, or bright."},
                "speed": {"type": "number"},
                "volume": {"type": "number"},
                "fade_in": {"type": "number"},
                "fade_out": {"type": "number"},
                "normalize_lufs": {"type": "boolean"},
            },
            "required": ["file_id"],
        },
    },
    {
        "type": "function",
        "name": "create_waveform_video",
        "description": "Convert an attached audio file into an MP4 waveform visualizer video.",
        "parameters": {
            "type": "object",
            "properties": {
                "file_id": {"type": "string"},
                "title": {"type": "string"},
                "style": {"type": "string", "description": "'bars' or 'line'."},
                "color": {"type": "string", "description": "Hex color like '#38bdf8'."},
                "aspect": {"type": "string", "description": "'16:9', '9:16', or '1:1'."},
            },
            "required": ["file_id"],
        },
    },
    {
        "type": "function",
        "name": "process_image",
        "description": "Resize, crop, convert, color-grade, or design a thumbnail/banner overlay on an attached image.",
        "parameters": {
            "type": "object",
            "properties": {
                "file_id": {"type": "string"},
                "preset": {"type": "string", "description": "custom, yt_thumb, shorts_cover, ig_square, x_banner, avatar."},
                "fit_mode": {"type": "string", "description": "cover, contain, or stretch."},
                "out_format": {"type": "string", "description": "png, jpg, webp, bmp, ico, pdf."},
                "filter_name": {"type": "string", "description": "none, bw, sepia, cinematic, warm, cool, vibrant, blur, sharpen, sketch."},
                "headline": {"type": "string"},
                "subtitle": {"type": "string"},
                "badge_text": {"type": "string"},
                "brightness": {"type": "number"},
                "contrast": {"type": "number"},
                "saturation": {"type": "number"},
            },
            "required": ["file_id"],
        },
    },
    {
        "type": "function",
        "name": "make_seamless_texture",
        "description": "Generate a mirror-seamless tileable texture PNG and 2x2 preview from an attached image.",
        "parameters": {
            "type": "object",
            "properties": {
                "file_id": {"type": "string"},
                "size": {"type": "integer", "description": "256, 512, or 1024."},
            },
            "required": ["file_id"],
        },
    },
    {
        "type": "function",
        "name": "create_collage",
        "description": "Combine 2–9 attached images into a clean grid collage PNG.",
        "parameters": {
            "type": "object",
            "properties": {
                "file_ids": {"type": "array", "items": {"type": "string"}},
                "cols": {"type": "integer"},
                "cell_size": {"type": "integer"},
                "gap": {"type": "integer"},
            },
            "required": ["file_ids"],
        },
    },
    {
        "type": "function",
        "name": "create_slideshow",
        "description": "Turn 1+ attached images (with optional audio file_id) into a Ken Burns MP4 slideshow.",
        "parameters": {
            "type": "object",
            "properties": {
                "file_ids": {"type": "array", "items": {"type": "string"}},
                "audio_file_id": {"type": "string"},
                "seconds_per_slide": {"type": "number"},
                "aspect": {"type": "string", "description": "'16:9', '9:16', or '1:1'."},
                "ken_burns": {"type": "boolean"},
            },
            "required": ["file_ids"],
        },
    },
    {
        "type": "function",
        "name": "build_skill_brief",
        "description": "Generate a structured brief and command for ai-video-editor, faceless-shorts, cinematic-film, or Scenario MCP.",
        "parameters": {
            "type": "object",
            "properties": {
                "skill_type": {"type": "string", "description": "ai-video-editor, faceless-shorts, cinematic-film, or scenario."},
                "style": {"type": "string"},
                "topic": {"type": "string"},
                "language": {"type": "string"},
                "extra": {"type": "string"},
            },
            "required": ["skill_type", "topic"],
        },
    },
    {
        "type": "function",
        "name": "list_recent_outputs",
        "description": "List recent generated outputs in the studio Outputs Library.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "type": "function",
        "name": "launch_sam_app",
        "description": "Launch the local SAM (Stickman Animation Maker) desktop app on Windows.",
        "parameters": {"type": "object", "properties": {}},
    },
]


def _execute_tool(name, args, api_key):
    """Execute one studio tool requested by Gemini. Returns (model_result_dict, ui_event_dict)."""
    args = args or {}

    if name == "generate_ai_image":
        jid = new_job_id()
        prompt = (args.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("Image prompt is required.")
        run_background_job(
            jid,
            lambda cb: _gemini_generate_image_job(
                jid, api_key, prompt,
                model=args.get("model") or DEFAULT_IMAGE_MODEL,
                aspect_ratio=args.get("aspect_ratio") or "1:1",
                progress_cb=cb,
            ),
            output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, jid),
        )
        return {"status": "started", "job_id": jid, "type": "ai_image"}, {
            "tool": name, "status": "started", "mode": "studio", "job_id": jid, "label": "Generating AI Image (Nano Banana)",
        }

    if name == "edit_ai_image":
        info = resolve_agent_file(args.get("file_id"))
        jid = new_job_id()
        prompt = (args.get("prompt") or "").strip()
        run_background_job(
            jid,
            lambda cb: _gemini_generate_image_job(
                jid, api_key, prompt,
                model=args.get("model") or DEFAULT_IMAGE_MODEL,
                source_path=info["path"],
                progress_cb=cb,
            ),
            output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, jid),
        )
        return {"status": "started", "job_id": jid, "type": "ai_image_edit"}, {
            "tool": name, "status": "started", "mode": "studio", "job_id": jid, "label": f"Editing {info['name']} with Gemini",
        }

    if name == "generate_ai_video":
        jid = new_job_id()
        prompt = (args.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("Video prompt is required.")
        run_background_job(
            jid,
            lambda cb: _gemini_generate_video_job(
                jid, api_key, prompt,
                duration=args.get("duration") or "10s",
                aspect_ratio=args.get("aspect_ratio") or "16:9",
                resolution=args.get("resolution") or "720p",
                progress_cb=cb,
            ),
            output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, jid),
        )
        return {"status": "started", "job_id": jid, "type": "ai_video"}, {
            "tool": name, "status": "started", "mode": "studio", "job_id": jid, "label": "Generating AI Video (Gemini Omni 1.2)",
        }

    if name == "generate_voiceover":
        jid = new_job_id()
        text = (args.get("text") or "").strip()
        engine = (args.get("engine") or "edge").lower()
        if engine == "gemini":
            run_background_job(
                jid,
                lambda cb: _gemini_generate_tts_job(jid, api_key, text, progress_cb=cb),
                output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, jid),
            )
            label = "Generating Voiceover (Gemini 3.8 TTS)"
        else:
            run_background_job(
                jid,
                lambda cb: audio_ops.generate_tts(
                    jid, text,
                    voice=args.get("voice") or "en-US-AndrewNeural",
                    out_format=args.get("out_format") or "mp3",
                    progress_cb=cb,
                ),
                output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, jid),
            )
            label = "Generating Voiceover (Edge-TTS)"
        return {"status": "started", "job_id": jid}, {
            "tool": name, "status": "started", "mode": "studio", "job_id": jid, "label": label,
        }

    if name == "inspect_video_url":
        info = video_ops.fetch_video_info(args.get("url", ""))
        return info, {"tool": name, "status": "done", "label": f"Inspected: {info.get('title', 'Video')}"}

    if name == "create_shorts":
        jid = new_job_id()
        url = (args.get("url") or "").strip()
        fid = args.get("file_id")
        if fid and not url:
            src_info = resolve_agent_file(fid)
            run_background_job(
                jid,
                lambda cb: _shorts_from_path(
                    jid, src_info["path"], src_info["name"],
                    int(args.get("clip_length") or 30),
                    int(args.get("max_clips") or 3),
                    args.get("aspect") or "vertical_blur",
                    args.get("hook_text") or "",
                    cb,
                ),
                output_cleanup_dir=os.path.join(SHORTS_FOLDER, jid),
            )
        else:
            if not url:
                raise ValueError("Provide a video url or file_id.")
            run_background_job(
                jid,
                lambda cb: _shorts_from_url_result(
                    jid, url,
                    int(args.get("clip_length") or 30),
                    int(args.get("max_clips") or 3),
                    args.get("aspect") or "vertical_blur",
                    bool(args.get("burn_captions", False)),
                    args.get("hook_text") or "",
                    cb,
                ),
                output_cleanup_dir=os.path.join(SHORTS_FOLDER, jid),
            )
        return {"status": "started", "job_id": jid}, {
            "tool": name, "status": "started", "mode": "shorts", "job_id": jid, "label": "Creating Vertical Shorts",
        }

    if name == "create_custom_clip":
        jid = new_job_id()
        s_sec = parse_timestamp(args.get("start_time"))
        e_sec = parse_timestamp(args.get("end_time"))
        if s_sec is None or e_sec is None or e_sec <= s_sec:
            raise ValueError("Valid start_time and end_time are required.")
        url = (args.get("url") or "").strip()
        fid = args.get("file_id")
        out_fmt = (args.get("output_format") or "mp4").lower()
        aspect = args.get("aspect") or "vertical_blur"
        hook = args.get("hook_text") or ""
        if fid and not url:
            src_info = resolve_agent_file(fid)
            run_background_job(
                jid,
                lambda cb: _custom_clip_from_path(jid, src_info["path"], src_info["name"], s_sec, e_sec, aspect, out_fmt, hook, cb),
                output_cleanup_dir=os.path.join(SHORTS_FOLDER, jid),
            )
        else:
            run_background_job(
                jid,
                lambda cb: _custom_clip_from_url_result(jid, url, s_sec, e_sec, aspect, out_fmt, bool(args.get("burn_captions")), hook, cb),
                output_cleanup_dir=os.path.join(SHORTS_FOLDER, jid),
            )
        return {"status": "started", "job_id": jid}, {
            "tool": name, "status": "started", "mode": "shorts", "job_id": jid, "label": f"Creating Custom {out_fmt.upper()} Clip",
        }

    if name == "auto_cut_silence":
        jid = new_job_id()
        url = (args.get("url") or "").strip()
        fid = args.get("file_id")
        pace = args.get("pace") or "natural"
        noise_db = float(args.get("noise_db", -32))
        min_sil = float(args.get("min_silence", 0.5))
        lufs = bool(args.get("normalize_lufs", True))
        if fid:
            info = resolve_agent_file(fid)
            run_background_job(
                jid,
                lambda cb: video_ops.auto_cut_silence(jid, info["path"], info["name"], noise_db, min_sil, pace, lufs, cb),
                output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, jid),
            )
        else:
            def _work(cb):
                sp, vctx = video_ops.get_source_video(url, progress_cb=cb)
                return video_ops.auto_cut_silence(jid, sp, vctx["title"], noise_db, min_sil, pace, lufs, cb)
            run_background_job(jid, _work, output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, jid))
        return {"status": "started", "job_id": jid}, {
            "tool": name, "status": "started", "mode": "studio", "job_id": jid, "label": "Auto-Cutting Silences",
        }

    if name == "transform_video":
        info = resolve_agent_file(args.get("file_id"))
        jid = new_job_id()
        run_background_job(
            jid,
            lambda cb: video_ops.transform_video(
                jid, info["path"], info["name"],
                out_format=args.get("out_format") or "mp4",
                resolution=args.get("resolution") or "keep",
                speed=float(args.get("speed") or 1.0),
                mute=bool(args.get("mute", False)),
                reverse=bool(args.get("reverse", False)),
                normalize_lufs=bool(args.get("normalize_lufs", False)),
                compress=args.get("compress") or "balanced",
                start_sec=parse_timestamp(args.get("start_time", "")),
                end_sec=parse_timestamp(args.get("end_time", "")),
                progress_cb=cb,
            ),
            output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, jid),
        )
        return {"status": "started", "job_id": jid}, {
            "tool": name, "status": "started", "mode": "studio", "job_id": jid, "label": f"Processing {info['name']}",
        }

    if name == "extract_video_frames":
        info = resolve_agent_file(args.get("file_id"))
        jid = new_job_id()
        run_background_job(
            jid,
            lambda cb: video_ops.extract_video_frames(jid, info["path"], info["name"], int(args.get("count") or 6), cb),
            output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, jid),
        )
        return {"status": "started", "job_id": jid}, {
            "tool": name, "status": "started", "mode": "studio", "job_id": jid, "label": "Extracting Video Frames",
        }

    if name == "transcribe_media":
        info = resolve_agent_file(args.get("file_id"))
        jid = new_job_id()
        run_background_job(
            jid,
            lambda cb: audio_ops.transcribe_media(
                jid, info["path"], info["name"],
                language=args.get("language") or "auto",
                model_size=args.get("model_size") or "tiny",
                progress_cb=cb,
            ),
            output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, jid),
        )
        return {"status": "started", "job_id": jid}, {
            "tool": name, "status": "started", "mode": "studio", "job_id": jid, "label": "Transcribing with Whisper",
        }

    if name == "process_audio":
        info = resolve_agent_file(args.get("file_id"))
        jid = new_job_id()
        run_background_job(
            jid,
            lambda cb: audio_ops.process_audio(
                jid, info["path"], info["name"],
                out_format=args.get("out_format") or "mp3",
                eq_preset=args.get("eq_preset") or "none",
                speed=float(args.get("speed") or 1.0),
                volume=float(args.get("volume") or 1.0),
                fade_in=float(args.get("fade_in") or 0.0),
                fade_out=float(args.get("fade_out") or 0.0),
                normalize_lufs=bool(args.get("normalize_lufs", False)),
                progress_cb=cb,
            ),
            output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, jid),
        )
        return {"status": "started", "job_id": jid}, {
            "tool": name, "status": "started", "mode": "studio", "job_id": jid, "label": f"Processing Audio ({info['name']})",
        }

    if name == "create_waveform_video":
        info = resolve_agent_file(args.get("file_id"))
        jid = new_job_id()
        run_background_job(
            jid,
            lambda cb: audio_ops.create_waveform_video(
                jid, info["path"], args.get("title") or info["name"],
                style=args.get("style") or "bars",
                color=args.get("color") or "#38bdf8",
                aspect=args.get("aspect") or "16:9",
                progress_cb=cb,
            ),
            output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, jid),
        )
        return {"status": "started", "job_id": jid}, {
            "tool": name, "status": "started", "mode": "studio", "job_id": jid, "label": "Rendering Waveform Visualizer",
        }

    if name == "process_image":
        info = resolve_agent_file(args.get("file_id"))
        jid = new_job_id()
        run_background_job(
            jid,
            lambda cb: image_ops.process_image(
                jid, info["path"], info["name"],
                preset=args.get("preset") or "custom",
                fit_mode=args.get("fit_mode") or "cover",
                out_format=args.get("out_format") or "png",
                filter_name=args.get("filter_name") or "none",
                brightness=float(args.get("brightness") or 1.0),
                contrast=float(args.get("contrast") or 1.0),
                saturation=float(args.get("saturation") or 1.0),
                headline=args.get("headline") or "",
                subtitle=args.get("subtitle") or "",
                badge_text=args.get("badge_text") or "",
                progress_cb=cb,
            ),
            output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, jid),
        )
        return {"status": "started", "job_id": jid}, {
            "tool": name, "status": "started", "mode": "studio", "job_id": jid, "label": f"Editing Image ({info['name']})",
        }

    if name == "make_seamless_texture":
        info = resolve_agent_file(args.get("file_id"))
        jid = new_job_id()
        run_background_job(
            jid,
            lambda cb: image_ops.make_seamless_tile(jid, info["path"], info["name"], int(args.get("size") or 512), cb),
            output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, jid),
        )
        return {"status": "started", "job_id": jid}, {
            "tool": name, "status": "started", "mode": "studio", "job_id": jid, "label": "Generating Seamless Texture",
        }

    if name == "create_collage":
        fids = args.get("file_ids") or []
        paths = [resolve_agent_file(f)["path"] for f in fids]
        jid = new_job_id()
        run_background_job(
            jid,
            lambda cb: image_ops.create_collage(
                jid, paths, int(args.get("cols") or 2), int(args.get("cell_size") or 480), int(args.get("gap") or 12), progress_cb=cb
            ),
            output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, jid),
        )
        return {"status": "started", "job_id": jid}, {
            "tool": name, "status": "started", "mode": "studio", "job_id": jid, "label": f"Building Collage ({len(paths)} images)",
        }

    if name == "create_slideshow":
        fids = args.get("file_ids") or []
        img_paths = [resolve_agent_file(f)["path"] for f in fids]
        aud_path = resolve_agent_file(args["audio_file_id"])["path"] if args.get("audio_file_id") else None
        jid = new_job_id()
        run_background_job(
            jid,
            lambda cb: video_ops.create_image_slideshow(
                jid, img_paths, audio_path=aud_path,
                seconds_per_slide=float(args.get("seconds_per_slide") or 3.0),
                aspect=args.get("aspect") or "16:9",
                ken_burns=bool(args.get("ken_burns", True)),
                progress_cb=cb,
            ),
            output_cleanup_dir=os.path.join(OUTPUTS_FOLDER, jid),
        )
        return {"status": "started", "job_id": jid}, {
            "tool": name, "status": "started", "mode": "studio", "job_id": jid, "label": "Creating Ken Burns Slideshow",
        }

    if name == "build_skill_brief":
        brief = skills_hub.build_skill_prompt(
            skill_type=args.get("skill_type") or "scenario",
            topic=args.get("topic") or "",
            style=args.get("style") or "",
            language=args.get("language") or "en",
            extra=args.get("extra") or "",
        )
        return brief, {"tool": name, "status": "done", "label": brief.get("title", "Skill Brief")}

    if name == "list_recent_outputs":
        items = list_recent_outputs(limit=12)
        summary = [{"job_id": it["job_id"], "category": it.get("category"), "title": it.get("title")} for it in items]
        return {"outputs": summary}, {"tool": name, "status": "done", "label": f"Listed {len(summary)} recent outputs"}

    if name == "launch_sam_app":
        res = skills_hub.launch_sam()
        return res, {"tool": name, "status": "done", "label": "Launched SAM Stickman Animation"}

    raise ValueError(f"Unknown tool '{name}'.")


# Helpers to reuse existing Shorts rendering for agent tool calls
def _shorts_from_url_result(job_id, url, clip_length, max_clips, aspect, burn_captions, hook_text, cb):
    clips, vctx = video_ops.execute_batch_shorts(job_id, url, clip_length, max_clips, aspect, burn_captions, hook_text, cb)
    return {"shorts": clips, "source_title": vctx["title"]}


def _custom_clip_from_url_result(job_id, url, start_sec, end_sec, aspect, output_format, burn_captions, hook_text, cb):
    clips, vctx = video_ops.execute_custom_short(job_id, url, start_sec, end_sec, aspect, output_format, burn_captions, hook_text, cb)
    return {"shorts": clips, "source_title": vctx["title"]}


def _shorts_from_path(job_id, path, title, clip_length, max_clips, aspect, hook_text, cb):
    job_dir = os.path.join(SHORTS_FOLDER, job_id)
    os.makedirs(job_dir, exist_ok=True)
    meta = video_ops.probe_media(path)
    duration = int(meta["duration"]) if meta["duration"] else 0
    shape = video_ops.VALID_ASPECTS.get(aspect, "9:16 Blur")
    clips = []
    planned = [(i, i * clip_length) for i in range(max_clips) if not duration or i * clip_length < duration]
    for idx, (i, start) in enumerate(planned):
        if cb:
            cb(20 + int((idx / max(1, len(planned))) * 75), f"Encoding clip {idx + 1} of {len(planned)}...")
        fname = f"short_{i + 1}.mp4"
        video_ops.render_short_clip(
            path, os.path.join(job_dir, fname), start, clip_length, aspect,
            output_format="mp4", hook_text=hook_text.replace("{n}", str(i + 1)) if hook_text else "",
        )
        end = min(start + clip_length, duration) if duration else start + clip_length
        clips.append({"job_id": job_id, "filename": fname, "format": "mp4", "label": f"Short {i + 1} · {start}s–{end}s · {shape}"})
    return {"shorts": clips, "source_title": title}


def _custom_clip_from_path(job_id, path, title, start_sec, end_sec, aspect, output_format, hook_text, cb):
    job_dir = os.path.join(SHORTS_FOLDER, job_id)
    os.makedirs(job_dir, exist_ok=True)
    if cb:
        cb(40, f"Encoding custom {output_format.upper()} clip...")
    ext = "gif" if output_format == "gif" else "mp4"
    fname = f"custom_short.{ext}"
    video_ops.render_short_clip(
        path, os.path.join(job_dir, fname), start_sec, end_sec - start_sec, aspect,
        output_format=output_format, hook_text=hook_text,
    )
    shape = video_ops.VALID_ASPECTS.get(aspect, "9:16 Blur")
    return {"shorts": [{"job_id": job_id, "filename": fname, "format": output_format, "label": f"{output_format.upper()} · {shape}"}], "source_title": title}


def run_agent_turn(api_key, message, model=DEFAULT_CHAT_MODEL, previous_interaction_id=None, attachments=None):
    """Run one multi-step Gemini Interactions agent turn with full studio function calling."""
    message = (message or "").strip()
    if not message:
        raise ValueError("Please enter a message for the agent.")
    model = (model or DEFAULT_CHAT_MODEL).strip()

    # Compose user prompt with explicit attachment metadata (opaque IDs only)
    att_list = attachments or []
    user_text = message
    if att_list:
        att_lines = [f"- file_id: {a['file_id']} | name: {a['name']} | kind: {a['kind']} | size: {a.get('size', '')}" for a in att_list]
        user_text = f"{message}\n\n[Attached Studio Files]\n" + "\n".join(att_lines)

    client = make_client(api_key)
    kwargs = {
        "model": model,
        "system_instruction": SYSTEM_INSTRUCTION,
        "tools": TOOL_DECLARATIONS,
        "input": user_text,
    }
    if previous_interaction_id:
        kwargs["previous_interaction_id"] = previous_interaction_id

    interaction = client.interactions.create(**kwargs)
    tool_events = []

    # Execute up to 4 rounds of tool calls per turn
    for _ in range(4):
        calls = [step for step in (getattr(interaction, "steps", None) or []) if getattr(step, "type", None) == "function_call"]
        if not calls:
            break
        results = []
        for call in calls:
            cname = getattr(call, "name", "")
            cargs = getattr(call, "arguments", None) or {}
            if isinstance(cargs, str):
                try:
                    cargs = json.loads(cargs)
                except json.JSONDecodeError:
                    cargs = {}
            try:
                res_obj, event = _execute_tool(cname, cargs, api_key)
                tool_events.append(event)
            except Exception as exc:
                res_obj = {"error": str(exc)}
                tool_events.append({"tool": cname, "status": "error", "label": f"{cname}: {exc}"})

            results.append({
                "type": "function_result",
                "name": cname,
                "call_id": call.id,
                "result": [{"type": "text", "text": json.dumps(res_obj)}],
            })

        interaction = client.interactions.create(
            model=model,
            system_instruction=SYSTEM_INSTRUCTION,
            tools=TOOL_DECLARATIONS,
            previous_interaction_id=interaction.id,
            input=results,
        )

    reply_text = (getattr(interaction, "output_text", None) or "").strip()
    if not reply_text and tool_events:
        reply_text = "I've kicked off your studio request — watch the live progress card below!"
    return {
        "reply": reply_text,
        "interaction_id": getattr(interaction, "id", None),
        "model": model,
        "tool_events": tool_events,
    }
