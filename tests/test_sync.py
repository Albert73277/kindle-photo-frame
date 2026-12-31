"""Unit tests for iCloud shared album fetching, e-ink processing, and static site generation."""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
from email.message import Message
from io import BytesIO
from pathlib import Path

from PIL import Image

from icloud_client import PhotoAsset, fetch_album_photos, parse_album_token
from image_processor import KINDLE_PW3_LANDSCAPE, KINDLE_PW3_PORTRAIT, process_photo_bytes
from sync_album import build_static_site, load_local_photos, sanitize_site_path


class _FakeResponse:
    def __init__(self, status: int, body: bytes, headers: dict[str, str] | None = None):
        self.status = status
        self._body = body
        self.headers = headers or {}

    def getcode(self) -> int:
        return self.status

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


def _make_test_jpeg(width: int, height: int, color: tuple[int, int, int] = (200, 120, 40), exif_orientation: int | None = None) -> bytes:
    img = Image.new("RGB", (width, height), color)
    exif = Image.Exif()
    if exif_orientation is not None:
        exif[274] = exif_orientation  # 274 = Orientation tag
    buf = BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes() if exif_orientation is not None else b"")
    return buf.getvalue()


class TestICloudClient(unittest.TestCase):
    def test_parse_album_token_variants(self) -> None:
        self.assertEqual(
            parse_album_token("https://www.icloud.com/sharedalbum/#B0z5qAGN1Jk9xYz"),
            "B0z5qAGN1Jk9xYz",
        )
        self.assertEqual(
            parse_album_token("https://www.icloud.com/sharedalbum/zh-cn/#B0z5qAGN1Jk9xYz;12345"),
            "B0z5qAGN1Jk9xYz",
        )
        self.assertEqual(parse_album_token("B0z5qAGN1Jk9xYz"), "B0z5qAGN1Jk9xYz")
        with self.assertRaises(ValueError):
            parse_album_token("   ")
        with self.assertRaises(ValueError):
            parse_album_token("https://www.icloud.com/sharedalbum/#bad!")

    def test_fetch_handles_330_redirect_and_skips_video(self) -> None:
        calls: list[str] = []

        def fake_opener(req, timeout=20):
            calls.append(req.full_url)
            if req.full_url.startswith("https://p23-sharedstreams.icloud.com/"):
                hdrs = Message()
                hdrs["X-Apple-MMe-Host"] = "p140-sharedstreams.icloud.com"
                raise urllib.error.HTTPError(
                    req.full_url,
                    330,
                    "Redirect",
                    hdrs,
                    BytesIO(b"{}"),
                )
            if req.full_url.endswith("/sharedstreams/webstream"):
                payload = {
                    "photos": [
                        {
                            "photoGuid": "older-photo",
                            "dateCreated": "2026-01-01T10:00:00Z",
                            "derivatives": {
                                "1080": {"checksum": "chk_old", "width": 1000, "height": 1500},
                            },
                        },
                        {
                            "photoGuid": "newer-photo",
                            "dateCreated": "2026-06-01T10:00:00Z",
                            "derivatives": {
                                "720": {"checksum": "chk_small", "width": 720, "height": 960},
                                "2048": {"checksum": "chk_big", "width": 1536, "height": 2048},
                                "720p": {"checksum": "chk_vid", "width": 720, "height": 1280},
                            },
                        },
                        {
                            "photoGuid": "video-only",
                            "mediaAssetType": "video",
                            "dateCreated": "2026-07-01T10:00:00Z",
                            "derivatives": {
                                "720p": {"checksum": "chk_mov", "width": 720, "height": 1280},
                            },
                        },
                    ]
                }
                return _FakeResponse(200, json.dumps(payload).encode("utf-8"))
            if req.full_url.endswith("/sharedstreams/webasseturls"):
                body = json.loads(req.data.decode("utf-8"))
                self.assertEqual(body["photoGuids"], ["newer-photo", "older-photo"])
                payload = {
                    "items": {
                        "chk_big": {
                            "url_location": "cvws.icloud-content.com",
                            "url_path": "/B/chk_big/img.JPG?o=1",
                        },
                        "chk_old": {
                            "url_location": "cvws.icloud-content.com",
                            "url_path": "/B/chk_old/old.JPG?o=1",
                        },
                    }
                }
                return _FakeResponse(200, json.dumps(payload).encode("utf-8"))
            raise AssertionError(f"Unexpected URL: {req.full_url}")

        assets = fetch_album_photos("https://www.icloud.com/sharedalbum/#B0z5qAGN1Jk9xYz", opener=fake_opener)
        self.assertEqual(len(assets), 2)
        self.assertEqual(assets[0].guid, "newer-photo")
        self.assertEqual(assets[0].url, "https://cvws.icloud-content.com/B/chk_big/img.JPG?o=1")
        self.assertEqual(assets[1].guid, "older-photo")
        self.assertIn("https://p140-sharedstreams.icloud.com/B0z5qAGN1Jk9xYz/sharedstreams/webstream", calls)


class TestImageProcessor(unittest.TestCase):
    def test_portrait_cover_and_16_gray_palette(self) -> None:
        raw = _make_test_jpeg(2400, 1600, color=(120, 180, 90))
        png_bytes = process_photo_bytes(raw, orientation="portrait", fit_mode="cover", image_format="png")
        with Image.open(BytesIO(png_bytes)) as out_img:
            self.assertEqual(out_img.size, KINDLE_PW3_PORTRAIT)
            self.assertEqual(out_img.mode, "L")
            pixels = out_img.get_flattened_data() if hasattr(out_img, "get_flattened_data") else out_img.getdata()
            unique_values = set(pixels)
            self.assertTrue(all(v % 17 == 0 for v in unique_values))

        jpeg_bytes = process_photo_bytes(raw, orientation="portrait", fit_mode="cover")
        with Image.open(BytesIO(jpeg_bytes)) as out_img:
            self.assertEqual(out_img.format, "JPEG")
            self.assertEqual(out_img.size, KINDLE_PW3_PORTRAIT)
            self.assertEqual(out_img.mode, "L")

    def test_landscape_contain_and_exif_transpose(self) -> None:
        # 1000x2000 image with EXIF Orientation=6 (90 deg CW -> becomes 2000x1000)
        raw = _make_test_jpeg(1000, 2000, color=(60, 60, 60), exif_orientation=6)
        out_bytes = process_photo_bytes(raw, orientation="landscape", fit_mode="contain")
        with Image.open(BytesIO(out_bytes)) as out_img:
            self.assertEqual(out_img.size, KINDLE_PW3_LANDSCAPE)
            self.assertEqual(out_img.mode, "L")


class TestSyncAlbum(unittest.TestCase):
    def test_sanitize_site_path_blocks_traversal(self) -> None:
        self.assertEqual(sanitize_site_path(""), "")
        self.assertEqual(sanitize_site_path("/my-secret_123/"), "my-secret_123")
        with self.assertRaises(ValueError):
            sanitize_site_path("../escape")
        with self.assertRaises(ValueError):
            sanitize_site_path("a/b")

    def test_build_static_site_with_secret_path_and_skip_corrupt(self) -> None:
        good_jpg = _make_test_jpeg(1200, 1600, color=(150, 100, 80))
        fake_assets = [
            PhotoAsset(guid="good-1", url="https://example.com/1.jpg"),
            PhotoAsset(guid="bad-2", url="https://example.com/bad.jpg"),
        ]

        def fake_fetcher(album, limit=30):
            return fake_assets

        def fake_downloader(url):
            if "bad.jpg" in url:
                raise RuntimeError("network error")
            return good_jpg

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "dist"
            result = build_static_site(
                album_url_or_token="B0z5qAGN1Jk9xYz",
                output_dir=out_dir,
                site_path_secret="secret-album-99",
                orientation="portrait",
                fit_mode="cover",
                fetcher=fake_fetcher,
                downloader=fake_downloader,
            )

            self.assertEqual(result["photo_count"], 1)
            self.assertEqual(result["skipped_count"], 1)
            self.assertTrue((out_dir / "robots.txt").exists())
            self.assertTrue((out_dir / "index.html").exists())
            self.assertNotIn("001.jpg", (out_dir / "index.html").read_text(encoding="utf-8"))

            secret_dir = out_dir / "secret-album-99"
            self.assertTrue((secret_dir / "photos" / "001.jpg").exists())
            page_html = (secret_dir / "index.html").read_text(encoding="utf-8")
            self.assertIn('["photos/001.jpg"]', page_html)
            self.assertIn('src="photos/001.jpg"', page_html)
            self.assertIn('id="nextBtn"', page_html)
            self.assertIn('preloadNext', page_html)
            self.assertIn('no-cache, no-store, must-revalidate', page_html)
            # Ensure ES5 compatibility (no let/const/=>)
            script_part = page_html.split("<script", 1)[1]
            self.assertNotIn("const ", script_part)
            self.assertNotIn("let ", script_part)
            self.assertNotIn("=>", script_part)

    def test_build_from_source_dir_sorts_newest_first(self) -> None:
        older_jpg = _make_test_jpeg(1000, 1400, color=(30, 30, 30))
        newer_jpg = _make_test_jpeg(1000, 1400, color=(230, 230, 230))

        with tempfile.TemporaryDirectory() as tmp:
            src_dir = Path(tmp) / "source_photos"
            src_dir.mkdir()
            (src_dir / ".gitkeep").write_text("", encoding="utf-8")
            (src_dir / "notes.txt").write_text("ignore", encoding="utf-8")
            (src_dir / "20261201_100000_1.jpg").write_bytes(older_jpg)
            (src_dir / "20261207_183000_1.jpg").write_bytes(newer_jpg)

            loaded = load_local_photos(src_dir, limit=10)
            self.assertEqual([p.name for p in loaded], ["20261207_183000_1.jpg", "20261201_100000_1.jpg"])

            out_dir = Path(tmp) / "dist"
            result = build_static_site(
                album_url_or_token="",
                output_dir=out_dir,
                source_dir=src_dir,
                site_path_secret="frame01",
                max_photos=1,
            )
            self.assertEqual(result["photo_count"], 1)
            out_photo = out_dir / "frame01" / "photos" / "001.jpg"
            self.assertTrue(out_photo.exists())
            with Image.open(out_photo) as img:
                pixels = list(img.get_flattened_data() if hasattr(img, "get_flattened_data") else img.getdata())
                # Newer image is bright (230) so average luminance should be > 180.
                self.assertGreater(sum(pixels) / len(pixels), 180)


if __name__ == "__main__":
    unittest.main(verbosity=2)
