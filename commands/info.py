"""info - group info, or user info with a mention/id argument."""

from __future__ import annotations

from fbchat_v2 import BotContext, MessengerBot

from . import CommandRegistrar, bot_session, fetch_user_info, gender_arabic
from .uid import resolve_target


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "info",
        aliases=("boxinfo", "threadinfo", "معلومات-الغروب"),
        admin_only=False,
        category="أدوات",
        description="معلومات عن الغروب أو شخص معين",
        usage="info — معلومات الغروب | info <id/@mention> — معلومات شخص",
    )
    async def on_info(ctx: BotContext) -> None:
        # Explicit user target: numeric arg or @mention in the text.
        has_explicit = bool(
            (ctx.args and ctx.args[0].isdigit() and len(ctx.args[0]) >= 5)
            or "@" in (ctx.event.text or "")
        )
        if has_explicit:
            target_id, _source = resolve_target(ctx)
            info = await fetch_user_info(bot, target_id)
            name = info.get("nameUser") or "مستخدم"
            await ctx.reply(
                "╔══════════════════════════╗\n"
                "║  👤  معلومات المستخدم   ║\n"
                "╠══════════════════════════╣\n"
                f"║  🆔 ID : {target_id}\n"
                f"║  👤 الاسم: {name}\n"
                f"║  ⚧️ الجنس: {gender_arabic(info.get('genderUser'))}\n"
                f"║  💬 الغروب : {ctx.event.target}\n"
                "╚══════════════════════════╝"
            )
            return

        # Group info.
        try:
            await ctx.react("⏳")
        except Exception:
            pass
        session = bot_session(bot)
        if session is None:
            await ctx.reply("❌ الجلسة غير جاهزة بعد.")
            return
        try:
            from fbchat_v2._features._thread import _all_thread_data

            result = await _all_thread_data.func(session)
            info = await _all_thread_data.features(
                str(result.get("dataGet") or ""),
                ctx.event.target,
                "threadInfomation",
            )
            if not isinstance(info, dict):
                raise RuntimeError(str(info))
        except Exception as error:
            try:
                await ctx.react("❌")
            except Exception:
                pass
            await ctx.reply(f"❌ فشل: {error}")
            return

        try:
            await ctx.react("✅")
        except Exception:
            pass
        name = str(info.get("nameThread") or "محادثة خاصة")[:20]
        approval = "مفعّل" if str(info.get("approvalMode")) == "Bật" else "معطّل"
        is_group = "نعم" if int(info.get("memberCount") or 0) > 1 else "لا"
        await ctx.reply(
            "╔═══════════════════════════════╗\n"
            "║  📋  معلومات الغروب           ║\n"
            "╠═══════════════════════════════╣\n"
            f"║  📛 الاسم    : {name}\n"
            f"║  🆔 ID       : {ctx.event.target}\n"
            f"║  👥 الأعضاء  : {info.get('memberCount')}\n"
            f"║  👑 الأدمن   : {info.get('adminThreadCount')}\n"
            f"║  🔒 موافقة   : {approval}\n"
            f"║  🤝 غروب؟   : {is_group}\n"
            "╚═══════════════════════════════╝"
        )
