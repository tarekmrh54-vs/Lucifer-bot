"""uid - look up a user's id/name/gender."""

from __future__ import annotations

import re

from fbchat_v2 import BotContext, MessengerBot

from . import CommandRegistrar, fetch_user_info, gender_arabic

_MENTION_ID_RE = re.compile(r"@(\d{5,})")


def resolve_target(ctx: BotContext) -> tuple[str, str]:
    """Return (user_id, source label) for uid/info commands."""
    if ctx.args and ctx.args[0].isdigit() and len(ctx.args[0]) >= 5:
        return ctx.args[0], "المعرف المُدخل"
    mention = _MENTION_ID_RE.search(ctx.event.text or "")
    if mention:
        return mention.group(1), "المستخدم المذكور"
    return str(ctx.event.sender_id), "أنت"


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "uid",
        aliases=("id", "getid"),
        admin_only=False,
        category="أدوات",
        description="الحصول على معرف المستخدم (UID) — اذكر شخصاً أو اكتب المعرف",
        usage="uid [@ذكر / رقم]",
    )
    async def on_uid(ctx: BotContext) -> None:
        target_id, source = resolve_target(ctx)
        info = await fetch_user_info(bot, target_id)
        name = info.get("nameUser") or "مستخدم"
        gender = gender_arabic(info.get("genderUser"))
        await ctx.reply(
            "┌────────────────────┐\n"
            "│   🆔 معلومات المستخدم   │\n"
            "└────────────────────┘\n"
            "\n"
            f"👤 الاسم:    {name}\n"
            f"🔢 المعرف:  {target_id}\n"
            f"⚧️ الجنس:   {gender}\n"
            f"📌 المصدر:  {source}"
        )
