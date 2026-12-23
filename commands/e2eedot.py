"""e2eedot - toggle the automatic dot reply on incoming E2EE messages."""

from __future__ import annotations

from fbchat_v2 import BotContext, MessengerBot

from lucifer_engine import runtime

from . import CommandRegistrar


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "e2eedot",
        aliases=("e2ee-dot", "e2eeview", "e2eeseen", "e2eewatch"),
        category="إدارة البوت",
        description="يرد بنقطة تلقائياً على أي رسالة E2EE واردة",
        usage="e2eedot on | off | status",
    )
    async def on_e2eedot(ctx: BotContext) -> None:
        action = str(ctx.args[0] if ctx.args else "status").lower()
        if action in ("on", "enable", "start", "تشغيل", "تفعيل", "1"):
            runtime.e2ee_dot_enabled = True
            await ctx.reply("✅ تم تفعيل رد النقطة على رسائل E2EE الواردة.")
            return
        if action in ("off", "disable", "stop", "ايقاف", "إيقاف", "تعطيل", "0"):
            runtime.e2ee_dot_enabled = False
            await ctx.reply("⛔ تم إيقاف رد النقطة على رسائل E2EE الواردة.")
            return
        status = "مفعّل ✅" if runtime.e2ee_dot_enabled else "متوقف ⛔"
        prefix = commands.prefix
        await ctx.reply(
            f"حالة رد النقطة على E2EE: {status}\n\n"
            "الاستخدام:\n"
            f"{prefix}e2eedot on\n{prefix}e2eedot off\n{prefix}e2eedot status"
        )
