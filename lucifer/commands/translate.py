"""Translate short text using MyMemory's public translation endpoint."""
from __future__ import annotations

import httpx
from fbchat_v2 import BotContext, MessengerBot
from . import CommandRegistrar

LANGS = {"ar", "en", "fr", "es", "de", "tr", "it", "pt", "ru", "ja", "zh", "ko"}


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "translate", aliases=("trans", "ترجم", "ترجمة"),
        admin_only=False, category="أدوات",
        description="ترجمة نص قصير",
        usage="translate <النص> -> <language>",
    )
    async def on_translate(ctx: BotContext) -> None:
        raw = ctx.raw_args.strip()
        if "->" in raw:
            source, target = raw.rsplit("->", 1)
            source, target = source.strip(), target.strip().lower()
        else:
            source, target = raw, "ar"
        if not source:
            await ctx.reply(f"الاستخدام: {commands.prefix}translate hello -> ar")
            return
        if target not in LANGS or len(source) > 450:
            await ctx.reply("لغة غير مدعومة أو النص أطول من 450 حرفاً.")
            return
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.get(
                    "https://api.mymemory.translated.net/get",
                    params={"q": source, "langpair": f"autodetect|{target}"},
                )
                response.raise_for_status()
                translated = response.json().get("responseData", {}).get("translatedText")
            if not translated:
                raise ValueError("لا توجد ترجمة")
            await ctx.reply(f"🌐 الترجمة إلى {target}:\n{translated}")
        except Exception as error:
            await ctx.reply(f"❌ فشلت الترجمة: {type(error).__name__}")


