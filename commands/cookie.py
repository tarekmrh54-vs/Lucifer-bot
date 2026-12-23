"""cookie - inspect/update appstate cookies (admin)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from fbchat_v2 import BotContext, MessengerBot

from lucifer_engine import security

from . import CommandRegistrar

APPSTATE_PATH = Path(os.environ.get("APPSTATE_FILE", "appstate.json"))


def _count_cookies(path: Path) -> int:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return 0
    return security.validate_appstate(
        data.get("cookies") if isinstance(data, dict) else data
    ).count


def _save_cookies(cookies: list) -> bool:
    try:
        APPSTATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        if APPSTATE_PATH.exists():
            try:
                APPSTATE_PATH.with_suffix(
                    APPSTATE_PATH.suffix + ".bak"
                ).write_bytes(APPSTATE_PATH.read_bytes())
            except OSError:
                pass
        temporary = APPSTATE_PATH.with_suffix(APPSTATE_PATH.suffix + ".tmp")
        temporary.write_text(
            json.dumps(cookies, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, APPSTATE_PATH)
        security.harden_file(APPSTATE_PATH)
        # alt.json mirror, like the old Djamel-Fca.
        alt = APPSTATE_PATH.parent / "alt.json"
        try:
            alt.write_text(
                json.dumps(cookies, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass
        return True
    except OSError:
        return False


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "cookie",
        aliases=("كوكيز", "cookies", "تحديث_كوكيز"),
        category="إدارة البوت",
        description="تحديث الكوكيز في appstate.json و alt.json",
        usage="cookie [الكوكيز كـ JSON] أو الرد على رسالة تحتوي الكوكيز",
    )
    async def on_cookie(ctx: BotContext) -> None:
        prefix = commands.prefix
        new_cookies = None

        if ctx.raw_args.strip():
            try:
                new_cookies = json.loads(ctx.raw_args.strip())
            except ValueError:
                await ctx.reply(
                    "❌ تنسيق JSON غير صحيح\nتأكد من أن الكوكيز في صيغة JSON array صحيحة"
                )
                return
        elif ctx.event.reply_to_text and ctx.event.reply_to_text.strip().startswith("["):
            try:
                new_cookies = json.loads(ctx.event.reply_to_text.strip())
            except ValueError:
                await ctx.reply("❌ الرسالة المرجعية لا تحتوي على JSON صحيح")
                return
        elif ctx.event.attachments:
            attachment = ctx.event.attachments[0]
            if attachment.type in ("file", "image"):
                try:
                    raw = await bot.download_attachment(attachment)
                    new_cookies = json.loads(raw.decode("utf-8-sig"))
                except Exception:
                    await ctx.reply("❌ تعذّر قراءة ملف الكوكيز المرفق")
                    return
            else:
                await ctx.reply(
                    "📎 يرجى نسخ محتوى الملف ولصقه كأمر أو الرد على رسالة تحتوي الكوكيز"
                )
                return

        if new_cookies is None:
            alt_count = _count_cookies(APPSTATE_PATH.parent / "alt.json")
            await ctx.reply(
                "🍪 حالة الكوكيز الحالية:\n"
                "\n"
                f"📄 appstate.json: {_count_cookies(APPSTATE_PATH)} كوكي\n"
                f"💾 alt.json (النسخة الاحتياطية): {alt_count} كوكي\n"
                "\n"
                "🔧 طرق التحديث:\n"
                f"1. اكتب الكوكيز مباشرة: {prefix}cookie [JSON array]\n"
                f"2. رد على رسالة تحتوي الكوكيز بـ: {prefix}cookie\n"
                f"3. ارفع ملف .json ورد عليه بـ: {prefix}cookie\n"
                "\n"
                "⚠️ ملاحظة: تحديث الكوكيز يتطلب إعادة تشغيل البوت لتطبيق التغييرات"
            )
            return

        if not isinstance(new_cookies, list):
            await ctx.reply("❌ الكوكيز يجب أن تكون في صيغة Array")
            return
        if not new_cookies:
            await ctx.reply("❌ مصفوفة الكوكيز فارغة")
            return

        def _has_fields(item) -> bool:
            if not isinstance(item, dict):
                return False
            key = item.get("key") or item.get("name")
            return bool(
                isinstance(key, str)
                and key
                and isinstance(item.get("value"), str)
                and item["value"]
                and isinstance(item.get("domain"), str)
                and item["domain"]
            )

        if not all(_has_fields(item) for item in new_cookies):
            await ctx.reply(
                "❌ بعض الكوكيز ناقصة الحقول المطلوبة (key/name, value, domain)"
            )
            return

        check = security.validate_appstate(new_cookies)
        if not check.ok:
            await ctx.reply(f"❌ رفض الكوكيز: {check.reason}")
            return

        if _save_cookies(new_cookies):
            print(
                f"[lucifer] cookies updated by {ctx.event.sender_id}: "
                f"{len(new_cookies)} cookies",
                flush=True,
            )
            await ctx.reply(
                "✅ تم تحديث الكوكيز بنجاح!\n"
                "\n"
                f"📄 appstate.json: {len(new_cookies)} كوكي\n"
                f"💾 alt.json: {len(new_cookies)} كوكي (نسخة احتياطية)\n"
                "\n"
                "🔄 تنبيه: يجب إعادة تشغيل البوت لتطبيق الكوكيز الجديدة\n"
                f"استخدم: {prefix}restart أو أعد تشغيل البوت يدوياً"
            )
        else:
            await ctx.reply("❌ فشل في حفظ الكوكيز")
