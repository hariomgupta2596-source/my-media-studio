import os
import textwrap
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from .storage import OUTPUTS_FOLDER, format_filesize, sanitize_filename, save_output_manifest
from .video_ops import find_banner_font

IMAGE_PRESETS = {
    "custom": {"label": "Custom / Keep Size", "size": None},
    "yt_thumb": {"label": "YouTube Thumbnail (1280×720)", "size": (1280, 720)},
    "shorts_cover": {"label": "Shorts / Reels Cover (1080×1920)", "size": (1080, 1920)},
    "ig_square": {"label": "Instagram Square (1080×1080)", "size": (1080, 1080)},
    "x_banner": {"label": "X / Twitter Banner (1500×500)", "size": (1500, 500)},
    "avatar": {"label": "Profile Avatar (512×512)", "size": (512, 512)},
}

IMAGE_FILTERS = {
    "none": "Original",
    "bw": "Archive B&W (cinematic-film)",
    "sepia": "Sepia Vintage (cinematic-film)",
    "cinematic": "Cinematic Contrast",
    "warm": "Warm Golden",
    "cool": "Cool Tech",
    "vibrant": "Vibrant Pop",
    "blur": "Soft Blur",
    "sharpen": "Crisp Sharpen",
    "sketch": "Pencil Sketch Edges",
}


def _hex_to_rgb(value, fallback=(99, 102, 241)):
    h = (value or "").lstrip("#")
    if len(h) == 6:
        try:
            return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            pass
    return fallback


def _load_font(size):
    fp = find_banner_font()
    if fp:
        try:
            return ImageFont.truetype(fp, size)
        except Exception:
            pass
    return ImageFont.load_default()


def _apply_filter(im, filter_name):
    rgb = im.convert("RGB")
    if filter_name == "bw":
        g = ImageOps.grayscale(rgb)
        return ImageEnhance.Contrast(g).enhance(1.25).convert("RGB")
    if filter_name == "sepia":
        g = ImageOps.grayscale(rgb)
        return ImageOps.colorize(g, black="#24160b", white="#f3dfbf").convert("RGB")
    if filter_name == "cinematic":
        out = ImageEnhance.Contrast(rgb).enhance(1.28)
        out = ImageEnhance.Color(out).enhance(0.88)
        return ImageEnhance.Brightness(out).enhance(0.95)
    if filter_name == "warm":
        r, g, b = rgb.split()
        r = r.point(lambda x: min(255, int(x * 1.12)))
        b = b.point(lambda x: int(x * 0.88))
        return Image.merge("RGB", (r, g, b))
    if filter_name == "cool":
        r, g, b = rgb.split()
        r = r.point(lambda x: int(x * 0.90))
        b = b.point(lambda x: min(255, int(x * 1.14)))
        return Image.merge("RGB", (r, g, b))
    if filter_name == "vibrant":
        out = ImageEnhance.Color(rgb).enhance(1.45)
        return ImageEnhance.Contrast(out).enhance(1.12)
    if filter_name == "blur":
        return rgb.filter(ImageFilter.GaussianBlur(radius=4))
    if filter_name == "sharpen":
        return rgb.filter(ImageFilter.UnsharpMask(radius=2, percent=150, threshold=3))
    if filter_name == "sketch":
        edges = rgb.convert("L").filter(ImageFilter.FIND_EDGES)
        return ImageOps.invert(edges).convert("RGB")
    return rgb


def process_image(
    job_id, src_path, title, preset="custom", width=None, height=None,
    fit_mode="cover", out_format="png", quality=88,
    filter_name="none", brightness=1.0, contrast=1.0, saturation=1.0, sharpness=1.0,
    rotate=0, flip_h=False,
    headline="", subtitle="", badge_text="", accent_color="#6366f1",
    progress_cb=None,
):
    """Resize, crop, convert, color-grade, and overlay thumbnail text on an image."""
    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    out_format = out_format.lower()
    if out_format not in ("png", "jpg", "jpeg", "webp", "bmp", "ico", "pdf"):
        out_format = "png"
    if out_format == "jpeg":
        out_format = "jpg"
    quality = max(20, min(100, int(quality or 88)))

    if progress_cb:
        progress_cb(30, "Processing image...")

    with Image.open(src_path) as raw_im:
        im = ImageOps.exif_transpose(raw_im)
        has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
        if flip_h:
            im = ImageOps.mirror(im)
        rot = int(rotate or 0) % 360
        if rot:
            im = im.rotate(-rot, expand=True)

        # Target sizing
        target = IMAGE_PRESETS.get(preset, {}).get("size")
        if not target:
            w = int(width) if width else None
            h = int(height) if height else None
            if w and h:
                target = (max(16, min(4096, w)), max(16, min(4096, h)))
            elif w:
                ratio = w / max(1, im.width)
                target = (max(16, min(4096, w)), max(16, int(im.height * ratio)))
            elif h:
                ratio = h / max(1, im.height)
                target = (max(16, int(im.width * ratio)), max(16, min(4096, h)))

        if target:
            tw, th = target
            if fit_mode == "stretch":
                im = im.resize((tw, th), Image.Resampling.LANCZOS)
            elif fit_mode == "contain":
                base_rgb = im.convert("RGB")
                bg = ImageOps.fit(base_rgb, (tw, th), method=Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(26))
                fg = base_rgb.copy()
                fg.thumbnail((tw, th), Image.Resampling.LANCZOS)
                bg.paste(fg, ((tw - fg.width) // 2, (th - fg.height) // 2))
                im = bg
            else:
                im = ImageOps.fit(im, (tw, th), method=Image.Resampling.LANCZOS)

        # Apply preset filter + manual enhancements
        if filter_name and filter_name != "none":
            im = _apply_filter(im, filter_name)
        else:
            im = im.convert("RGBA" if (has_alpha and out_format in ("png", "webp", "ico")) else "RGB")

        work_rgb = im.convert("RGB")
        if abs(float(brightness or 1.0) - 1.0) > 0.01:
            work_rgb = ImageEnhance.Brightness(work_rgb).enhance(max(0.2, min(2.5, float(brightness))))
        if abs(float(contrast or 1.0) - 1.0) > 0.01:
            work_rgb = ImageEnhance.Contrast(work_rgb).enhance(max(0.2, min(2.5, float(contrast))))
        if abs(float(saturation or 1.0) - 1.0) > 0.01:
            work_rgb = ImageEnhance.Color(work_rgb).enhance(max(0.0, min(2.5, float(saturation))))
        if abs(float(sharpness or 1.0) - 1.0) > 0.01:
            work_rgb = ImageEnhance.Sharpness(work_rgb).enhance(max(0.0, min(3.0, float(sharpness))))

        if im.mode == "RGBA" and filter_name == "none":
            r, g, b = work_rgb.split()
            a = im.split()[3]
            im = Image.merge("RGBA", (r, g, b, a))
        else:
            im = work_rgb

        # Optional Thumbnail / Banner text designer overlay
        hl = (headline or "").strip()[:80]
        sub = (subtitle or "").strip()[:120]
        bdg = (badge_text or "").strip()[:28]
        if hl or sub or bdg:
            base_rgba = im.convert("RGBA")
            overlay = Image.new("RGBA", base_rgba.size, (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)
            w, h = base_rgba.size
            accent = _hex_to_rgb(accent_color)

            # Bottom gradient scrim for readable text
            scrim_h = int(h * (0.48 if (hl and sub) else 0.36))
            if hl or sub:
                for y in range(scrim_h):
                    alpha = int(205 * (y / max(1, scrim_h)))
                    draw.line([(0, h - scrim_h + y), (w, h - scrim_h + y)], fill=(7, 11, 20, alpha))

            pad_x = max(20, int(w * 0.05))
            if bdg:
                bf = _load_font(max(14, int(h * 0.042)))
                bbox = draw.textbbox((0, 0), bdg.upper(), font=bf)
                bw = (bbox[2] - bbox[0]) + 28
                bh = (bbox[3] - bbox[1]) + 16
                draw.rounded_rectangle([pad_x, int(h * 0.06), pad_x + bw, int(h * 0.06) + bh], radius=999, fill=(*accent, 235))
                draw.text((pad_x + 14, int(h * 0.06) + 6), bdg.upper(), font=bf, fill=(255, 255, 255, 255))

            cur_y = h - max(24, int(h * 0.06))
            if sub:
                sf = _load_font(max(14, int(h * 0.048)))
                s_lines = textwrap.wrap(sub, width=max(18, int(w / max(10, int(h * 0.028)))))[:2]
                for line in reversed(s_lines):
                    bb = draw.textbbox((0, 0), line, font=sf)
                    lh = bb[3] - bb[1]
                    cur_y -= lh + 8
                    draw.text((pad_x + 2, cur_y + 2), line, font=sf, fill=(0, 0, 0, 200))
                    draw.text((pad_x, cur_y), line, font=sf, fill=(226, 232, 240, 255))
                cur_y -= 10

            if hl:
                hf = _load_font(max(22, int(h * 0.10)))
                h_lines = textwrap.wrap(hl, width=max(12, int(w / max(16, int(h * 0.055)))))[:2]
                for line in reversed(h_lines):
                    bb = draw.textbbox((0, 0), line, font=hf)
                    lh = bb[3] - bb[1]
                    cur_y -= lh + 10
                    draw.text((pad_x + 3, cur_y + 3), line, font=hf, fill=(0, 0, 0, 220))
                    draw.text((pad_x, cur_y), line, font=hf, fill=(255, 255, 255, 255))

            im = Image.alpha_composite(base_rgba, overlay)

        out_name = f"{sanitize_filename(title, 'image')}_edited.{out_format}"
        out_path = os.path.join(out_dir, out_name)

        if out_format == "jpg":
            im.convert("RGB").save(out_path, "JPEG", quality=quality, optimize=True)
            mime = "image/jpeg"
        elif out_format == "webp":
            im.save(out_path, "WEBP", quality=quality)
            mime = "image/webp"
        elif out_format == "bmp":
            im.convert("RGB").save(out_path, "BMP")
            mime = "image/bmp"
        elif out_format == "ico":
            ico_im = im.convert("RGBA")
            ico_im.thumbnail((256, 256), Image.Resampling.LANCZOS)
            ico_im.save(out_path, "ICO", sizes=[(256, 256), (64, 64), (32, 32)])
            mime = "image/x-icon"
        elif out_format == "pdf":
            im.convert("RGB").save(out_path, "PDF", resolution=150.0)
            mime = "application/pdf"
        else:
            im.save(out_path, "PNG", optimize=True)
            mime = "image/png"

        final_w, final_h = im.size

    in_size = os.path.getsize(src_path)
    out_size = os.path.getsize(out_path)
    files = [{
        "job_id": job_id,
        "filename": out_name,
        "kind": "document" if out_format == "pdf" else "image",
        "mime": mime,
        "size": format_filesize(out_size),
        "label": f"Download {out_format.upper()} ({final_w}×{final_h} · {format_filesize(out_size)})",
    }]
    save_output_manifest(job_id, "Image Studio", title, files)
    return {
        "files": files,
        "summary": f"{final_w}×{final_h} {out_format.upper()} · {format_filesize(in_size)} → {format_filesize(out_size)}.",
    }


def make_seamless_tile(job_id, src_path, title, size=512, progress_cb=None):
    """Create a seamless mirror-tiled texture PNG (inspired by scenario-textures)."""
    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    size = max(128, min(1024, int(size or 512)))
    half = size // 2

    if progress_cb:
        progress_cb(40, "Building seamless texture tile...")

    with Image.open(src_path) as raw_im:
        q = ImageOps.fit(ImageOps.exif_transpose(raw_im).convert("RGB"), (half, half), method=Image.Resampling.LANCZOS)
        tile = Image.new("RGB", (half * 2, half * 2))
        tile.paste(q, (0, 0))
        tile.paste(ImageOps.mirror(q), (half, 0))
        tile.paste(ImageOps.flip(q), (0, half))
        tile.paste(ImageOps.flip(ImageOps.mirror(q)), (half, half))

        out_name = f"{sanitize_filename(title, 'texture')}_seamless.png"
        out_path = os.path.join(out_dir, out_name)
        tile.save(out_path, "PNG")

        # Also create a 2x2 preview to prove there are zero seams
        prev = Image.new("RGB", (tile.width * 2, tile.height * 2))
        for ry in (0, tile.height):
            for rx in (0, tile.width):
                prev.paste(tile, (rx, ry))
        prev.thumbnail((720, 720), Image.Resampling.LANCZOS)
        prev_name = f"{sanitize_filename(title, 'texture')}_preview_2x2.png"
        prev_path = os.path.join(out_dir, prev_name)
        prev.save(prev_path, "PNG")

    files = [
        {
            "job_id": job_id,
            "filename": out_name,
            "kind": "image",
            "mime": "image/png",
            "size": format_filesize(os.path.getsize(out_path)),
            "label": f"Download Seamless Tile ({half * 2}×{half * 2})",
        },
        {
            "job_id": job_id,
            "filename": prev_name,
            "kind": "image",
            "mime": "image/png",
            "size": format_filesize(os.path.getsize(prev_path)),
            "label": "Download 2×2 Tiling Preview",
        },
    ]
    save_output_manifest(job_id, "Seamless Texture", title, files)
    return {"files": files, "summary": f"Generated seamless {half * 2}×{half * 2} tile + 2×2 preview."}


def create_collage(job_id, image_paths, cols=2, cell_size=480, gap=12, bg_color="#0f172a", progress_cb=None):
    """Combine 2–9 images into a clean grid collage PNG."""
    if len(image_paths) < 2:
        raise ValueError("Please upload at least 2 images for a collage.")
    out_dir = os.path.join(OUTPUTS_FOLDER, job_id)
    os.makedirs(out_dir, exist_ok=True)
    cols = max(1, min(4, int(cols or 2)))
    cell_size = max(160, min(800, int(cell_size or 480)))
    gap = max(0, min(40, int(gap or 12)))
    rows = (len(image_paths) + cols - 1) // cols
    bg = _hex_to_rgb(bg_color, (15, 23, 42))

    if progress_cb:
        progress_cb(45, f"Building {cols}×{rows} collage...")

    canvas = Image.new("RGB", (cols * cell_size + (cols + 1) * gap, rows * cell_size + (rows + 1) * gap), bg)
    for idx, p in enumerate(image_paths[:9]):
        with Image.open(p) as raw_im:
            tile = ImageOps.fit(ImageOps.exif_transpose(raw_im).convert("RGB"), (cell_size, cell_size), method=Image.Resampling.LANCZOS)
            r, c = divmod(idx, cols)
            canvas.paste(tile, (gap + c * (cell_size + gap), gap + r * (cell_size + gap)))

    out_name = "collage.png"
    out_path = os.path.join(out_dir, out_name)
    canvas.save(out_path, "PNG")
    files = [{
        "job_id": job_id,
        "filename": out_name,
        "kind": "image",
        "mime": "image/png",
        "size": format_filesize(os.path.getsize(out_path)),
        "label": f"Download Collage PNG ({canvas.width}×{canvas.height})",
    }]
    save_output_manifest(job_id, "Collage", f"{len(image_paths)} images collage", files)
    return {"files": files, "summary": f"Created {cols}×{rows} collage ({canvas.width}×{canvas.height})."}
