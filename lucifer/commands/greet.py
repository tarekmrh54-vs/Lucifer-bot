"""Simple greeting command."""
from __future__ import annotations
from fbchat_v2 import BotContext, MessengerBot
from . import CommandRegistrar


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "greet", aliases=("hello", "hi", "مرحبا", "سلام"),
        admin_only=False, category="عام",
        description="رسالة ترحيب وتعريف بالبوت",
        usage="greet",
    )
    async def on_greet(ctx: BotContext) -> None:
        await ctx.reply(
            "👋 أهلاً بك!\n"
            "أنا Lucifer، بوت Messenger يعمل بمكتبة fbchat-v2.\n"
            f"اكتب {commands.prefix}help لعرض الأوامر المتاحة."
        )


