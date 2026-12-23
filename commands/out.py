"""out - make the bot leave the current group."""

from __future__ import annotations

import asyncio

from fbchat_v2 import BotContext, MessengerBot

from . import CommandRegistrar


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "out",
        aliases=("leave", "اخرج", "غادر"),
        category="إدارة المجموعة",
        description="إخراج البوت من الغروب الحالي",
        usage="out — خروج من الغروب الحالي",
    )
    async def on_out(ctx: BotContext) -> None:
        if not isinstance(ctx.event.target, int) or ctx.event.e2ee:
            await ctx.reply("❌ يعمل فقط داخل المجموعات العادية.")
            return
        await ctx.reply(
            "╔══════════════════════════╗\n"
            "║  👋 وداعاً يا أصدقاء!  ║\n"
            "║  البوت مغادر الآن...    ║\n"
            "╚══════════════════════════╝"
        )
        await asyncio.sleep(1.5)
        leave = getattr(bot, "_leave_group_fn", None)
        try:
            if leave is None:
                raise RuntimeError("leave unavailable")
            await leave(ctx.event.target)
        except Exception:
            await ctx.reply(
                "╔══════════════════════════╗\n"
                "║  ❌ فشل الخروج          ║\n"
                "╠══════════════════════════╣\n"
                "║  حاول مرة أخرى لاحقاً   ║\n"
                "╚══════════════════════════╝"
            )
