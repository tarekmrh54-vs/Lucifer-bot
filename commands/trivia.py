"""صواب_خطأ - true/false trivia, 5 questions (reply game)."""

from __future__ import annotations

import random

from fbchat_v2 import BotContext, MessengerBot

from lucifer_engine.games import QUESTIONS

from . import CommandRegistrar, sent_message_id

_TRUE_WORDS = {"ص", "صواب", "صح", "true"}
_FALSE_WORDS = {"خ", "خطأ", "غلط", "false"}


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "صواب_خطأ",
        aliases=("trivia", "tf", "صح_خطأ"),
        admin_only=False,
        category="ألعاب",
        description="لعبة صواب وخطأ — 5 أسئلة متتالية",
        usage="صواب_خطأ",
    )
    async def on_trivia(ctx: BotContext) -> None:
        questions = random.sample(QUESTIONS, min(5, len(QUESTIONS)))
        result = await ctx.reply(
            "🧠 صواب أم خطأ؟\n━━━━━━━━━━━━━\nسؤال 1/5:\n\n"
            f'"{questions[0]["q"]}"\n\n↩️ رد بـ ص (صواب) أو خ (خطأ)'
        )
        message_id = sent_message_id(result)
        if message_id:
            bot._replies.register(
                message_id,
                author=ctx.event.sender_id,
                thread_id=str(ctx.event.target),
                kind="trivia",
                data={"questions": questions, "index": 0, "score": 0},
            )

    @commands.reply_handler("trivia")
    async def on_trivia_reply(ctx: BotContext, session: dict) -> None:
        data = session["data"]
        raw = ctx.event.text.strip().lower()
        is_true = raw in _TRUE_WORDS
        is_false = raw in _FALSE_WORDS
        if not is_true and not is_false:
            result = await ctx.reply("⚠️ الرجاء الرد بـ ص (صواب) أو خ (خطأ) فقط.")
            message_id = sent_message_id(result)
            if message_id:
                bot._replies.register(
                    message_id,
                    author=ctx.event.sender_id,
                    thread_id=str(ctx.event.target),
                    kind="trivia",
                    data=data,
                )
            return

        questions = data["questions"]
        index = int(data.get("index") or 0)
        score = int(data.get("score") or 0)
        current = questions[index]
        correct = is_true == bool(current["a"])
        new_score = score + (1 if correct else 0)
        feedback = (
            "✅ صحيح!"
            if correct
            else f"❌ خطأ! الجواب: {'صواب' if current['a'] else 'خطأ'}"
        )
        next_index = index + 1
        if next_index >= len(questions):
            emoji = "🏆" if new_score >= 4 else "👍" if new_score >= 2 else "😅"
            await ctx.reply(
                f"{feedback}\n\n{emoji} انتهت اللعبة!\nنتيجتك: {new_score}/{len(questions)}"
            )
            return

        following = questions[next_index]
        result = await ctx.reply(
            f"{feedback}\n\n🧠 سؤال {next_index + 1}/{len(questions)}:\n\n"
            f'"{following["q"]}"\n\n↩️ رد بـ ص أو خ'
        )
        message_id = sent_message_id(result)
        if message_id:
            bot._replies.register(
                message_id,
                author=ctx.event.sender_id,
                thread_id=str(ctx.event.target),
                kind="trivia",
                data={
                    "questions": questions,
                    "index": next_index,
                    "score": new_score,
                },
            )
