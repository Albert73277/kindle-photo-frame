"""Image processing utilities optimized for Kindle Paperwhite 3 (16-level e-ink grayscale)."""

from __future__ import annotations

from io import BytesIO
from typing import Literal

from PIL import Image, ImageEnhance, ImageOps

try:
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:
    pass

KINDLE_PW3_PORTRAIT = (1072, 1448)
KINDLE_PW3_LANDSCAPE = (1448, 1072)

Orientation = Literal["portrait", "landscape"]
FitMode = Literal["cover", "contain"]


def _build_eink_16_palette() -> Image.Image:
    """Create a 16-level grayscale palette image (0, 17, 34, ..., 255) for Floyd-Steinberg dithering."""
    palette_img = Image.new("P", (1, 1))
    # Pillow 'P' palette requires 256 RGB triplets (768 ints). Pad remaining entries with 255.
    palette_data: list[int] = []
    for level in range(16):
        gray = level * 17
        palette_data.extend((gray, gray, gray))
    palette_data.extend([255, 255, 255] * (256 - 16))
    palette_img.putpalette(palette_data)
    return palette_img


_EINK_16_PALETTE = _build_eink_16_palette()


def resolve_target_size(orientation: str = "portrait") -> tuple[int, int]:
    """Return the native PW3 screen dimensions for the given orientation."""
    normalized = (orientation or "portrait").strip().lower()
    if normalized == "portrait":
        return KINDLE_PW3_PORTRAIT
    if normalized == "landscape":
        return KINDLE_PW3_LANDSCAPE
    raise ValueError(f"不支持的屏幕方向: {orientation!r}，仅支持 portrait 或 landscape")


def process_photo_bytes(
    raw_bytes: bytes,
    orientation: str = "portrait",
    fit_mode: str = "cover",
    contrast: float = 1.08,
    image_format: str = "jpeg",
    jpeg_quality: int = 85,
) -> bytes:
    """Convert raw photo bytes into a 16-level Floyd-Steinberg dithered JPEG/PNG for Kindle PW3."""
    target_size = resolve_target_size(orientation)
    mode = (fit_mode or "cover").strip().lower()
    if mode not in ("cover", "contain"):
        raise ValueError(f"不支持的裁切模式: {fit_mode!r}，仅支持 cover 或 contain")
    fmt = (image_format or "jpeg").strip().lower()
    if fmt not in ("jpeg", "png"):
        raise ValueError(f"不支持的输出格式: {image_format!r}，仅支持 jpeg 或 png")

    with Image.open(BytesIO(raw_bytes)) as src:
        img = ImageOps.exif_transpose(src)
        img = img.convert("L")

        if mode == "cover":
            img = ImageOps.fit(
                img,
                target_size,
                method=Image.Resampling.LANCZOS,
                centering=(0.5, 0.5),
            )
        else:
            img = ImageOps.pad(
                img,
                target_size,
                method=Image.Resampling.LANCZOS,
                color=255,
            )

        if contrast != 1.0:
            img = ImageEnhance.Contrast(img).enhance(contrast)

        # Quantize via RGB -> 16-gray palette with Floyd-Steinberg dithering, then save as 'L' PNG.
        dithered = img.convert("RGB").quantize(
            palette=_EINK_16_PALETTE,
            dither=Image.Dither.FLOYDSTEINBERG,
        )
        final_img = dithered.convert("L")

        out = BytesIO()
        if fmt == "png":
            final_img.save(out, format="PNG", optimize=True)
        else:
            final_img.save(
                out,
                format="JPEG",
                quality=max(1, min(100, int(jpeg_quality))),
                optimize=True,
            )
        return out.getvalue()
