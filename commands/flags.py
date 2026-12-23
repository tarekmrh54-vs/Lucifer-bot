"""اعلام - guess the country from the flag (reply game)."""

from __future__ import annotations

from fbchat_v2 import BotContext, MessengerBot

from lucifer_engine.games import FLAGS, normalize_answer, pick

from . import CommandRegistrar, sent_message_id


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "اعلام",
        admin_only=False,
        category="ألعاب",
        description="لعبة تخمين الدولة من العلم",
        usage="اعلام",
    )
    async def on_flags(ctx: BotContext) -> None:
        round_ = pick(FLAGS)
        message = (
            f"🌍 لعبة الأعلام\n━━━━━━━━━━━━━\n{round_['flag']}\n━━━━━━━━━━━━━\n"
            "↩️ رد باسم الدولة (عربي/فرنسي/انجليزي)\n💡 اكتب: استسلام — للتخلي"
        )
        result = await ctx.reply(message)
        message_id = sent_message_id(result)
        if message_id:
            bot._replies.register(
                message_id,
                author=ctx.event.sender_id,
                thread_id=str(ctx.event.target),
                kind="flags",
                data={
                    "answers": round_["names"],
                    "flag": round_["flag"],
                    "tries": 0,
                },
            )

    @commands.reply_handler("flags")
    async def on_flags_reply(ctx: BotContext, session: dict) -> None:
        data = session["data"]
        guess = normalize_answer(ctx.event.text)
        if not guess:
            return
        if guess in ("استسلام", "استسلم", "give up", "skip"):
            await ctx.reply(
                f"🏳️ خلاص استسلمت.\nالعلم {data['flag']} كان: {data['answers'][0]}"
            )
            return
        if any(normalize_answer(name) == guess for name in data["answers"]):
            await ctx.reply(f"✅ صح! {data['flag']} هو {data['answers'][0]} 🎉")
            return
        tries = int(data.get("tries") or 0) + 1
        if tries >= 3:
            await ctx.reply(
                f"❌ خلاص! 3 محاولات راحوا.\nالجواب: {data['answers'][0]} {data['flag']}"
            )
            return
        result = await ctx.reply(
            f"❌ خطأ. حاول مرة أخرى ({tries}/3)\n{data['flag']}"
        )
        message_id = sent_message_id(result)
        if message_id:
            bot._replies.register(
                message_id,
                author=ctx.event.sender_id,
                thread_id=str(ctx.event.target),
                kind="flags",
                data={**data, "tries": tries},
            )
