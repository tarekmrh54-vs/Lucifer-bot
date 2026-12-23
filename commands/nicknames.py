"""nicknames - cycle one random member's nickname to the protected one."""

from __future__ import annotations

from fbchat_v2 import BotContext, MessengerBot

from lucifer_engine.auto_engine import format_delay, parse_duration_ms

from . import CommandRegistrar


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "nicknames",
        aliases=("كنيات", "ألقاب", "لقب"),
        category="إدارة المجموعة",
        description="حماية الألقاب (الكنيات) وجعلها لقب واحد محدد",
        usage="كنيات تفعيل [اللقب] / كنيات وقت [الوقت] / كنيات ايقاف",
    )
    async def on_nicknames(ctx: BotContext) -> None:
        locks = bot._group_locks
        tid = str(ctx.event.target)
        prefix = commands.prefix

        if not ctx.args:
            state = locks.nicknames_state(tid)
            enabled = bool(state and state.get("enabled"))
            nickname = (state or {}).get("nickname") or "غير محدد"
            interval = format_delay(state["interval_ms"]) if state and state.get("interval_ms") else "غير محدد"
            await ctx.reply(
                "🏷️ حالة حماية الألقاب:\n"
                f"الحالة: {'🟢 مفعل' if enabled else '🔴 معطل'}\n"
                f"اللقب المحمي: {nickname}\n"
                f"فترة التغيير: {interval}\n"
                f"المجموعة: {tid}\n"
                "\n"
                "الاستخدام:\n"
                f"{prefix}كنيات تفعيل [اللقب] - تفعيل الحماية باللقب المحدد\n"
                f"{prefix}كنيات وقت [الوقت] - تعيين فترة التغيير (مثال: 30s, 5m)\n"
                f"{prefix}كنيات ايقاف - إيقاف الحماية تماماً"
            )
            return

        action = str(ctx.args[0]).lower()

        if action in ("تفعيل", "enable", "on", "بدء", "start"):
            if len(ctx.args) < 2:
                await ctx.reply(
                    "❌ يرجى تحديد اللقب المراد حمايته\n"
                    f"مثال: {prefix}كنيات تفعيل عضو"
                )
                return
            nickname = " ".join(ctx.args[1:])
            info_fn = getattr(bot, "_thread_info_fn", None)
            if info_fn is not None:
                try:
                    info = await info_fn(tid)
                    if info.get("is_group") is False:
                        await ctx.reply("❌ هذا الأمر يعمل في المجموعات فقط")
                        return
                except Exception:
                    await ctx.reply("❌ فشل في التحقق من المجموعة")
                    return
            existing = locks.ensure_nicknames_state(tid)
            interval = int(existing.get("interval_ms") or 30_000)
            state = await locks.start_nicknames(tid, nickname, interval)
            await ctx.reply(
                "✅ تم تفعيل حماية الألقاب\n"
                f"🏷️ اللقب المحمي: {nickname}\n"
                f"⏱️ تغيير لقب واحد كل: {format_delay(state['interval_ms'])}\n"
                f"👥 في المجموعة: {tid}\n"
                "\n"
                "💡 سيتم تغيير لقب عضو واحد عشوائياً في كل فترة"
            )
        elif action in ("وقت", "time", "فترة", "interval"):
            if len(ctx.args) < 2:
                await ctx.reply(
                    "❌ يرجى تحديد الوقت\n"
                    f"أمثلة: {prefix}كنيات وقت 30s / {prefix}كنيات وقت 5m / {prefix}كنيات وقت 1h"
                )
                return
            interval_ms = parse_duration_ms(ctx.args[1])
            if interval_ms is None:
                await ctx.reply(
                    "❌ تنسيق وقت غير صحيح أو خارج الحد المسموح\n"
                    "استخدم: s (ثواني), m (دقائق), h (ساعات)\n"
                    "أمثلة: 30s, 5m, 1h"
                )
                return
            if interval_ms < 30_000:
                await ctx.reply("❌ الفترة قصيرة جداً، الحد الأدنى 30 ثانية")
                return
            state = locks.ensure_nicknames_state(tid)
            state["interval_ms"] = interval_ms
            if state.get("enabled") and state.get("nickname"):
                await locks.start_nicknames(tid, state["nickname"], interval_ms)
                await ctx.reply(
                    f"✅ تم تحديث فترة التغيير إلى: {format_delay(interval_ms)}\n"
                    "🔄 تم إعادة تشغيل الحماية بالفترة الجديدة"
                )
            else:
                await ctx.reply(f"✅ تم تعيين فترة التغيير: {format_delay(interval_ms)}")
        elif action in ("ايقاف", "stop", "off", "تعطيل", "إيقاف"):
            if not (locks.nicknames_state(tid) or {}).get("enabled"):
                await ctx.reply("ℹ️ حماية الألقاب متوقفة بالفعل")
                return
            locks.stop_nicknames(tid)
            await ctx.reply(
                "🛑 تم إيقاف حماية الألقاب فوراً\n"
                "تم الإيقاف حتى لو كان في منتصف تغيير الألقاب"
            )
        elif action in ("اللقب", "nickname", "اسم"):
            if len(ctx.args) < 2:
                await ctx.reply(
                    "❌ يرجى تحديد اللقب الجديد\n"
                    f"مثال: {prefix}كنيات اللقب عضو جديد"
                )
                return
            new_nickname = " ".join(ctx.args[1:])
            state = locks.ensure_nicknames_state(tid)
            old_nickname = state.get("nickname")
            state["nickname"] = new_nickname
            if state.get("enabled"):
                await locks.start_nicknames(
                    tid, new_nickname, int(state.get("interval_ms") or 30_000)
                )
            await ctx.reply(
                "✅ تم تغيير اللقب المحمي:\n"
                f"السابق: {old_nickname or 'غير محدد'}\n"
                f"الجديد: {new_nickname}"
            )
        else:
            await ctx.reply(
                "❌ إجراء غير معروف\n"
                f"الاستخدام: {prefix}كنيات تفعيل [اللقب] / {prefix}كنيات وقت [الوقت] / {prefix}كنيات ايقاف / {prefix}كنيات اللقب [الجديد]"
            )
