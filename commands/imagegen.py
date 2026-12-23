"""Generate an image through a configurable provider."""
from __future__ import annotations

import os
from urllib.parse import quote
import httpx
from fbchat_v2 import BotContext, MessengerBot
from . import CommandRegistrar

MAX_IMAGE_BYTES = 8 * 1024 * 1024


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "imagegen", aliases=("imggen", "wgen", "توليد"),
        admin_only=False, category="ذكاء اصطناعي",
        description="توليد صورة من وصف نصي",
        usage="imagegen <وصف الصورة>",
    )
    async def on_imagegen(ctx: BotContext) -> None:
        prompt = ctx.raw_args.strip()
        if not prompt:
            await ctx.reply(f"🎨 الاستخدام: {commands.prefix}imagegen <وصف الصورة>")
            return
        if len(prompt) > 700:
            await ctx.reply("الوصف طويل جداً؛ اختصره إلى 700 حرف.")
            return
        if any(term in prompt.casefold() for term in (
            "explicit nude", "fully nude", "porn", "hentai", "sexual act",
            "عاري تماماً", "إباحي", "ممارسة جنسية", "محتوى جنسي صريح",
        )):
            await ctx.reply("لا أستطيع إنشاء صور ذات محتوى جنسي صريح.")
            return
        custom_url = os.environ.get("IMAGEGEN_API_URL", "").strip()
        if custom_url:
            url = custom_url.replace("{prompt}", quote(prompt, safe=""))
        else:
            url = f"https://image.pollinations.ai/prompt/{quote(prompt, safe='')}?width=1024&height=1024&nologo=true"
        try:
            async with httpx.AsyncClient(timeout=90, follow_redirects=True) as client:
                response = await client.get(
                    url, headers={"Accept": "image/png,image/jpeg,image/webp"}
                )
                response.raise_for_status()
                content_type = response.headers.get("content-type", "").split(";")[0].lower()
                data = response.content
            if not content_type.startswith("image/") or not data or len(data) > MAX_IMAGE_BYTES:
                raise ValueError("المزود لم يُرجع صورة صالحة أو تجاوز الحجم المسموح.")
            await ctx.send_file(
                data, filename="lucifer-generated.png",
                mime_type=content_type, caption=f"🎨 Lucifer AI\n{prompt[:250]}",
            )
        except Exception as error:
            await ctx.reply(f"❌ تعذر توليد الصورة: {type(error).__name__}. تحقق من مزود الصور.")
