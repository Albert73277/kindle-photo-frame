"""Static site generator that syncs an iCloud shared album for Kindle Paperwhite 3."""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from icloud_client import PhotoAsset, download_bytes, fetch_album_photos
from image_processor import process_photo_bytes

DEFAULT_TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "index.html"
DEFAULT_SOURCE_DIR = Path("source_photos")
_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-]{4,128}$")
_PHOTO_NAME_SORT_RE = re.compile(r"^(\d{8}_\d{6})(?:_(\d+))?(?=\.|$)")
_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"}

_DECOY_INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="robots" content="noindex, nofollow">
  <title>Not Found</title>
</head>
<body></body>
</html>
"""

_ROBOTS_TXT = "User-agent: *\nDisallow: /\n"


def sanitize_site_path(site_path_secret: str | None) -> str:
    """Validate and normalize the optional secret subpath under dist/."""
    raw = (site_path_secret or "").strip().strip("/\\")
    if not raw:
        return ""
    if not _SAFE_SEGMENT_RE.match(raw):
        raise ValueError(
            "SITE_PATH_SECRET 只能包含 4~128 位字母、数字、下划线或连字符，不能包含路径分隔符或 '..'"
        )
    return raw


def render_index_html(
    template_text: str,
    photo_rel_paths: list[str],
    slide_interval_sec: int,
    reload_interval_sec: int,
    updated_at: str,
) -> str:
    """Render the ES5-compatible Kindle slideshow HTML page."""
    photos_json = json.dumps(photo_rel_paths, ensure_ascii=True)
    first_photo = html.escape(photo_rel_paths[0], quote=True) if photo_rel_paths else ""
    rendered = template_text.replace("__PHOTOS_JSON__", photos_json)
    rendered = rendered.replace("__FIRST_PHOTO__", first_photo)
    rendered = rendered.replace("__SLIDE_INTERVAL_MS__", str(max(0, int(slide_interval_sec)) * 1000))
    rendered = rendered.replace("__RELOAD_INTERVAL_MS__", str(max(0, int(reload_interval_sec)) * 1000))
    rendered = rendered.replace("__UPDATED_AT__", html.escape(updated_at))
    return rendered


def load_local_photos(source_dir: Path, limit: int = 30) -> list[Path]:
    """Return local image files sorted newest-first by filename."""
    if not source_dir.exists() or not source_dir.is_dir():
        return []
    files = [
        p
        for p in source_dir.iterdir()
        if p.is_file()
        and not p.name.startswith(".")
        and p.suffix.lower() in _IMAGE_EXTENSIONS
    ]
    # Sort newest-first by the YYYYMMDD_HHMMSS[_N] upload stem so same-second
    # burst uploads keep numeric order in CI checkouts (mtime is unreliable there).
    def sort_key(name: str) -> tuple[Any, int]:
        match = _PHOTO_NAME_SORT_RE.match(name.lower())
        if match:
            return (match.group(1), int(match.group(2) or 0))
        return (name, -1)

    files.sort(key=lambda p: sort_key(p.name), reverse=True)
    return files[:limit] if limit > 0 else files


def build_static_site(
    album_url_or_token: str = "",
    output_dir: Path = Path("dist"),
    source_dir: Path | None = None,
    site_path_secret: str = "",
    orientation: str = "portrait",
    fit_mode: str = "cover",
    max_photos: int = 30,
    slide_interval_sec: int = 300,
    reload_interval_sec: int = 3600,
    image_format: str = "jpeg",
    jpeg_quality: int = 85,
    template_path: Path = DEFAULT_TEMPLATE_PATH,
    fetcher: Any = fetch_album_photos,
    downloader: Any = download_bytes,
) -> dict[str, Any]:
    """Fetch local and/or iCloud shared album photos, process for e-ink, and write static site files."""
    secret_subpath = sanitize_site_path(site_path_secret)
    template_text = template_path.read_text(encoding="utf-8")

    photo_sources: list[tuple[str, Any]] = []
    if source_dir is not None:
        for path in load_local_photos(source_dir, limit=max_photos):
            photo_sources.append((path.name, path.read_bytes))

    remaining = max_photos - len(photo_sources) if max_photos > 0 else 0
    if album_url_or_token.strip() and (max_photos <= 0 or remaining > 0):
        remote_limit = remaining if max_photos > 0 else 0
        assets: list[PhotoAsset] = fetcher(album_url_or_token, limit=remote_limit)
        for asset in assets:
            photo_sources.append((asset.guid, lambda u=asset.url: downloader(u)))

    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "robots.txt").write_text(_ROBOTS_TXT, encoding="utf-8")

    if secret_subpath:
        (output_dir / "index.html").write_text(_DECOY_INDEX_HTML, encoding="utf-8")
        site_dir = output_dir / secret_subpath
        site_dir.mkdir(parents=True, exist_ok=True)
    else:
        site_dir = output_dir

    photos_dir = site_dir / "photos"
    photos_dir.mkdir(parents=True, exist_ok=True)

    photo_rel_paths: list[str] = []
    skipped = 0
    deduped = 0
    seen_hashes: set[str] = set()
    output_ext = "png" if (image_format or "jpeg").strip().lower() == "png" else "jpg"
    for photo_id, load_bytes in photo_sources:
        try:
            raw_bytes = load_bytes()
        except Exception as exc:  # noqa: BLE001 - skip individual download failures
            skipped += 1
            print(f"[WARN] 跳过照片 {photo_id}（下载失败）: {exc}", file=sys.stderr)
            continue

        digest = hashlib.sha256(raw_bytes).hexdigest()
        if digest in seen_hashes:
            deduped += 1
            print(f"[INFO] 跳过重复照片 {photo_id}", file=sys.stderr)
            continue
        seen_hashes.add(digest)

        try:
            processed_png = process_photo_bytes(
                raw_bytes,
                orientation=orientation,
                fit_mode=fit_mode,
                image_format=image_format,
                jpeg_quality=jpeg_quality,
            )
        except Exception as exc:  # noqa: BLE001 - skip individual corrupt/failed photos
            skipped += 1
            print(f"[WARN] 跳过照片 {photo_id}: {exc}", file=sys.stderr)
            continue

        filename = f"{len(photo_rel_paths) + 1:03d}.{output_ext}"
        (photos_dir / filename).write_bytes(processed_png)
        photo_rel_paths.append(f"photos/{filename}")

    updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    index_html = render_index_html(
        template_text=template_text,
        photo_rel_paths=photo_rel_paths,
        slide_interval_sec=slide_interval_sec,
        reload_interval_sec=reload_interval_sec,
        updated_at=updated_at,
    )
    (site_dir / "index.html").write_text(index_html, encoding="utf-8")

    return {
        "site_dir": site_dir,
        "photo_count": len(photo_rel_paths),
        "skipped_count": skipped,
        "dedup_count": deduped,
        "subpath": secret_subpath,
    }


def _env_int(name: str, default: int) -> int:
    val = os.environ.get(name, "").strip()
    return int(val) if val else default


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="将本地/手机上传目录或 iCloud 共享相簿转换为适配 Kindle PW3 的静态相册网页"
    )
    parser.add_argument(
        "--album",
        default=os.environ.get("ICLOUD_ALBUM_URL", ""),
        help="iCloud 共享相簿公开链接或 Token（可选，默认读取环境变量 ICLOUD_ALBUM_URL）",
    )
    parser.add_argument(
        "--source-dir",
        default=os.environ.get("SOURCE_PHOTOS_DIR", str(DEFAULT_SOURCE_DIR)),
        help="本地/快捷指令上传的原图目录（默认: source_photos）",
    )
    parser.add_argument(
        "--output",
        default=os.environ.get("OUTPUT_DIR", "dist"),
        help="静态站点输出目录（默认: dist）",
    )
    parser.add_argument(
        "--secret-path",
        default=os.environ.get("SITE_PATH_SECRET", ""),
        help="隐藏访问子路径（可选，默认读取环境变量 SITE_PATH_SECRET）",
    )
    parser.add_argument(
        "--orientation",
        choices=("portrait", "landscape"),
        default=(os.environ.get("ORIENTATION") or "portrait").strip().lower(),
        help="屏幕方向：portrait (1072x1448) 或 landscape (1448x1072)",
    )
    parser.add_argument(
        "--fit-mode",
        choices=("cover", "contain"),
        default=(os.environ.get("FIT_MODE") or "cover").strip().lower(),
        help="裁切模式：cover (铺满居中裁切) 或 contain (完整留白)",
    )
    parser.add_argument(
        "--max-photos",
        type=int,
        default=_env_int("MAX_PHOTOS", 30),
        help="最多同步照片张数（默认: 30）",
    )
    parser.add_argument(
        "--slide-interval",
        type=int,
        default=_env_int("SLIDE_INTERVAL_SEC", 300),
        help="自动切换间隔秒数（默认: 300 秒）",
    )
    parser.add_argument(
        "--reload-interval",
        type=int,
        default=_env_int("RELOAD_INTERVAL_SEC", 3600),
        help="整页刷新检查新照片间隔秒数（默认: 3600 秒）",
    )
    parser.add_argument(
        "--image-format",
        choices=("jpeg", "png"),
        default=(os.environ.get("IMAGE_FORMAT") or "jpeg").strip().lower(),
        help="输出图片格式：jpeg（默认，体积小）或 png（原无损方案，可退回）",
    )
    parser.add_argument(
        "--jpeg-quality",
        type=int,
        default=_env_int("JPEG_QUALITY", 85),
        help="JPEG 质量 1-100（默认: 85，仅 image-format=jpeg 时生效）",
    )

    args = parser.parse_args(argv)
    source_path = Path(args.source_dir) if args.source_dir.strip() else None
    if not args.album.strip() and (source_path is None or not source_path.exists()):
        print(
            "[ERROR] 请提供 --source-dir 照片目录或通过 --album / ICLOUD_ALBUM_URL 提供 iCloud 共享相簿链接",
            file=sys.stderr,
        )
        return 2

    result = build_static_site(
        album_url_or_token=args.album,
        output_dir=Path(args.output),
        source_dir=source_path,
        site_path_secret=args.secret_path,
        orientation=args.orientation,
        fit_mode=args.fit_mode,
        max_photos=args.max_photos,
        slide_interval_sec=args.slide_interval,
        reload_interval_sec=args.reload_interval,
        image_format=args.image_format,
        jpeg_quality=args.jpeg_quality,
    )
    print(
        f"构建完成: 输出目录={result['site_dir']}, 成功图片={result['photo_count']}, "
        f"重复跳过={result['dedup_count']}, 失败跳过={result['skipped_count']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
