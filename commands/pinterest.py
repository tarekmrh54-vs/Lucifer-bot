"""Search Pinterest images and send a bounded image result."""
from __future__ import annotations

import re
from urllib.parse import quote
import httpx
from fbchat_v2 import BotContext, MessengerBot
from . import CommandRegistrar

MAX_IMAGE_BYTES = 8 * 1024 * 1024
DEFAULT_API = "https://betadash-api-swordslush-production.up.railway.app/pinterest"


def _image_url(value: object) -> str:
    url = str(value or "").strip()
    if not url.startswith("https://"):
        return ""
    if not re.search(r"\.(?:jpe?g|png|webp)(?:\?|$)", url, re.I):
        return ""
    return url


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "pinterest", aliases=("pin", "pint", "صور"),
        admin_only=False, category="ميديا",
        description="البحث عن صورة وإرسالها",
        usage="pin <كلمات البحث>",
    )
    async def on_pinterest(ctx: BotContext) -> None:
        query = ctx.raw_args.strip()
        if not query:
            await ctx.reply(f"🖼️ الاستخدام: {commands.prefix}pin <كلمات البحث>")
            return
        api_url = __import__("os").environ.get("PINTEREST_API_URL", DEFAULT_API).strip()
        try:
            async with httpx.AsyncClient(timeout=18, follow_redirects=True) as client:
                response = await client.get(api_url, params={"search": query, "count": 8})
                response.raise_for_status()
                payload = response.json()
                items = (payload.get("data") if isinstance(payload, dict) else None) or []
                urls = []
                for item in items:
                    url = _image_url(item.get("url") if isinstance(item, dict) else item)
                    if url and url not in urls:
                        urls.append(url)
                if not urls:
                    await ctx.reply("لم أعثر على صور قابلة للإرسال لهذه الكلمات.")
                    return
                image_response = await client.get(urls[0])
                image_response.raise_for_status()
                content_type = image_response.headers.get("content-type", "").split(";")[0].lower()
                data = image_response.content
                if not content_type.startswith("image/") or not data or len(data) > MAX_IMAGE_BYTES:
                    raise ValueError("استجابة الصورة غير صالحة أو حجمها كبير.")
            await ctx.send_file(
                data, filename="lucifer-image.jpg",
                mime_type=content_type, caption=f"🖼️ نتيجة بحث: {query[:120]}",
            )
        except Exception as error:
            await ctx.reply(f"❌ تعذر جلب الصورة: {type(error).__name__}")


