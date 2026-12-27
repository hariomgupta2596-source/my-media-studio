# My Media Studio

A unified local Flask studio for **video, audio, images, and AI media workflows** — preserving all original downloader & Shorts features while integrating capabilities from your installed media skills (`ai-video-editor`, `faceless-shorts`, `cinematic-film`, `sam-stickman-animation`, and `scenario-*`).

## Studios Included

0. **AI Studio Agent (Per-User Google Gemini Account)**
   - Connect your own Google Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey) (stored only in your isolated Flask browser session — never hardcoded or written to disk).
   - Switch across Gemini models (`gemini-3.8-flash`, `gemini-4-argon`, `gemini-4-carbon`, `gemini-3.5-flash-lite`, plus models listed on your account).
   - Command all 20 studio tools naturally in chat — including **Nano Banana 2.1 AI image generation/editing**, **Gemini Omni 1.2 Flash AI video generation (3s–15s + audio)**, **Gemini 3.8 TTS**, Shorts slicing, auto-cutting silences, Whisper transcription, voiceovers, thumbnails, seamless textures, collages, and slideshows — with inline live progress bars and playable previews.
1. **Shorts & Links**
   - Preview link metadata, download `360p`–`1080p` / Best MP4, `192 kbps` MP3, thumbnail, `.txt` transcript, or `.srt` subtitles.
   - Auto Shorts slicer (`9:16 Blur Background`, `9:16 Center Crop`, `Original`), custom moment clipper with **dual-handle range slider** & **clickable chapters**, **title hook banners** (`{n}` numbering), **burned-in captions**, **GIF export** (max 30s), local video upload (up to `500 MB`), source caching, live progress, and Recent Shorts history.
2. **Video Lab**
   - **Auto-Cut Silence** (`ai-video-editor` style) with `-14 LUFS` loudness normalization and cut summary.
   - **Convert / Compress / Resize / Trim / Speed / Reverse / Mute** (`MP4`, `WEBM`, `MOV`, `MKV`, `GIF`).
   - **Merge Clips** (2–8 videos normalized & concatenated).
   - **Mix / Replace Audio Track** on any video.
   - **Extract Frames & Contact Sheet**.
   - **Image-to-Video Slideshow** with Ken Burns slow zoom & optional audio.
3. **Audio Lab**
   - **AI Voiceover (TTS)** via `edge-tts` (12 neural English/Hindi/Spanish/French voices) with offline `pyttsx3` fallback.
   - **Local Transcription** via `faster-whisper` (`.txt` + `.srt` + inline preview).
   - **Convert / Trim / Fade / Speed / Volume / EQ Presets / `-14 LUFS`** (`MP3`, `WAV`, `M4A`, `OGG`, `FLAC`).
   - **Mix or Join 2 Audio Tracks**.
   - **Waveform Visualizer MP4** generator.
4. **Image Lab**
   - **Resize / Crop / Social Presets / Convert** (`PNG`, `JPG`, `WEBP`, `BMP`, `ICO`, `PDF`).
   - **Cinematic Color Grading & Filters** (`Archive B&W`, `Sepia`, `Cinematic`, `Warm`, `Cool`, `Vibrant`, `Blur`, `Sharpen`, `Sketch`) + manual sliders.
   - **Thumbnail / Banner Text Designer** (headline, subtitle, corner badge, gradient scrim).
   - **Seamless Tileable Texture Generator** (+ `2×2` tiling proof preview).
   - **Grid Collage Builder** (2–9 images).
5. **Skills Hub & Unified Outputs Library**
   - Live status scan of installed media skills (`ai-video-editor` 7 styles, `faceless-shorts` 6 styles, `cinematic-film` 4 looks, `SAM`, `scenario-*`).
   - One-click **Launch SAM Desktop App** button (`SAM.exe`) on Windows.
   - Structured **Workflow & Prompt Builder** with copy-to-clipboard.
   - **Outputs Library** with preview, download, ZIP bundle, and delete (auto-cleanup after 2 hours, protecting active requests).

## Google Account Sign-In, Profile & Settings
1. Copy `.env.example` to `.env`.
2. Create an OAuth 2.0 Web Client in [Google Cloud Console](https://console.cloud.google.com/apis/credentials) with authorized redirect URI:
   `http://127.0.0.1:5000/auth/google/callback`
3. Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and a random `FLASK_SECRET_KEY` in `.env`, then restart `python app.py`.
4. Each signed-in user gets their own SQLite profile (`data/studio.db`), Fernet-encrypted Gemini API key, persistent studio defaults, accent theme (`Pink & Blue`, `Indigo & Cyan`, `Emerald & Teal`, `Amber & Rose`), and isolated Outputs Library. *(You can also use a quick Local Profile before configuring Google OAuth.)*

## Setup & Run
```bash
pip install -r requirements.txt
python app.py
```
Requires **Python 3.10+** and **FFmpeg** on `PATH` (check with `ffmpeg -version`).
