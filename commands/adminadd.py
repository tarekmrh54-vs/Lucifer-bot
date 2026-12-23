"""adminadd - add a bot admin (reply mention or explicit user ID)."""

from __future__ import annotations

import re

from fbchat_v2 import BotContext, MessengerBot

from . import CommandRegistrar, bot_session, fetch_user_info

_MENTION_ID_RE = re.compile(r"@(\d{5,})")


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "adminadd",
        aliases=("addadmin",),
        min_role=3,
        category="إدارة البوت",
        description="إضافة مشرف جديد للبوت (SuperAdmin/Owner فقط)",
        usage="adminadd <UserID> أو منشن العضو",
    )
    async def on_adminadd(ctx: BotContext) -> None:
        target_id = ""
        mention = _MENTION_ID_RE.search(ctx.event.text or "")
        if mention:
            target_id = mention.group(1)
        elif ctx.args and re.sub(r"\D", "", ctx.args[0]):
            target_id = re.sub(r"\D", "", ctx.args[0])

        if not target_id:
            await ctx.reply(
                f"⚠️ الاستخدام: اكتب {commands.prefix}adminadd <UserID> أو منشن العضو"
            )
            return

        session = bot_session(bot)
        bot_id = str((session or {}).get("FacebookID") or "")
        if bot_id and target_id == bot_id:
            await ctx.reply("❌ لا يمكن إضافة البوت نفسه كمشرف")
            return
        if target_id in commands.admins or target_id in commands.super_admins or target_id == commands.owner_id:
            await ctx.reply(f"ℹ️ العضو {target_id} يملك صلاحيات إدارية بالفعل")
            return

        add_admin = getattr(bot, "_add_bot_admin", None)
        if add_admin is None or not add_admin(target_id):
            await ctx.reply("❌ فشل حفظ المشرف الجديد")
            return

        display = target_id
        info = await fetch_user_info(bot, target_id)
        if info.get("nameUser"):
            display = f"{info['nameUser']} ({target_id})"
        await ctx.reply(f"✅ تمت إضافة {display} كمشرف للبوت")
