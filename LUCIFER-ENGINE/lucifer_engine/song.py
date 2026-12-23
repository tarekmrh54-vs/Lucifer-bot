"""YouTube song resolution helpers.

Ported from the old ZAO ``song.js`` (v7): YouTube search scraping plus a
fallback chain of third-party download APIs (nixhost -> apis-store ->
nixhost retry). All HTTP is injected so the logic is testable offline.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Awaitable, Callable

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
APIX_CONFIG_URL = "https://raw.githubusercontent.com/aryannix/stuffs/master/raw/apis.json"
DEFAULT_APIS_STORE_BASE = "https://www.apis-store.my.id/aryan"

GetJson = Callable[[str, dict], Awaitable[dict]]
GetText = Callable[[str, dict], Awaitable[str]]

_config_cache: dict = {"data": None, "ts": 0.0}


def parse_duration_seconds(value: object) -> int:
    parts = str(value or "").split(":")
    try:
        numbers = [int(part) for part in parts if part != ""]
    except ValueError:
        return 0
    if not numbers:
        return 0
    total = 0
    for number in numbers:
        total = total * 60 + number
    return total


def extract_video_id(url: object) -> str | None:
    match = re.search(
        r"(?:v=|youtu\.be/|shorts/|embed/)([A-Za-z0-9_-]{11})", str(url or "")
    )
    return match.group(1) if match else None


def extract_initial_data(html: str) -> dict:
    match = re.search(r'ytInitialData"\]?\s*=\s*', html)
    if not match:
        match = re.search(r"ytInitialData\s*=\s*", html)
    if not match:
        raise ValueError("لم يُعثر على نتائج البحث")
    start = html.find("{", match.end())
    if start < 0:
        raise ValueError("استجابة بحث يوتيوب غير صالحة")
    depth = 0
    in_string = False
    escaped = False
    for position in range(start, len(html)):
        ch = html[position]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return json.loads(html[start : position + 1])
    raise ValueError("بيانات بحث يوتيوب غير مكتملة")


def find_video_renderer(value: object) -> dict | None:
    if not isinstance(value, dict):
        return None
    renderer = value.get("videoRenderer")
    if isinstance(renderer, dict) and renderer.get("videoId"):
        return renderer
    for child in value.values():
        found = find_video_renderer(child)
        if found is not None:
            return found
    return None


async def _load_api_config(get_json: GetJson) -> dict:
    now = time.time()
    cached = _config_cache.get("data")
    if cached and now - float(_config_cache.get("ts") or 0) < 30 * 60:
        return cached
    data = await get_json(APIX_CONFIG_URL, {})
    if not isinstance(data, dict) or not data:
        raise RuntimeError("config empty")
    _config_cache["data"] = data
    _config_cache["ts"] = now
    return data


async def _nixhost(video_url: str, get_json: GetJson) -> dict:
    data = await get_json(
        "https://api.nixhost.top/aryan/ytdl",
        {"url": video_url, "type": "audio"},
    )
    if not isinstance(data, dict) or not data.get("status") or not data.get("downloadUrl"):
        raise RuntimeError("nixhost: no downloadUrl")
    return {"url": data["downloadUrl"], "title": data.get("title")}


async def _apis_store(video_url: str, get_json: GetJson) -> dict:
    try:
        cfg = await _load_api_config(get_json)
        base = cfg.get("api") or cfg.get("baby") or DEFAULT_APIS_STORE_BASE
    except Exception:
        base = DEFAULT_APIS_STORE_BASE
    data = await get_json(
        f"{str(base).rstrip('/')}/ytdl", {"url": video_url, "type": "audio"}
    )
    if not isinstance(data, dict) or not data.get("status") or not data.get("downloadUrl"):
        raise RuntimeError("apis-store: no downloadUrl")
    return {"url": data["downloadUrl"], "title": data.get("title")}


async def resolve_download_url(video_url: str, *, get_json: GetJson) -> dict:
    """Try nixhost, then apis-store, then nixhost once more."""
    errors: list[str] = []
    for attempt in (_nixhost, _apis_store, _nixhost):
        try:
            return await attempt(video_url, get_json)
        except Exception as error:
            errors.append(str(error))
    raise RuntimeError("all download methods failed: " + "; ".join(errors[-1:]))


async def search_youtube(query: str, *, get_text: GetText) -> dict:
    """Search YouTube and return {url, title, seconds} of the first result."""
    last_error: Exception | None = None
    for _attempt in range(3):
        try:
            html = await get_text(
                "https://www.youtube.com/results", {"search_query": query}
            )
            renderer = find_video_renderer(extract_initial_data(str(html or "")))
            if renderer is None:
                raise ValueError("لم يُعثر على النتيجة")
            title_data = renderer.get("title") or {}
            title = "".join(
                str(run.get("text") or "") for run in (title_data.get("runs") or [])
            ) or str(title_data.get("simpleText") or query)
            return {
                "url": f"https://www.youtube.com/watch?v={renderer['videoId']}",
                "title": title,
                "seconds": parse_duration_seconds(
                    (renderer.get("lengthText") or {}).get("simpleText")
                ),
            }
        except Exception as error:
            last_error = error
    raise last_error or ValueError("لم يُعثر على النتيجة")
