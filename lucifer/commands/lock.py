"""lock - switch public commands between public and admin-only mode.

Sensitive commands remain protected by their own minimum role at all times.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from fbchat_v2 import BotContext, MessengerBot

from . import CommandRegistrar

CONFIG_PATH = Path(os.environ.get("CONFIG_FILE", "LUCIFER-SETTINGS.json"))
_ON = {"on", "enable", "admin", "قفل", "تفعيل"}
_OFF = {"off", "open", "public", "فتح", "عام", "تعطيل"}
_STATUS = {"", "status", "حالة", "الحالة"}


def _save_lock(enabled: bool) -> None:
    data = {}
    if CONFIG_PATH.is_file():
        try:
            loaded = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, ValueError):
            raise RuntimeError("تعذر قراءة ملف الإعدادات؛ لم يتم تغيير الحالة.")
    section = data.get("adminOnly")
    if not isinstance(section, dict):
        section = {}
    section["enable"] = bool(enabled)
    data["adminOnly"] = section
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(CONFIG_PATH.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, CONFIG_PATH)


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "lock",
        aliases=("قفل", "اقفال", "public"),
        min_role=2,
        category="إدارة البوت",
        description="قفل الأوامر العامة للأدمن أو فتحها للجميع",
        usage="lock on | lock off | lock status",
    )
    async def on_lock(ctx: BotContext) -> None:
        action = str(ctx.args[0] if ctx.args else "").strip().lower()
        if action in _STATUS:
            state = commands.public_locked
            await ctx.reply(
                "🔐 وضع الأوامر العامة: "
                + ("🔒 مقفول للأدمن فقط" if state else "🔓 مفتوح للجميع")
                + "\nالأوامر الحساسة تبقى محمية بصلاحياتها دائماً."
            )
            return
        if action not in _ON | _OFF:
            await ctx.reply(
                f"الاستخدام: {commands.prefix}lock on | off | status"
            )
            return
        enabled = action in _ON
        try:
            _save_lock(enabled)
        except Exception as error:
            await ctx.reply(f"❌ لم يتغير القفل: {error}")
            return
        commands.set_public_locked(enabled)
        await ctx.reply(
            "🔒 تم قفل الأوامر العامة للأدمن فقط."
            if enabled
            else "🔓 تم فتح الأوامر العامة للجميع."
        )
