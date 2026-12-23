"""صامت - silent mode: commands run, replies are suppressed (logged only)."""

from __future__ import annotations

from fbchat_v2 import BotContext, MessengerBot

from lucifer_engine import runtime

from . import CommandRegistrar


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "صامت",
        aliases=("silent", "silentmode", "وضع_صامت", "كتم"),
        category="إدارة البوت",
        description="تفعيل/إيقاف وضع الصمت — البوت ينفذ الأوامر دون إرسال ردود للمحادثة",
        usage="صامت [on/off]",
    )
    async def on_silent(ctx: BotContext) -> None:
        arg = str(ctx.args[0] if ctx.args else "").lower().strip()

        async def enable() -> None:
            await ctx.reply(
                "🔇 وضع الصمت مُفعَّل. لن يرسل البوت ردود الأوامر حتى يتم إيقافه."
            )
            runtime.silent_mode = True

        async def disable() -> None:
            runtime.silent_mode = False
            await ctx.reply("🔊 وضع الصمت مُوقَف. البوت يعمل بشكل طبيعي الآن.")

        if arg in ("on", "تفعيل", "1"):
            if runtime.silent_mode:
                await ctx.reply("⚠️ وضع الصمت مفعّل بالفعل.")
                return
            await enable()
        elif arg in ("off", "إيقاف", "ايقاف", "0"):
            if not runtime.silent_mode:
                await ctx.reply("⚠️ وضع الصمت غير مفعّل أصلاً.")
                return
            await disable()
        elif runtime.silent_mode:
            await disable()
        else:
            await enable()
