"""/addlock - keep a group's member count by compensating leaves/kicks.

Ported from the old Djamel-Fca ``addlock.js`` command (Arabic replies kept):

    .addlock <uid|link|username> ...          add backup accounts + enable
    .addlock Group:<groupID> <uid|link> ...   target a specific group
    .addlock Group:<groupID>                  enable a configured group
    .addlock on|off|status|list|clear
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime

from fbchat_v2 import BotContext, MessengerBot

from lucifer_engine.addlock import resolve_facebook_uid, unique_ids

from . import CommandRegistrar

_GROUP_TARGET_RE = re.compile(r"^(?:group|groupid|g)\s*:\s*(\d{8,30})$", re.I)
_GROUP_TARGET_SPLIT_RE = re.compile(r"^(?:group|groupid|g)$", re.I)
_GROUP_ID_RE = re.compile(r"^\d{8,30}$")
_LINKISH_RE = re.compile(r"facebook\.com|fb\.com|profile\.php|^@|\.com/|\.me/", re.I)
_TYPO_RE = re.compile(r"^[a-zA-Z\u0600-\u06FF]{1,12}$")


def _parse_command(args: tuple[str, ...], current_tid: str):
    first = str(args[0] if args else "").strip()
    explicit = _GROUP_TARGET_RE.match(first)
    if explicit:
        return explicit.group(1), list(args[1:]), len(args) == 1
    if _GROUP_TARGET_SPLIT_RE.match(first) and len(args) > 1 and _GROUP_ID_RE.match(str(args[1])):
        return str(args[1]), list(args[2:]), len(args) == 2
    return str(current_tid), list(args), False


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command("addlock", aliases=("memberlock", "قفل-الأعضاء"))
    async def on_addlock(ctx: BotContext) -> None:
        manager = getattr(bot, "_addlock_manager", None)
        if manager is None:
            await ctx.reply("⏹ AddLock غير مفعّل في إعدادات البوت.")
            return

        event = ctx.event
        if event.e2ee or not isinstance(event.target, int):
            await ctx.reply("❌ AddLock يعمل في المجموعات العادية فقط.")
            return
        current_tid = str(event.target)
        args = ctx.args
        sub = str(args[0] if args else "").lower()

        async def resume(tid: str) -> None:
            queue = manager.queue_for(tid)
            if queue > 0:
                asyncio.create_task(manager.run_worker(tid))

        if sub in ("on", "تفعيل"):
            if manager.status(current_tid) is None:
                await ctx.reply("❌ لا توجد إعدادات AddLock لهذه المجموعة.")
                return
            manager.set_enabled(current_tid, True)
            await resume(current_tid)
            queue = manager.queue_for(current_tid)
            if queue > 0:
                await ctx.reply(
                    f"✅ تم تفعيل AddLock — يوجد {queue} تعويض معلّق وسيُستأنف الآن."
                )
            else:
                await ctx.reply("✅ تم تفعيل AddLock — سيعوض عند مغادرة/طرد عضو.")
            return

        if sub in ("off", "ايقاف", "إيقاف"):
            manager.set_enabled(current_tid, False)
            await ctx.reply("🔓 تم إيقاف AddLock لهذه المجموعة.")
            return

        if sub in ("status", "حالة"):
            group = manager.status(current_tid)
            if group is None:
                await ctx.reply("⏹ AddLock غير مجهز لهذه المجموعة.")
                return
            last_ms = int(group.get("lastSuccessAt") or 0)
            last = (
                datetime.fromtimestamp(last_ms / 1000).ctime() if last_ms else "لا يوجد"
            )
            await ctx.reply(
                "🔒 AddLock\n"
                f"الحالة: {'✅ مفعّل' if group['enabled'] else '⏹ موقوف'}\n"
                f"الحسابات في القائمة: {len(group['accounts'])}\n"
                f"آخر إضافة ناجحة: {last}"
            )
            return

        if sub == "list" or sub == "قائمة":
            groups = manager.list_groups()
            if not groups:
                await ctx.reply("📋 لا توجد مجموعات محفوظة في AddLock.")
                return
            lines = ["📋 AddLock"]
            for tid, group in groups.items():
                mark = "✅" if group["enabled"] else "⏹"
                lines.append(
                    f"{mark} {tid} | حسابات القائمة: {len(group['accounts'])}"
                )
            await ctx.reply("\n".join(lines))
            return

        if sub in ("clear", "مسح"):
            manager.clear(current_tid)
            await ctx.reply("✅ تم مسح إعدادات AddLock لهذه المجموعة.")
            return

        target_tid, values, activate_only = _parse_command(args, current_tid)

        if activate_only:
            if manager.status(target_tid) is None:
                await ctx.reply("❌ هذه المجموعة غير مجهزة بعد. أرسل روابط/UIDs أولاً.")
                return
            manager.set_enabled(target_tid, True)
            await resume(target_tid)
            queue = manager.queue_for(target_tid)
            if queue > 0:
                await ctx.reply(
                    f"✅ تم تفعيل AddLock للمجموعة {target_tid} — يوجد {queue} تعويض معلّق وسيُستأنف الآن."
                )
            else:
                await ctx.reply(f"✅ تم تفعيل AddLock للمجموعة {target_tid}.")
            return

        if not values:
            await ctx.reply("❌ أرسل UID أو رابط حساب.")
            return

        if len(values) == 1 and re.match(
            r"^(on|off|تفعيل|ايقاف|إيقاف)$", str(values[0]).strip(), re.I
        ):
            toggle = str(values[0]).strip().lower()
            if manager.status(target_tid) is None:
                await ctx.reply("❌ هذه المجموعة غير مجهزة بعد. أرسل روابط/UIDs أولاً.")
                return
            enable = toggle in ("on", "تفعيل")
            manager.set_enabled(target_tid, enable)
            if enable:
                await resume(target_tid)
                await ctx.reply(f"✅ تم تفعيل AddLock للمجموعة {target_tid}.")
            else:
                await ctx.reply(f"🔓 تم إيقاف AddLock للمجموعة {target_tid}.")
            return

        lookups = await asyncio.gather(
            *(resolve_facebook_uid(raw) for raw in values)
        )
        resolved = [uid for uid in lookups if uid]
        failed = [str(raw) for raw, uid in zip(values, lookups) if not uid]
        clean = unique_ids(resolved)
        if not clean:
            await ctx.reply(
                "❌ لم يتم العثور على UID صالح.\n"
                "مثال:\n"
                f"{commands.prefix}addlock https://www.facebook.com/profile.php?id=61500000000000"
            )
            return

        group = manager.configure(target_tid, clean)
        await resume(target_tid)
        reply = (
            "✅ تم تجهيز وتفعيل AddLock مباشرة\n"
            f"📌 المجموعة: {target_tid}\n"
            f"👤 الحسابات المحفوظة: {len(group['accounts'])}"
        )
        queue = manager.queue_for(target_tid)
        if queue > 0:
            reply += f"\n⏳ تعويض معلّق: {queue} (سيُستأنف الآن)"
        if failed:
            reply += f"\n⚠️ تعذر حل {len(failed)} رابط/معرف، ولم يتم حذف الحسابات القديمة."
        await ctx.reply(reply)
