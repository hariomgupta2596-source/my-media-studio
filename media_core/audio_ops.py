import asyncio
import os
import subprocess
import threading

from .storage import (
    OUTPUTS_FOLDER,
    format_filesize,
    format_timestamp,
    sanitize_filename,
    save_output_manifest,
)
from .video_ops import _run_ffmpeg, escape_ffmpeg_filter_path, find_banner_font, probe_media

TTS_VOICES = [
    {"id": "en-US-AndrewNeural", "label": "English (US) · Andrew (Warm Male)"},
    {"id": "en-US-AvaNeural", "label": "English (US) · Ava (Clear Female)"},
    {"id": "en-US-GuyNeural", "label": "English (US) · Guy (Narrator Male)"},
    {"id": "en-US-JennyNeural", "label": "English (US) · Jenny (Friendly Female)"},
    {"id": "en-GB-RyanNeural", "label": "English (UK) · Ryan (British Male)"},
    {"id": "en-GB-SoniaNeural", "label": "English (UK) · Sonia (British Female)"},
    {"id": "en-IN-PrabhatNeural", "label": "English (IN) · Prabhat (Indian Male)"},
    {"id": "en-IN-NeerjaNeural", "label": "English (IN) · Neerja (Indian Female)"},
    {"id": "hi-IN-MadhurNeural", "label": "Hindi · Madhur (Male)"},
    {"id": "hi-IN-SwaraNeural", "label": "Hindi · Swara (Female)"},
    {"id": "es-ES-AlvaroNeural", "label": "Spanish · Alvaro (Male)"},
    {"id": "fr-FR-HenriNeural", "label": "French · Henri (Male)"},
]

EQ_PRESETS = {
    "none": "None",
    "podcast": "Podcast Voice (warm + clear + gate)",
    "bass": "Bass Boost",
    "warm": "Warm Vocal",
    "telephone": "Telephone / Radio",
    "bright": "Bright / Crisp",
}

_WHISPER_CACHE = {}
_WHISPER_LOCK = threading.Lock()


def _format_srt_ts(seconds):
    ms_total = int(round(max(0.0, seconds) * 1000))
    hours, rem = divmod(ms_total, 3600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def generate_tts(job_id, text, voice="en-US-AndrewNeural", rate_pct=0, pitch_hz=0, out_format="mp3", progress_cb=None):
    """Generate voiceover audio using edge-tts (with offline pyttsx3 fallback)."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Please enter text for the voiceover.")
    if len(text) > 5000:
        raise ValueError("Please keep voiceover text under 5,000 characters.")

    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    out_format = out_format.lower() if out_format.lower() in ("mp3", "wav") else "mp3"
    valid_ids = {v["id"] for v in TTS_VOICES}
    if voice not in valid_ids:
        voice = TTS_VOICES[0]["id"]

    rate_pct = max(-50, min(50, int(rate_pct or 0)))
    pitch_hz = max(-25, min(25, int(pitch_hz or 0)))
    rate_str = f"{rate_pct:+d}%"
    pitch_str = f"{pitch_hz:+d}Hz"

    mp3_path = os.path.join(out_dir, "_tts_raw.mp3")
    engine_used = "edge-tts"

    if progress_cb:
        progress_cb(25, f"Generating speech with {voice}...")

    try:
        import edge_tts

        async def _synth():
            comm = edge_tts.Communicate(text=text, voice=voice, rate=rate_str, pitch=pitch_str)
            await comm.save(mp3_path)

        asyncio.run(_synth())
    except Exception:
        # Offline fallback via pyttsx3
        engine_used = "pyttsx3 (offline fallback)"
        import pyttsx3

        wav_tmp = os.path.join(out_dir, "_tts_raw.wav")
        eng = pyttsx3.init()
        eng.setProperty("rate", max(90, min(260, int(170 * (1 + rate_pct / 100.0)))))
        eng.save_to_file(text, wav_tmp)
        eng.runAndWait()
        mp3_path = wav_tmp

    out_name = f"voiceover.{out_format}"
    out_path = os.path.join(out_dir, out_name)
    if progress_cb:
        progress_cb(75, f"Exporting {out_format.upper()}...")

    if out_format == "wav":
        _run_ffmpeg(["ffmpeg", "-y", "-i", mp3_path, out_path], err_prefix="TTS WAV export failed")
    else:
        if mp3_path.endswith(".mp3"):
            os.replace(mp3_path, out_path)
        else:
            _run_ffmpeg(["ffmpeg", "-y", "-i", mp3_path, "-b:a", "192k", out_path], err_prefix="TTS MP3 export failed")

    if os.path.exists(mp3_path) and mp3_path != out_path:
        os.remove(mp3_path)

    meta = probe_media(out_path)
    dur_label = format_timestamp(meta["duration"]) if meta["duration"] else ""
    files = [{
        "job_id": job_id,
        "filename": out_name,
        "kind": "audio",
        "mime": "audio/wav" if out_format == "wav" else "audio/mpeg",
        "size": format_filesize(os.path.getsize(out_path)),
        "label": f"Download Voiceover {out_format.upper()} {f'({dur_label})' if dur_label else ''}",
    }]
    title = text[:42] + ("…" if len(text) > 42 else "")
    save_output_manifest(job_id, "AI Voiceover", title, files)
    return {"files": files, "summary": f"Generated with {engine_used} ({dur_label or 'ready'})."}


def _get_whisper_model(model_size):
    with _WHISPER_LOCK:
        if model_size not in _WHISPER_CACHE:
            from faster_whisper import WhisperModel
            _WHISPER_CACHE[model_size] = WhisperModel(model_size, device="cpu", compute_type="int8")
        return _WHISPER_CACHE[model_size]


def transcribe_media(job_id, src_path, title, language="auto", model_size="tiny", progress_cb=None):
    """Transcribe any audio/video file locally using faster-whisper into .txt and .srt."""
    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    if model_size not in ("tiny", "base", "small"):
        model_size = "tiny"
    lang = None if language in ("", "auto", None) else language

    if progress_cb:
        progress_cb(12, f"Loading Whisper '{model_size}' model (first run downloads once)...")
    model = _get_whisper_model(model_size)

    if progress_cb:
        progress_cb(30, "Transcribing speech locally...")
    segments, info = model.transcribe(src_path, language=lang, vad_filter=True)

    txt_lines = []
    srt_blocks = []
    preview_rows = []
    for idx, seg in enumerate(segments, 1):
        line = seg.text.strip()
        if not line:
            continue
        txt_lines.append(line)
        srt_blocks.append(f"{idx}\n{_format_srt_ts(seg.start)} --> {_format_srt_ts(seg.end)}\n{line}")
        if len(preview_rows) < 60:
            preview_rows.append(f"[{format_timestamp(seg.start)}–{format_timestamp(seg.end)}] {line}")

    base = sanitize_filename(title, "transcript")
    txt_name = f"{base}.txt"
    srt_name = f"{base}.srt"
    txt_path = os.path.join(out_dir, txt_name)
    srt_path = os.path.join(out_dir, srt_name)
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(txt_lines) + "\n")
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n\n".join(srt_blocks) + "\n")

    detected_lang = getattr(info, "language", language)
    files = [
        {
            "job_id": job_id,
            "filename": txt_name,
            "kind": "text",
            "mime": "text/plain; charset=utf-8",
            "size": format_filesize(os.path.getsize(txt_path)),
            "label": f"Download Transcript (.txt · {len(txt_lines)} lines)",
        },
        {
            "job_id": job_id,
            "filename": srt_name,
            "kind": "text",
            "mime": "application/x-subrip",
            "size": format_filesize(os.path.getsize(srt_path)),
            "label": "Download Timed Subtitles (.srt)",
        },
    ]
    save_output_manifest(job_id, "Whisper Transcript", title, files)
    return {
        "files": files,
        "summary": f"Transcribed {len(txt_lines)} segments (language: {detected_lang}).",
        "transcript_preview": "\n".join(preview_rows[:40]),
    }


def process_audio(
    job_id, src_path, title, out_format="mp3", bitrate="192k",
    start_sec=None, end_sec=None, speed=1.0, volume=1.0,
    fade_in=0.0, fade_out=0.0, normalize_lufs=False, eq_preset="none",
    progress_cb=None,
):
    """Convert, trim, normalize, speed-change, fade, and EQ any audio/video file."""
    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    out_format = out_format.lower()
    if out_format not in ("mp3", "wav", "m4a", "ogg", "flac"):
        out_format = "mp3"
    if bitrate not in ("128k", "192k", "256k", "320k"):
        bitrate = "192k"

    meta = probe_media(src_path)
    total_dur = meta["duration"] or 0.0
    out_name = f"{sanitize_filename(title, 'audio')}_processed.{out_format}"
    out_path = os.path.join(out_dir, out_name)

    cmd = ["ffmpeg", "-y"]
    if start_sec is not None and start_sec > 0:
        cmd += ["-ss", str(start_sec)]
    cmd += ["-i", src_path]
    seg_dur = total_dur - (start_sec or 0.0)
    if end_sec is not None and (start_sec is None or end_sec > start_sec):
        seg_dur = end_sec - (start_sec or 0.0)
        cmd += ["-t", str(seg_dur)]

    af = []
    vol = max(0.05, min(4.0, float(volume or 1.0)))
    if abs(vol - 1.0) > 0.01:
        af.append(f"volume={vol:.2f}")

    eq_map = {
        "podcast": "highpass=f=80,equalizer=f=220:t=q:w=1.2:g=3,equalizer=f=3200:t=q:w=1.0:g=3,acompressor=threshold=-20dB:ratio=3:attack=5:release=60",
        "bass": "bass=g=8:f=90:w=0.6",
        "warm": "equalizer=f=180:t=q:w=1.0:g=4,equalizer=f=6000:t=q:w=1.0:g=-2",
        "telephone": "highpass=f=350,lowpass=f=3200",
        "bright": "treble=g=6:f=5000",
    }
    if eq_preset in eq_map:
        af.append(eq_map[eq_preset])

    speed = max(0.5, min(2.0, float(speed or 1.0)))
    if abs(speed - 1.0) > 0.01:
        af.append(f"atempo={speed:.3f}")

    fi = max(0.0, float(fade_in or 0.0))
    fo = max(0.0, float(fade_out or 0.0))
    if fi > 0:
        af.append(f"afade=t=in:st=0:d={fi:.2f}")
    if fo > 0 and seg_dur > fo:
        eff_dur = seg_dur / speed
        af.append(f"afade=t=out:st={max(0.0, eff_dur - fo):.2f}:d={fo:.2f}")

    if normalize_lufs:
        af.append("loudnorm=I=-14:TP=-1.5:LRA=11")

    if progress_cb:
        progress_cb(45, f"Processing audio ({out_format.upper()})...")

    cmd += ["-vn"]
    if af:
        cmd += ["-af", ",".join(af)]

    codec_map = {
        "mp3": ["-c:a", "libmp3lame", "-b:a", bitrate],
        "wav": ["-c:a", "pcm_s16le"],
        "m4a": ["-c:a", "aac", "-b:a", bitrate],
        "ogg": ["-c:a", "libvorbis", "-b:a", bitrate],
        "flac": ["-c:a", "flac"],
    }
    cmd += codec_map[out_format] + [out_path]
    _run_ffmpeg(cmd, err_prefix="Audio processing failed")

    mime_map = {
        "mp3": "audio/mpeg", "wav": "audio/wav", "m4a": "audio/mp4",
        "ogg": "audio/ogg", "flac": "audio/flac",
    }
    files = [{
        "job_id": job_id,
        "filename": out_name,
        "kind": "audio",
        "mime": mime_map[out_format],
        "size": format_filesize(os.path.getsize(out_path)),
        "label": f"Download {out_format.upper()} ({format_filesize(os.path.getsize(out_path))})",
    }]
    save_output_manifest(job_id, "Audio Studio", title, files)
    return {"files": files, "summary": f"Exported {out_format.upper()} ({format_filesize(os.path.getsize(out_path))})."}


def mix_or_join_audio(job_id, path_a, path_b, mode="mix", vol_a=1.0, vol_b=0.4, out_format="mp3", progress_cb=None):
    """Mix two audio tracks together or join them back-to-back."""
    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    out_format = out_format if out_format in ("mp3", "wav", "m4a") else "mp3"
    out_name = f"audio_{mode}.{out_format}"
    out_path = os.path.join(out_dir, out_name)

    if progress_cb:
        progress_cb(45, "Combining audio tracks...")

    if mode == "concat":
        fc = (
            f"[0:a]volume={vol_a:.2f},aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a0];"
            f"[1:a]volume={vol_b:.2f},aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a1];"
            "[a0][a1]concat=n=2:v=0:a=1[aout]"
        )
        cmd = ["ffmpeg", "-y", "-i", path_a, "-i", path_b, "-filter_complex", fc, "-map", "[aout]"]
    else:
        fc = (
            f"[0:a]volume={vol_a:.2f}[a0];"
            f"[1:a]volume={vol_b:.2f}[a1];"
            "[a0][a1]amix=inputs=2:duration=first:dropout_transition=2[aout]"
        )
        cmd = ["ffmpeg", "-y", "-i", path_a, "-stream_loop", "-1", "-i", path_b, "-filter_complex", fc, "-map", "[aout]"]

    codec = ["-c:a", "pcm_s16le"] if out_format == "wav" else (["-c:a", "aac", "-b:a", "192k"] if out_format == "m4a" else ["-c:a", "libmp3lame", "-b:a", "192k"])
    cmd += codec + [out_path]
    _run_ffmpeg(cmd, err_prefix="Audio mix failed")

    mime = "audio/wav" if out_format == "wav" else ("audio/mp4" if out_format == "m4a" else "audio/mpeg")
    files = [{
        "job_id": job_id,
        "filename": out_name,
        "kind": "audio",
        "mime": mime,
        "size": format_filesize(os.path.getsize(out_path)),
        "label": f"Download Combined {out_format.upper()} ({format_filesize(os.path.getsize(out_path))})",
    }]
    save_output_manifest(job_id, "Audio Mixer", f"{mode.title()} 2 tracks", files)
    return {"files": files, "summary": f"{mode.title()} completed ({format_filesize(os.path.getsize(out_path))})."}


def create_waveform_video(job_id, audio_path, title, style="bars", color="#38bdf8", aspect="16:9", progress_cb=None):
    """Turn an audio track into an MP4 waveform/spectrum visualizer video."""
    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    w, h = (720, 1280) if aspect == "9:16" else ((1080, 1080) if aspect == "1:1" else (1280, 720))
    hex_col = color.lstrip("#") if isinstance(color, str) else "38bdf8"
    if len(hex_col) != 6 or any(c not in "0123456789abcdefABCDEF" for c in hex_col):
        hex_col = "38bdf8"

    out_name = f"{sanitize_filename(title, 'audio')}_visualizer.mp4"
    out_path = os.path.join(out_dir, out_name)

    if progress_cb:
        progress_cb(40, "Rendering audio waveform video...")

    wave_h = max(180, h // 3)
    if style == "line":
        wave_filter = f"[0:a]showwaves=s={w}x{wave_h}:mode=cline:colors=0x{hex_col}:rate=25[wave]"
    else:
        wave_filter = f"[0:a]showwaves=s={w}x{wave_h}:mode=p2p:colors=0x{hex_col}:rate=25[wave]"

    temp_title = os.path.join(out_dir, "_wave_title.txt")
    font_path = find_banner_font()
    title_filter = ""
    run_cwd = None
    try:
        clean_title = (title or "Audio Track").strip()[:50]
        with open(temp_title, "w", encoding="utf-8") as f:
            f.write(clean_title)
        run_cwd = out_dir
        font_opt = f"fontfile='{escape_ffmpeg_filter_path(font_path)}':" if font_path else ""
        title_filter = f",drawtext={font_opt}textfile=_wave_title.txt:expansion=none:fontcolor=white:fontsize=38:x=(w-text_w)/2:y=h*0.18"

        fc = (
            f"color=c=0x0b1224:s={w}x{h}:r=25[bg];"
            f"{wave_filter};"
            f"[bg][wave]overlay=0:(H-h)/2:shortest=1{title_filter},format=yuv420p[v]"
        )
        cmd = [
            "ffmpeg", "-y", "-i", os.path.abspath(audio_path),
            "-filter_complex", fc,
            "-map", "[v]", "-map", "0:a:0",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
            "-shortest", "-movflags", "+faststart", os.path.abspath(out_path),
        ]
        _run_ffmpeg(cmd, cwd=run_cwd, err_prefix="Waveform video failed")
    finally:
        if os.path.exists(temp_title):
            os.remove(temp_title)

    files = [{
        "job_id": job_id,
        "filename": out_name,
        "kind": "video",
        "mime": "video/mp4",
        "size": format_filesize(os.path.getsize(out_path)),
        "label": f"Download Visualizer MP4 ({format_filesize(os.path.getsize(out_path))})",
    }]
    save_output_manifest(job_id, "Audio Visualizer", title, files)
    return {"files": files, "summary": f"Created {w}×{h} waveform video."}
