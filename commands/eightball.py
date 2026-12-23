"""كرة8 - magic 8-ball."""

from __future__ import annotations

from fbchat_v2 import BotContext, MessengerBot

from lucifer_engine.games import ANSWERS_8BALL, pick

from . import CommandRegistrar


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "كرة8",
        aliases=("8ball",),
        admin_only=False,
        category="ترفيه",
        description="كرة السحر الثمانية — جرب حظك",
        usage="كرة8 [سؤالك]",
    )
    async def on_eightball(ctx: BotContext) -> None:
        question = ctx.raw_args.strip()
        answer = pick(ANSWERS_8BALL)
        if question:
            await ctx.reply(f"🎱 سؤالك:\n{question}\n\n🔮 الإجابة:\n{answer}")
        else:
            await ctx.reply(f"🎱 الكرة السحرية تقول:\n\n{answer}")
