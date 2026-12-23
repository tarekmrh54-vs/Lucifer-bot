"""صراحة - truth or dare (reply game)."""

from __future__ import annotations

from fbchat_v2 import BotContext, MessengerBot

from lucifer_engine.games import DARES, TRUTHS, pick

from . import CommandRegistrar, sent_message_id

_TRUTH_WORDS = {"س", "صراحة", "truth", "t"}
_DARE_WORDS = {"ج", "جرأة", "dare", "d"}


def _mode_for(word: str) -> str | None:
    lowered = word.strip().lower()
    if lowered in _TRUTH_WORDS:
        return "truth"
    if lowered in _DARE_WORDS:
        return "dare"
    return None


def _prompt(mode: str) -> str:
    if mode == "truth":
        return f"🟢 صراحة\n━━━━━━━━━━━━━\n{pick(TRUTHS)}"
    return f"🔴 جرأة\n━━━━━━━━━━━━━\n{pick(DARES)}"


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "صراحة",
        admin_only=False,
        category="ألعاب",
        description="لعبة صراحة أو جرأة — اختر س أو ج",
        usage="صراحة | صراحة س | صراحة ج",
    )
    async def on_truth(ctx: BotContext) -> None:
        choice = (ctx.args[0] if ctx.args else "").lower()
        mode = _mode_for(choice)
        if mode:
            await ctx.reply(_prompt(mode))
            return
        result = await ctx.reply(
            "🎮 صراحة أو جرأة\n━━━━━━━━━━━━━\nرد بـ:\n• س — صراحة (سؤال)\n• ج — جرأة (تحدي)"
        )
        message_id = sent_message_id(result)
        if message_id:
            bot._replies.register(
                message_id,
                author=ctx.event.sender_id,
                thread_id=str(ctx.event.target),
                kind="truth",
                data={"type": "pick"},
            )

    @commands.reply_handler("truth")
    async def on_truth_reply(ctx: BotContext, session: dict) -> None:
        if session["data"].get("type") != "pick":
            return
        mode = _mode_for(ctx.event.text)
        if mode:
            await ctx.reply(_prompt(mode))
        else:
            await ctx.reply("⚠️ اختار س ولا ج فقط.")
