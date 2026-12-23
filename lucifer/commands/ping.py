"""ping - response latency + system health snapshot."""

from __future__ import annotations

import platform
import time

from fbchat_v2 import BotContext, MessengerBot

from lucifer_engine import runtime

from . import CommandRegistrar, sent_message_id


def _fmt_uptime(seconds: float) -> str:
    total = int(seconds)
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days}ي {hours}س {minutes}د"
    if hours:
        return f"{hours}س {minutes}د"
    if minutes:
        return f"{minutes}د {secs}ث"
    return f"{secs}ث"


def _fmt_mem(mb: float) -> str:
    if mb >= 1024:
        return f"{mb / 1024:.1f} GB"
    return f"{mb:.0f} MB"


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "ping",
        aliases=("وضع", "status", "حالة", "pong", "صحة"),
        admin_only=False,
        category="معلومات",
        description="فحص سرعة استجابة البوت وصحة النظام",
        usage="ping",
    )
    async def on_ping(ctx: BotContext) -> None:
        started = time.monotonic()
        rtt_ms: int | None = None
        try:
            result = await ctx.send_text("🏓 جاري القياس...")
            rtt_ms = int((time.monotonic() - started) * 1000)
            message_id = sent_message_id(result)
            if message_id:
                try:
                    await bot.unsend_message(ctx.event.target, message_id)
                except Exception:
                    pass
        except Exception:
            rtt_ms = None

        if rtt_ms is None:
            rtt_label = "🔴 غير متاح"
            rtt_text = "-"
        else:
            rtt_label = (
                "🟢 ممتاز"
                if rtt_ms < 300
                else "🟡 جيد"
                if rtt_ms < 700
                else "🟠 متوسط"
                if rtt_ms < 1500
                else "🔴 بطيء"
            )
            rtt_text = f"{rtt_ms}ms"

        snap = bot.metrics.snapshot()
        connected = snap.connection_state == "connected"
        e2ee = runtime.e2ee_connected or (connected and runtime.e2ee_expected)
        cmd_count = len(getattr(bot._lucifer_registrar, "registry", {}))
        await ctx.reply(
            "🏓 Lucifer Bot — فحص الصحة\n"
            "\n"
            f"⚡ الاستجابة : {rtt_text}  {rtt_label}\n"
            f"⏱️ مدة التشغيل: {_fmt_uptime(time.monotonic() - _STARTED)}\n"
            "\n"
            "💾 الذاكرة:\n"
            f"   RSS  : {_fmt_mem(runtime.rss_mb())}\n"
            "\n"
            f"📡 الاتصال   : {'🟢 متصل' if connected else '🔴 غير متصل'}\n"
            f"🔒 E2EE     : {'🟢 متصل' if e2ee else '⚪ غير متصل'}\n"
            f"📋 الأوامر   : {cmd_count} أمر\n"
            f"⚙️ Python   : {platform.python_version()}"
        )


_STARTED = time.monotonic()
