"""Client for fetching photo metadata and download URLs from Apple iCloud Shared Albums."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

DEFAULT_SHAREDSTREAMS_HOST = "p23-sharedstreams.icloud.com"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_VIDEO_EXTENSIONS = (".mp4", ".mov", ".m4v")


@dataclass(frozen=True)
class PhotoAsset:
    """Represents a single photo resolved from an iCloud shared album."""

    guid: str
    url: str
    created_at: str = ""
    caption: str = ""


def parse_album_token(album_url_or_token: str) -> str:
    """Extract the shared album token from an iCloud share URL or validate a bare token."""
    raw = (album_url_or_token or "").strip()
    if not raw:
        raise ValueError("iCloud 共享相簿链接或 Token 不能为空")

    if "://" in raw or "icloud.com" in raw.lower():
        if "://" not in raw:
            raw = "https://" + raw
        parsed = urlparse(raw)
        fragment = parsed.fragment.strip()
        if ";" in fragment:
            fragment = fragment.split(";", 1)[0].strip()
        if "?" in fragment:
            fragment = fragment.split("?", 1)[0].strip()
        token = fragment.strip("/")
    else:
        token = raw.lstrip("#").split(";", 1)[0].strip()

    if not _TOKEN_PATTERN.match(token):
        raise ValueError(f"无法识别有效的 iCloud 共享相簿 Token: {album_url_or_token!r}")
    return token


def _post_json(
    url: str,
    payload: dict[str, Any],
    timeout: int = 20,
    opener: Any = urllib.request.urlopen,
) -> tuple[int, dict[str, str], dict[str, Any]]:
    """Send a JSON POST request and return (status, lowercased_headers, parsed_json)."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": DEFAULT_USER_AGENT,
            "Origin": "https://www.icloud.com",
            "Referer": "https://www.icloud.com/",
        },
    )
    try:
        with opener(req, timeout=timeout) as resp:
            status = getattr(resp, "status", resp.getcode())
            headers = {k.lower(): v for k, v in resp.headers.items()}
            body_bytes = resp.read()
    except urllib.error.HTTPError as err:
        status = err.code
        headers = {k.lower(): v for k, v in (err.headers.items() if err.headers else [])}
        body_bytes = err.read() if err.fp else b""
        if status != 330:
            detail = body_bytes.decode("utf-8", errors="replace")[:300]
            raise RuntimeError(f"iCloud 接口请求失败 (HTTP {status}): {detail}") from err

    body_text = body_bytes.decode("utf-8", errors="replace").strip()
    parsed = json.loads(body_text) if body_text else {}
    return status, headers, parsed


def _extract_redirect_host(headers: dict[str, str], body: dict[str, Any]) -> str | None:
    """Extract X-Apple-MMe-Host from HTTP 330 headers or JSON payload."""
    host = headers.get("x-apple-mme-host")
    if host:
        return host.strip()
    for key in ("X-Apple-MMe-Host", "x-apple-mme-host"):
        val = body.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _request_with_partition_redirect(
    token: str,
    endpoint: str,
    payload: dict[str, Any],
    host: str = DEFAULT_SHAREDSTREAMS_HOST,
    timeout: int = 20,
    max_redirects: int = 3,
    opener: Any = urllib.request.urlopen,
) -> tuple[str, dict[str, Any]]:
    """POST to an iCloud sharedstreams endpoint, following HTTP 330 partition redirects."""
    current_host = host
    for _ in range(max_redirects + 1):
        url = f"https://{current_host}/{token}/sharedstreams/{endpoint}"
        status, headers, body = _post_json(url, payload, timeout=timeout, opener=opener)
        if status == 330:
            next_host = _extract_redirect_host(headers, body)
            if not next_host or next_host == current_host:
                raise RuntimeError("iCloud 返回 HTTP 330 但未提供有效的 X-Apple-MMe-Host")
            current_host = next_host
            continue
        return current_host, body
    raise RuntimeError("iCloud 节点重定向次数过多")


def _select_best_derivative(photo: dict[str, Any]) -> dict[str, Any] | None:
    """Pick the highest-resolution still-image derivative from a photo entry."""
    if photo.get("mediaAssetType") == "video":
        return None
    derivatives = photo.get("derivatives")
    if not isinstance(derivatives, dict) or not derivatives:
        return None

    best_item: dict[str, Any] | None = None
    best_score = -1
    for key, item in derivatives.items():
        if not isinstance(item, dict) or not item.get("checksum"):
            continue
        # Skip video stream derivatives (typically labeled like '720p', '360p').
        if str(key).lower().endswith("p") and str(key)[:-1].isdigit():
            continue
        width = int(item.get("width") or 0)
        height = int(item.get("height") or 0)
        file_size = int(item.get("fileSize") or 0)
        score = width * height if (width > 0 and height > 0) else file_size
        if score > best_score:
            best_score = score
            best_item = item
    return best_item


def fetch_album_photos(
    album_url_or_token: str,
    limit: int = 30,
    timeout: int = 20,
    opener: Any = urllib.request.urlopen,
) -> list[PhotoAsset]:
    """Fetch resolved photo asset URLs from a public iCloud shared album."""
    token = parse_album_token(album_url_or_token)
    host, stream_data = _request_with_partition_redirect(
        token=token,
        endpoint="webstream",
        payload={"streamCtag": None},
        timeout=timeout,
        opener=opener,
    )

    raw_photos = stream_data.get("photos") or []
    candidates: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for photo in raw_photos:
        if not isinstance(photo, dict) or not photo.get("photoGuid"):
            continue
        derivative = _select_best_derivative(photo)
        if derivative is not None:
            candidates.append((photo, derivative))

    # Newest photos first so the frame prioritizes recent additions.
    candidates.sort(
        key=lambda pair: str(pair[0].get("dateCreated") or pair[0].get("batchDateCreated") or ""),
        reverse=True,
    )
    if limit > 0:
        candidates = candidates[:limit]

    if not candidates:
        return []

    guids = [photo["photoGuid"] for photo, _ in candidates]
    _, asset_data = _request_with_partition_redirect(
        token=token,
        endpoint="webasseturls",
        payload={"photoGuids": guids},
        host=host,
        timeout=timeout,
        opener=opener,
    )

    items = asset_data.get("items") or {}
    locations = asset_data.get("locations") or {}

    resolved: list[PhotoAsset] = []
    for photo, derivative in candidates:
        checksum = derivative.get("checksum")
        item_info = items.get(checksum)
        if not isinstance(item_info, dict):
            continue

        url_location = item_info.get("url_location")
        url_path = item_info.get("url_path")
        if not url_location or not url_path:
            continue

        # Some responses map url_location through the locations dict; otherwise it's a hostname.
        loc_meta = locations.get(url_location)
        if isinstance(loc_meta, dict) and loc_meta.get("hosts"):
            scheme = loc_meta.get("scheme") or "https"
            hostname = loc_meta["hosts"][0]
        else:
            scheme = "https"
            hostname = url_location

        path_without_query = url_path.split("?", 1)[0].lower()
        if path_without_query.endswith(_VIDEO_EXTENSIONS):
            continue

        full_url = f"{scheme}://{hostname}{url_path}"
        resolved.append(
            PhotoAsset(
                guid=str(photo["photoGuid"]),
                url=full_url,
                created_at=str(photo.get("dateCreated") or ""),
                caption=str(photo.get("caption") or ""),
            )
        )

    return resolved


def download_bytes(url: str, timeout: int = 30, opener: Any = urllib.request.urlopen) -> bytes:
    """Download binary content from a URL."""
    req = urllib.request.Request(
        url,
        method="GET",
        headers={"User-Agent": DEFAULT_USER_AGENT},
    )
    with opener(req, timeout=timeout) as resp:
        return resp.read()
