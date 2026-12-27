import json
import os
import subprocess

SKILLS_ROOT = os.path.expanduser(r"~\.gemini\config\skills")
SAM_EXE = os.path.expanduser(r"~\AppData\Local\Programs\SAM\SAM.exe")

FACELESS_STYLES = [
    {"id": "deep-dive", "title": "Deep Dive 3D", "desc": "Sculpted 3D people & glowing x-ray science explainers (9:16)."},
    {"id": "night-file", "title": "Night File 3D", "desc": "Dark moody 3D mysteries & true crime with typewriter dates."},
    {"id": "inside-out", "title": "Inside Out", "desc": "Fast flat 2D x-ray explainers with bold 1–3 word captions."},
    {"id": "stick-story", "title": "Stick Story", "desc": "Stick-figure survival steps with acting eyes & gold cards."},
    {"id": "paper-atlas", "title": "Paper Atlas", "desc": "History in cut paper with parchment maps & crimson routes."},
    {"id": "tall-tale", "title": "Tall Tale 3D", "desc": "2D cartoon characters in a sunny 3D world for funny stories."},
]

CINEMATIC_LOOKS = [
    {"id": "wall", "title": "Evidence Wall", "desc": "History, true crime, archive prints, red string & maps."},
    {"id": "studio", "title": "Clean Studio", "desc": "Product launches, founder stories, crisp cards & counters."},
    {"id": "blueprint", "title": "Blueprint / Paper", "desc": "Science & engineering diagrams, pen marks & routes."},
    {"id": "night", "title": "Night Cinema", "desc": "Tech, space, trailers with bold type & dark atmosphere."},
]

SCENARIO_LANES = [
    {"id": "txt2img", "title": "Scenario Text → Image", "desc": "Generate key art, thumbnails, characters, icons."},
    {"id": "img2img", "title": "Scenario Image Edit / Inpaint", "desc": "Restyle, swap objects, remove backgrounds, upscale."},
    {"id": "txt2video", "title": "Scenario Text → Video", "desc": "Shot-directed clips, camera moves & ambient audio."},
    {"id": "img2video", "title": "Scenario Image → Video", "desc": "Animate a still frame with dolly, orbit & motion control."},
    {"id": "txt2audio", "title": "Scenario Audio / Music / SFX", "desc": "Sound effects, foley, loops, TTS & full songs with lyrics."},
    {"id": "textures", "title": "Scenario Seamless Textures", "desc": "Tileable PBR surfaces (albedo, normal, roughness)."},
    {"id": "skyboxes", "title": "Scenario 360 Skyboxes", "desc": "Equirectangular backdrops & HDRI-style environments."},
    {"id": "sonilo", "title": "Sonilo Video Scoring", "desc": "Score silent clips with synced SFX, foley & soundtrack."},
]


def _load_ai_editor_styles():
    idx_path = os.path.join(SKILLS_ROOT, "ai-video-editor", "styles", "index.json")
    if os.path.isfile(idx_path):
        try:
            with open(idx_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return []


def get_skills_catalog():
    """Return live status and metadata for all installed video, audio, and image skills."""
    def exists(name):
        return os.path.isdir(os.path.join(SKILLS_ROOT, name))

    scenario_installed = sorted(
        d for d in (os.listdir(SKILLS_ROOT) if os.path.isdir(SKILLS_ROOT) else [])
        if d.startswith("scenario")
    )

    return {
        "ai_video_editor": {
            "installed": exists("ai-video-editor"),
            "path": os.path.join(SKILLS_ROOT, "ai-video-editor"),
            "styles": _load_ai_editor_styles(),
        },
        "faceless_shorts": {
            "installed": exists("faceless-shorts"),
            "path": os.path.join(SKILLS_ROOT, "faceless-shorts"),
            "styles": FACELESS_STYLES,
        },
        "cinematic_film": {
            "installed": exists("cinematic-film"),
            "path": os.path.join(SKILLS_ROOT, "cinematic-film"),
            "looks": CINEMATIC_LOOKS,
        },
        "sam_stickman": {
            "installed": os.path.isfile(SAM_EXE),
            "skill_installed": exists("sam-stickman-animation"),
            "exe_path": SAM_EXE,
        },
        "scenario": {
            "installed": bool(scenario_installed),
            "count": len(scenario_installed),
            "skills": scenario_installed,
            "lanes": SCENARIO_LANES,
        },
    }


def launch_sam():
    """Launch SAM (Stickman Animation Maker) if installed locally on Windows."""
    if not os.path.isfile(SAM_EXE):
        raise FileNotFoundError(f"SAM.exe was not found at {SAM_EXE}.")
    subprocess.Popen([SAM_EXE], cwd=os.path.dirname(SAM_EXE))
    return {"launched": True, "path": SAM_EXE}


def build_skill_prompt(skill_type, topic, style="", language="en", extra=""):
    """Generate structured, ready-to-run workflow prompts & commands matching the user's skills."""
    topic = (topic or "").strip() or "your topic here"
    extra = (extra or "").strip()

    if skill_type == "ai-video-editor":
        chosen = style or "warm-canvas"
        return {
            "title": "AI Video Editor Workflow",
            "command": f'python "{os.path.join(SKILLS_ROOT, "ai-video-editor", "scripts", "transcribe.py")}" "YOUR_VIDEO.mp4" --lang {language}',
            "prompt": (
                f"Use the ai-video-editor skill to edit my talking-head video about \"{topic}\". "
                f"Style: {chosen}. Language: {language}. Cut silences (natural 0.3s) and retakes, "
                f"show me the mistake-cut list before rendering, add tasteful motion graphics, "
                f"and normalize loudness to -14 LUFS."
                + (f" Extra notes: {extra}" if extra else "")
            ),
        }
    if skill_type == "faceless-shorts":
        chosen = style or "deep-dive"
        return {
            "title": "Faceless Shorts Brief",
            "command": f'bash "{os.path.join(SKILLS_ROOT, "faceless-shorts", "scripts", "new_video.sh")}" {chosen} my-short',
            "prompt": (
                f"Use the faceless-shorts skill in {chosen} style to create a 35s 9:16 short about \"{topic}\". "
                f"Include a strong hook question, conversational narration, word-synced yellow-accent captions, "
                f"built-in background music bed, and verify every frame on the contact sheet before delivering."
                + (f" Extra notes: {extra}" if extra else "")
            ),
        }
    if skill_type == "cinematic-film":
        chosen = style or "studio"
        return {
            "title": "Cinematic Film Brief",
            "command": f'python "{os.path.join(SKILLS_ROOT, "cinematic-film", "scripts", "new_project.py")}" my-film',
            "prompt": (
                f"Use the cinematic-film skill with the \"{chosen}\" look to create a 60–90s narrated documentary/explainer "
                f"about \"{topic}\". Start with script.json and beats.md for my approval, source licensed archival visuals "
                f"or clean cards, synthesize SFX, duck music under the voiceover, and burn in captions."
                + (f" Extra notes: {extra}" if extra else "")
            ),
        }
    # Scenario MCP structured prompt builder
    lane = style or "txt2img"
    if lane in ("txt2video", "img2video"):
        prompt = (
            f"Use Scenario MCP ({lane}): Medium shot of {topic}. One clear subject action, slow dolly-in camera move, "
            f"motivated natural key lighting, crisp full-frame composition, no subtitles, no on-screen text. "
            f"Diegetic room tone and subtle ambience."
            + (f" {extra}" if extra else "")
        )
    elif lane == "txt2audio":
        prompt = (
            f"Use Scenario MCP (txt2audio): {topic}. Specify clear mood, pacing, acoustic space, and clean mix. "
            f"Use dry single-event phrasing for SFX, or separate style and lyrics sections for songs."
            + (f" {extra}" if extra else "")
        )
    elif lane == "textures":
        prompt = (
            f"Use Scenario MCP (seamless texture): Tileable PBR surface of {topic}, top-down orthographic view, "
            f"even diffuse lighting, no shadows, clean repeating edges suitable for game engines."
            + (f" {extra}" if extra else "")
        )
    elif lane == "skyboxes":
        prompt = (
            f"Use Scenario MCP (skybox): 360 equirectangular panorama of {topic}, seamless horizon wrap, "
            f"balanced sky-to-ground exposure, no visible seams or text."
            + (f" {extra}" if extra else "")
        )
    elif lane == "sonilo":
        prompt = (
            f"Use Scenario MCP (Sonilo video scoring): Score the clip of {topic} with synchronized foley, "
            f"ambience, and background soundtrack matched to on-screen cuts."
            + (f" {extra}" if extra else "")
        )
    else:
        prompt = (
            f"Use Scenario MCP ({lane}): High-detail full-frame composition of {topic}, edge-to-edge framing, "
            f"no letterboxing, no watermarks, clean lighting and rich material texture."
            + (f" {extra}" if extra else "")
        )
    return {
        "title": f"Scenario MCP Brief ({lane})",
        "command": "recommend → model_schema_get → model_run → jobs_wait → asset_display → asset_download",
        "prompt": prompt,
    }
