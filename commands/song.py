"""song - download a song from YouTube and send it as audio."""

from __future__ import annotations

import asyncio
import os
import re
import time
from pathlib import Path

import httpx
from fbchat_v2 import BotContext, MessengerBot

from lucifer_engine.song import (
    BROWSER_UA,
    extract_video_id,
    resolve_download_url,
    search_youtube,
)

from . import CommandRegistrar

MAX_BYTES = 25 * 1024 * 1024
MAX_DURATION_SEC = 20 * 60
CACHE_DIR = Path(os.environ.get("DATA_DIR", "data")) / "song-cache"


async def _get_json(url: str, params: dict) -> dict:
    async with httpx.AsyncClient(
        timeout=30, headers={"User-Agent": BROWSER_UA}, follow_redirects=True
    ) as client:
        response = await client.get(url, params=params or None)
        response.raise_for_status()
        return response.json()


async def _get_text(url: str, params: dict) -> str:
    async with httpx.AsyncClient(
        timeout=15,
        headers={"User-Agent": BROWSER_UA, "Accept-Language": "en-US,en;q=0.9"},
        follow_redirects=True,
    ) as client:
        response = await client.get(url, params=params or None)
        response.raise_for_status()
        return response.text


async def _download(url: str, out_path: Path) -> None:
    total = 0
    async with httpx.AsyncClient(
        timeout=180, headers={"User-Agent": BROWSER_UA}, follow_redirects=True
    ) as client:
        async with client.stream("GET", url) as response:
            response.raise_for_status()
            declared = int(response.headers.get("content-length") or 0)
            if declared and declared > MAX_BYTES:
                raise ValueError("file too large")
            with out_path.open("wb") as handle:
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise ValueError("file too large")
                    handle.write(chunk)


def _friendly(message: str) -> str:
    if "file too large" in message:
        return "❌ الملف كبير جداً. جرب أغنية أقصر."
    if "download timeout" in message or "timed out" in message.lower():
        return "❌ استغرق التحميل وقتاً طويلاً. جرب مرة أخرى."
    if "طويلة جداً" in message or "لم يُعثر" in message:
        return f"❌ {message}"
    if re.search(r"sign[- ]?in|login|age|confirm", message, re.I):
        return "❌ الفيديو يتطلب تسجيل دخول أو محجوب بالعمر."
    if re.search(r"unavailable|private|removed", message, re.I):
        return "❌ الفيديو غير متاح."
    if "all download methods failed" in message:
        return "❌ فشلت جميع خدمات التحميل. جرب لاحقاً أو جرب أغنية أخرى."
    return f"❌ خطأ: {message[:120]}"


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "song",
        aliases=("music", "play", "أغنية", "اغنية"),
        admin_only=False,
        category="ميديا",
        description="تحميل أغنية من يوتيوب",
        usage="song [اسم الأغنية أو رابط يوتيوب]",
    )
    async def on_song(ctx: BotContext) -> None:
        query = ctx.raw_args.strip()
        if not query:
            await ctx.reply(
                f"🎵 أرسل اسم الأغنية أو رابط يوتيوب.\nمثال: {commands.prefix}song faded alan walker"
            )
            return

        try:
            await ctx.react("⏳")
        except Exception:
            pass
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        out_path = CACHE_DIR / f"song_{int(time.time() * 1000)}.mp3"
        try:
            video_url = query
            title = query
            seconds = 0
            if not re.search(r"youtu(be\.com|\.be)/", query, re.I):
                found = await search_youtube(query, get_text=_get_text)
                video_url = found["url"]
                title = found["title"]
                seconds = int(found["seconds"])
            else:
                video_id = extract_video_id(query)
                if video_id:
                    video_url = f"https://www.youtube.com/watch?v={video_id}"

            if seconds and seconds > MAX_DURATION_SEC:
                raise ValueError("الأغنية طويلة جداً (أكثر من 20 دقيقة)")

            await ctx.reply(f"🔍 جاري تحميل: {title}")
            info = await resolve_download_url(video_url, get_json=_get_json)
            if info.get("title"):
                title = str(info["title"])
            await _download(str(info["url"]), out_path)

            size = out_path.stat().st_size if out_path.exists() else 0
            if size < 8000:
                raise ValueError("الملف الصوتي فارغ أو تالف")
            if size > MAX_BYTES:
                raise ValueError("file too large")

            data = out_path.read_bytes()
            try:
                await ctx.react("✅")
            except Exception:
                pass
            caption = f"🎵 {title}\n🔗 {video_url}"
            if ctx.event.e2ee:
                await ctx.send_audio(data, mime_type="audio/mpeg", caption=caption)
            else:
                await ctx.send_file(
                    data,
                    filename="song.mp3",
                    mime_type="audio/mpeg",
                    caption=caption,
                )
        except Exception as error:
            try:
                await ctx.react("❌")
            except Exception:
                pass
            await ctx.reply(_friendly(str(error)))
        finally:
            try:
                out_path.unlink(missing_ok=True)
            except OSError:
                pass
