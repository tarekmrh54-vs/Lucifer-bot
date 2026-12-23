"""restart - restart the bot process (platform brings it back)."""

from __future__ import annotations

import asyncio
import os

from fbchat_v2 import BotContext, MessengerBot

from lucifer_engine import runtime

from . import CommandRegistrar


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "restart",
        aliases=("إعادة_تشغيل", "ريستارت"),
        category="إدارة البوت",
        description="إعادة تشغيل البوت",
        usage="restart",
    )
    async def on_restart(ctx: BotContext) -> None:
        await ctx.reply("🔄 جاري إعادة تشغيل البوت...")

        async def _exit() -> None:
            await asyncio.sleep(1)
            runtime.note_restart()
            print("[lucifer] restarting by command (exit 1)", flush=True)
            os._exit(1)

        asyncio.create_task(_exit())
