"""Optional OpenAI-compatible chat command; requires an API key."""
from __future__ import annotations

import os
import httpx
from fbchat_v2 import BotContext, MessengerBot
from . import CommandRegistrar

MAX_PROMPT = 1800


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "ai", aliases=("chat", "gpt", "ذكاء", "دردشة"),
        admin_only=False, category="ذكاء اصطناعي",
        description="دردشة مع مزود متوافق مع OpenAI",
        usage="ai <سؤالك>",
    )
    async def on_ai(ctx: BotContext) -> None:
        prompt = ctx.raw_args.strip()
        if not prompt:
            await ctx.reply(f"🤖 الاستخدام: {commands.prefix}ai <سؤالك>")
            return
        if len(prompt) > MAX_PROMPT:
            await ctx.reply(f"اختصر السؤال إلى {MAX_PROMPT} حرف.")
            return
        key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not key:
            await ctx.reply("ميزة AI غير مهيأة. أضف OPENAI_API_KEY إلى متغيرات البيئة.")
            return
        endpoint = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
        try:
            async with httpx.AsyncClient(timeout=35) as client:
                response = await client.post(
                    endpoint + "/chat/completions",
                    headers={"Authorization": f"Bearer {key}"},
                    json={
                        "model": model,
                        "messages": [
                            {"role": "system", "content": "أجب بالعربية بوضوح واختصار، ولا تخترع حقائق."},
                            {"role": "user", "content": prompt},
                        ],
                        "max_tokens": 650,
                    },
                )
                response.raise_for_status()
                answer = response.json()["choices"][0]["message"]["content"].strip()
            if not answer:
                raise ValueError("empty response")
            await ctx.reply(answer[:4500])
        except Exception as error:
            await ctx.reply(f"❌ تعذرت خدمة AI: {type(error).__name__}")


