"""nm - group name lock (polls and restores the name)."""

from __future__ import annotations

from fbchat_v2 import BotContext, MessengerBot

from . import CommandRegistrar


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "nm",
        aliases=("قفل_الاسم", "اسم_المجموعة"),
        category="إدارة المجموعة",
        description="قفل اسم المجموعة ومنع تغييره",
        usage="nm تفعيل [الاسم] / nm ايقاف",
    )
    async def on_nm(ctx: BotContext) -> None:
        locks = bot._group_locks
        control = bot._control_state
        tid = str(ctx.event.target)

        if not ctx.args:
            state = locks.nm_state(tid)
            locked_name = control.get_name_lock(tid)
            status = "🟢 مفعل" if state else "🔴 معطل"
            await ctx.reply(
                "🔒 حالة قفل الاسم (NM):\n"
                f"الحالة: {status}\n"
                f"الاسم المحمي: {locked_name or 'غير محدد'}\n"
                f"المجموعة: {tid}\n"
                "\n"
                "الاستخدام:\n"
                f"{commands.prefix}nm تفعيل [الاسم] - تفعيل القفل\n"
                f"{commands.prefix}nm ايقاف - إيقاف القفل"
            )
            return

        action = str(ctx.args[0]).lower()
        if action in ("تفعيل", "enable", "on"):
            if len(ctx.args) < 2:
                await ctx.reply(
                    "❌ يرجى تحديد الاسم المراد قفله\n"
                    f"مثال: {commands.prefix}nm تفعيل اسم_المجموعة"
                )
                return
            group_name = " ".join(ctx.args[1:])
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
            await locks.start_nm(tid, group_name)
            control.set_name_lock(tid, group_name)
            try:
                await bot._set_title_fn(tid, group_name)
            except Exception as error:
                print(f"[lucifer] NM initial setTitle failed: {error}", flush=True)
            await ctx.reply(
                "✅ تم تفعيل قفل الاسم\n"
                f"📝 الاسم المحمي: {group_name}\n"
                f"👥 المجموعة: {tid}\n"
                "🔄 سيتم استعادة الاسم تلقائياً إذا تم تغييره"
            )
        elif action in ("ايقاف", "إيقاف", "stop", "off", "تعطيل"):
            was_enabled = locks.nm_state(tid) is not None
            locks.stop_nm(tid)
            control.stop_name_lock(tid)
            await ctx.reply(
                "✅ تم إيقاف قفل الاسم" if was_enabled else "ℹ️ قفل الاسم كان معطلاً بالفعل"
            )
        else:
            await ctx.reply(
                "❌ إجراء غير معروف\n"
                f"الاستخدام: {commands.prefix}nm تفعيل [الاسم] / {commands.prefix}nm ايقاف"
            )
