"""engine - automated message engine for this conversation."""

from __future__ import annotations

from fbchat_v2 import BotContext, MessengerBot

from lucifer_engine.auto_engine import (
    direct_engine_raw_text,
    format_delay,
    parse_engine_args,
    status_delay,
)

from . import CommandRegistrar

_GROUP_THREAD_TYPES = {2, 3, 8, 11, 16, 18, 19, 22, 23, 24, 25, 26, 200}


def _is_group_event(ctx: BotContext) -> bool:
    event = ctx.event
    if event.e2ee:
        return str(event.target).endswith("@g.us")
    thread_type = int(event.thread_type or 0)
    if thread_type in _GROUP_THREAD_TYPES:
        return True
    if thread_type == 1:
        return False
    try:
        return int(event.target) != int(event.sender_id)
    except (TypeError, ValueError):
        return False


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "engine",
        aliases=("محرك", "auto"),
        category="إدارة المجموعة",
        description="محرك الإرسال التلقائي",
        usage="engine on -t 60s -m hi! -f bye | engine off",
    )
    async def on_engine(ctx: BotContext) -> None:
        manager = bot._engine_manager
        tid = str(ctx.event.target)
        raw = direct_engine_raw_text(ctx.event.text or "", commands.prefix)
        parsed = parse_engine_args(raw, prefix=commands.prefix)
        prefix = commands.prefix

        if parsed["action"] == "status":
            state = manager.state(tid)
            enabled = bool(state and state.get("enabled"))
            status = "✅ مفعّل" if enabled else "❌ معطّل"
            phase = (
                "⏸ متوقف مؤقتاً (ينتظر رداً بشرياً أو رسالة النهاية)"
                if state and state.get("paused")
                else "▶️ يرسل"
            )
            message = (state or {}).get("message") or "غير محدد"
            interval = status_delay(state) if state else "غير محدد"
            finale = (state or {}).get("finale") or "😂 (افتراضي)"
            consecutive = f"{state.get('consecutive') or 0}/1" if enabled else "0/1"
            await ctx.reply(
                "⚙️ حالة المحرك:\n"
                f"الحالة: {status}\n"
                f"الطور: {phase}\n"
                f"الرسالة: {message}\n"
                f"الفاصل: {interval}\n"
                f"رسائل متتالية: {consecutive}\n"
                f"رسالة النهاية: {finale}\n"
                "\n"
                "الاستخدام:\n"
                f"{prefix}engine on -t 60s -m hi!\n"
                f"{prefix}engine on -t r 60s-3m -m hi! -f bye\n"
                f"{prefix}engine on -t r -m hi!\n"
                f"{prefix}engine off"
            )
            return

        if parsed["action"] == "off":
            if not (manager.state(tid) or {}).get("enabled"):
                await ctx.reply("⚠️ المحرك معطّل في هذه المحادثة أصلاً.")
                return
            manager.stop(tid)
            await ctx.reply("✅ تم إيقاف المحرك.")
            return

        if parsed.get("error"):
            await ctx.reply(f"❌ {parsed['error']}")
            return
        if not parsed.get("message"):
            await ctx.reply("❌ رسالة المحرك مفقودة (-m).")
            return

        config = dict(parsed["config"])
        config["isGroup"] = _is_group_event(ctx)
        await manager.start(tid, parsed["message"], config)
        if config.get("mode") == "random":
            timing = (
                f"عشوائي {format_delay(config.get('minMs') or 0)}"
                f"-{format_delay(config.get('maxMs') or 0)}"
            )
        else:
            timing = format_delay(config.get("fixedMs") or 0)
        await ctx.reply(
            "✅ تم تفعيل المحرك\n"
            f"📝 الرسالة: {parsed['message']}\n"
            f"⏱️ الفاصل: {timing}\n"
            f"🏁 النهاية: {config.get('finale') or '😂 (افتراضي)'}\n"
            "🧠 يتوقف بعد رسالة واحدة بدون رد، ثم ينتظر 16 دقيقة صمت، "
            "يرسل رسالة النهاية ويغادر."
        )
