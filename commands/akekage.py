"""akekage - copy every member of a configured source group into this group."""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
from pathlib import Path

from fbchat_v2 import BotContext, MessengerBot

from . import CommandRegistrar

SETTINGS_PATH = Path(os.environ.get("CONFIG_FILE", "LUCIFER-SETTINGS.json"))
DEFAULT_DELAY = {"minMs": 3000, "maxMs": 3000, "label": "3s"}


def _load_settings() -> dict:
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_settings(data: dict) -> bool:
    try:
        temporary = SETTINGS_PATH.with_suffix(SETTINGS_PATH.suffix + ".tmp")
        temporary.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(temporary, SETTINGS_PATH)
        return True
    except OSError:
        return False


def _parse_delay_token(token: str) -> int | None:
    match = re.match(r"^(\d+(?:\.\d+)?)(ms|s)?$", str(token or "").strip().lower())
    if not match:
        return None
    amount = float(match.group(1))
    if amount < 0:
        return None
    unit = match.group(2) or "s"
    return int(round(amount if unit == "ms" else amount * 1000))


def _format_delay(min_ms: int, max_ms: int) -> str:
    def fmt(ms: int) -> str:
        return f"{ms // 1000}s" if ms % 1000 == 0 else f"{ms}ms"

    return fmt(min_ms) if min_ms == max_ms else f"{fmt(min_ms)}-{fmt(max_ms)}"


def parse_delay(raw: str) -> dict | None:
    text = re.sub(r"\s+", "", str(raw or "").strip().lower())
    if not text:
        return None
    parts = text.split("-")
    if len(parts) == 1:
        ms = _parse_delay_token(parts[0])
        if ms is None:
            return None
        return {"minMs": ms, "maxMs": ms, "label": _format_delay(ms, ms)}
    if len(parts) == 2:
        low = _parse_delay_token(parts[0])
        high = _parse_delay_token(parts[1])
        if low is None or high is None:
            return None
        low, high = min(low, high), max(low, high)
        return {"minMs": low, "maxMs": high, "label": _format_delay(low, high)}
    return None


def _delay_config() -> dict:
    raw = _load_settings().get("akekageDelay")
    if isinstance(raw, dict):
        try:
            low = max(0, int(raw.get("minMs")))
            high = max(low, int(raw.get("maxMs")))
            return {"minMs": low, "maxMs": high, "label": _format_delay(low, high)}
        except (TypeError, ValueError):
            pass
    if isinstance(raw, str):
        parsed = parse_delay(raw)
        if parsed:
            return parsed
    return dict(DEFAULT_DELAY)


def _pick_delay(cfg: dict) -> int:
    low = int(cfg.get("minMs") or 0)
    high = int(cfg.get("maxMs") or low)
    if high <= low:
        return low
    return low + random.randint(0, high - low)


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    state = {"active": False, "stop": False, "threadID": None}

    @commands.command(
        "akekage",
        aliases=("alliance", "اكيكاجي", "اكيكاج", "تحالف", "package"),
        category="إدارة المجموعة",
        description="نسخ جميع أعضاء مجموعة المصدر إلى هذه المجموعة (اكيكاجي/تحالف)",
        usage="akekage <groupID> | akekage | akekage stop | akekage delay 1s-3s | akekage reset",
    )
    async def on_akekage(ctx: BotContext) -> None:
        prefix = commands.prefix
        thread_id = str(ctx.event.target)
        first = str(ctx.args[0] if ctx.args else "").lower()
        info_fn = getattr(bot, "_thread_info_fn", None)
        fast_adder = getattr(bot, "_fast_adder", None)

        if first in ("stop", "ايقاف", "وقف"):
            if not state["active"]:
                await ctx.reply("ℹ️ لا توجد عملية اكيكاجي قيد التشغيل.")
                return
            state["stop"] = True
            await ctx.reply(
                "⏹️ تم طلب إيقاف عملية الاكيكاجي. ستتوقف بعد العضو الحالي."
            )
            return

        if first in ("delay", "وقت", "تاخير", "تأخير"):
            raw_delay = "".join(ctx.args[1:]).strip() if len(ctx.args) > 1 else ""
            if not raw_delay:
                cur = _delay_config()
                await ctx.reply(
                    f"⏱️ تأخير الاكيكاجي الحالي: {cur['label']}\n"
                    f"الاستخدام: {prefix}akekage delay 3s  أو  {prefix}akekage delay 1s-3s"
                )
                return
            parsed = parse_delay(raw_delay)
            if not parsed:
                await ctx.reply(
                    "⚠️ صيغة تأخير غير صحيحة. أمثلة: 3s, 1500ms, 1s-3s, 500ms-2s"
                )
                return
            data = _load_settings()
            data["akekageDelay"] = {"minMs": parsed["minMs"], "maxMs": parsed["maxMs"]}
            if not _save_settings(data):
                await ctx.reply("❌ تعذّر حفظ الإعدادات.")
                return
            await ctx.reply(f"✅ تم ضبط تأخير الاكيكاجي: {parsed['label']}")
            return

        is_config = (
            first == "id"
            or bool(re.match(r"^\d+$", first))
            or first in ("reset", "إعداد", "مسح")
        )
        if is_config:
            if first in ("reset", "مسح"):
                data = _load_settings()
                data.pop("akekageSourceGroup", None)
                if not _save_settings(data):
                    await ctx.reply("❌ تعذّر حفظ الإعدادات.")
                    return
                await ctx.reply("✅ تم مسح مجموعة المصدر المحفوظة.")
                return
            raw_id = ctx.args[1] if first in ("id", "إعداد") and len(ctx.args) > 1 else first
            group_id = re.sub(r"\D", "", str(raw_id or ""))
            if not group_id:
                await ctx.reply(
                    f"⚠️ الاستخدام: {prefix}akekage <groupID>  أو  {prefix}akekage id <groupID>"
                )
                return
            data = _load_settings()
            data["akekageSourceGroup"] = group_id
            if not _save_settings(data):
                await ctx.reply("❌ تعذّر حفظ الإعدادات.")
                return
            await ctx.reply(
                f"✅ تم ضبط مجموعة المصدر: {group_id}\n"
                f"الآن اكتب {prefix}akekage داخل المجموعة الوجهة لنسخ الأعضاء."
            )
            return

        if state["active"]:
            where = f" (المجموعة: {state['threadID']})" if state["threadID"] else ""
            await ctx.reply(
                f"⚠️ هناك عملية اكيكاجي قيد التشغيل بالفعل{where}.\n"
                f"استخدم {prefix}akekage stop لإيقافها."
            )
            return

        source_group_id = str(_load_settings().get("akekageSourceGroup") or "")
        if not source_group_id:
            await ctx.reply(
                f"⚠️ لا توجد مجموعة مصدر محفوظة.\nاضبطها أولاً: {prefix}akekage <groupID>"
            )
            return
        if source_group_id == thread_id:
            await ctx.reply("❌ مجموعة المصدر هي نفسها هذه المجموعة.")
            return
        if info_fn is None or fast_adder is None:
            await ctx.reply("❌ خدمة نسخ الأعضاء غير متاحة حالياً.")
            return

        await ctx.reply("🔍 جاري جلب أعضاء مجموعة المصدر...")
        try:
            source_info = await info_fn(source_group_id)
            target_info = await info_fn(thread_id)
        except Exception:
            await ctx.reply(
                f"❌ تعذّر الوصول إلى مجموعة المصدر ({source_group_id}). تأكد أن البوت عضو فيها."
            )
            return

        session = getattr(bot, "_listener", None)
        bot_id = str((getattr(session, "dataFB", {}) or {}).get("FacebookID") or "")
        if not bot_id:
            await ctx.reply("❌ تعذر تحديد معرف البوت حالياً.")
            return

        source_members = [str(uid) for uid in source_info.get("participants") or []]
        existing = {str(uid) for uid in target_info.get("participants") or []}
        to_add = [
            uid for uid in source_members if uid != bot_id and uid not in existing
        ]
        if not to_add:
            await ctx.reply(
                "ℹ️ لا يوجد أعضاء جدد لإضافتهم (الجميع موجود هنا أو المصدر فارغ)."
            )
            return

        delay_cfg = _delay_config()
        state["active"] = True
        state["stop"] = False
        state["threadID"] = thread_id
        await ctx.reply(
            f"📦 جاري إضافة {len(to_add)} عضو من مجموعة المصدر {source_group_id}...\n"
            f"⏱️ تأخير {delay_cfg['label']} بين كل عضو.\n"
            f"استخدم {prefix}akekage stop للإيقاف."
        )

        async def _run_copy() -> None:
            added = 0
            failed = 0
            stopped = False
            try:
                for position, uid in enumerate(to_add):
                    if state["stop"]:
                        stopped = True
                        break
                    try:
                        await fast_adder.add(uid, thread_id)
                        added += 1
                    except Exception:
                        failed += 1
                    if state["stop"]:
                        stopped = True
                        break
                    if position < len(to_add) - 1:
                        await asyncio.sleep(_pick_delay(_delay_config()) / 1000)
            finally:
                state["active"] = False
                state["stop"] = False
                state["threadID"] = None
            status_line = "⏹️ تم إيقاف العملية." if stopped else "✅ تمت العملية."
            summary = (
                f"{status_line}\n"
                f"📥 أُضيف: {added}\n"
                + (f"⚠️ فشل: {failed}\n" if failed else "")
                + f"📊 المصدر: {len(source_members)} عضو"
            )
            try:
                await bot.send_text(_target(thread_id), summary)
            except Exception:
                pass

        def _target(value):
            return int(value) if str(value).isdigit() else value

        async def _run_copy_wrapped() -> None:
            try:
                await _run_copy()
            except Exception:
                state["active"] = False
                state["stop"] = False
                state["threadID"] = None

        asyncio.create_task(_run_copy_wrapped())
