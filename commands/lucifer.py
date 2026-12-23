"""lucifer - automated messages that pause for human replies."""

from __future__ import annotations

import re

from fbchat_v2 import BotContext, MessengerBot

from lucifer_engine.auto_engine import (
    MAX_INTERVAL_MS,
    MIN_INTERVAL_MS,
    direct_engine_raw_text,
    format_delay,
    parse_engine_args,
    status_delay,
)

from . import CommandRegistrar
from .engine import _is_group_event

_DEFAULT_MESSAGE = "🌸 مرحباً!"
_CONSECUTIVE_LIMIT = 3


def _legacy_config(raw: str, previous_message: str | None) -> tuple[str, dict] | str:
    parts = raw.split()
    if parts and parts[0].lower() in {"on", "start", "تشغيل", "تفعيل"}:
        parts = parts[1:]

    seconds: list[int] = []
    while parts and len(seconds) < 2 and re.fullmatch(r"\d+", parts[-1]):
        seconds.insert(0, int(parts.pop()))

    if len(seconds) == 2:
        low, high = seconds
    elif seconds:
        low = high = seconds[0]
    else:
        low = high = 60

    low_ms, high_ms = low * 1000, high * 1000
    if low_ms < MIN_INTERVAL_MS or high_ms > MAX_INTERVAL_MS or low_ms > high_ms:
        return "الفاصل يجب أن يكون من 5 ثوانٍ إلى 24 ساعة، والحد الأدنى لا يتجاوز الأعلى."

    message = " ".join(parts).strip() or previous_message or _DEFAULT_MESSAGE
    config = {
        "mode": "random" if low_ms != high_ms else "fixed",
        "fixedMs": low_ms if low_ms == high_ms else None,
        "minMs": low_ms,
        "maxMs": high_ms,
    }
    return message, config


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "lucifer",
        aliases=("luc", "لوسيفر"),
        min_role=2,
        category="إدارة المجموعة",
        description="رسائل تلقائية تتوقف بعد 3 رسائل حتى يرد شخص",
        usage="lucifer [الرسالة] [الفاصل الأدنى] [الفاصل الأعلى] | lucifer off | lucifer status",
    )
    async def on_lucifer(ctx: BotContext) -> None:
        manager = getattr(bot, "_lucifer_manager", None)
        if manager is None:
            await ctx.reply("❌ خدمة Lucifer التلقائية غير متاحة حالياً.")
            return

        thread_id = str(ctx.event.target)
        raw = direct_engine_raw_text(ctx.event.text or "", commands.prefix).strip()
        action = raw.lower()
        if action in {"", "status", "الحالة"}:
            state = manager.state(thread_id)
            if not state or not state.get("enabled"):
                await ctx.reply("💤 Lucifer غير مفعّل في هذه المحادثة.")
                return
            phase = (
                "⏸ متوقف مؤقتاً وينتظر رداً بشرياً"
                if state.get("paused")
                else "▶️ نشط"
            )
            await ctx.reply(
                f"😈 Lucifer — {phase}\n"
                f"📝 الرسالة: {state['message']}\n"
                f"⏱️ الفاصل: {status_delay(state)}\n"
                f"🔢 الرسائل المتتالية: {state.get('consecutive', 0)}/{_CONSECUTIVE_LIMIT}"
            )
            return

        if action in {"off", "stop", "إيقاف", "ايقاف", "تعطيل"}:
            if manager.stop(thread_id):
                await ctx.reply("✅ تم إيقاف Lucifer.")
            else:
                await ctx.reply("ℹ️ Lucifer غير مفعّل في هذه المحادثة.")
            return

        if "-t" in raw or "-m" in raw:
            parsed = parse_engine_args(raw, prefix=commands.prefix)
            if parsed.get("error"):
                await ctx.reply(f"❌ {parsed['error']}")
                return
            if not parsed.get("message"):
                await ctx.reply(
                    f"❌ الرسالة مطلوبة. مثال: {commands.prefix}lucifer on -t 60s -m مرحباً"
                )
                return
            message = parsed["message"]
            config = dict(parsed["config"])
        else:
            old_state = manager.state(thread_id) or {}
            parsed_legacy = _legacy_config(raw, old_state.get("message"))
            if isinstance(parsed_legacy, str):
                await ctx.reply(f"❌ {parsed_legacy}")
                return
            message, config = parsed_legacy

        config["consecutiveLimit"] = _CONSECUTIVE_LIMIT
        config["finale"] = "😂"
        config["leaveOnFinaleFailure"] = True
        config["isGroup"] = _is_group_event(ctx)
        await manager.start(thread_id, message, config)
        await ctx.reply(
            "✅ تم تفعيل Lucifer\n"
            f"📝 الرسالة: {message}\n"
            f"⏱️ الفاصل: {format_delay(config.get('minMs') or config.get('fixedMs') or 0)}"
            + (
                f"–{format_delay(config['maxMs'])}"
                if config.get("mode") == "random"
                else ""
            )
            + "\n🧠 يتوقف بعد 3 رسائل متتالية حتى يرد شخص.\n"
            "⏳ إذا استمر الصمت 16 دقيقة، يرسل 😂 ثم يغادر المجموعة."
        )
