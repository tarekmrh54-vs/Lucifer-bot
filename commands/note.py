"""note - set the bot account's Messenger note."""

from __future__ import annotations

from fbchat_v2 import BotContext, MessengerBot

from . import CommandRegistrar, bot_session


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "note",
        aliases=("notes", "ملاحظة", "نوت"),
        category="إدارة البوت",
        description="إضافة ملاحظة Messenger لحساب البوت باستخدام Note API",
        usage="note <النص>",
    )
    async def on_note(ctx: BotContext) -> None:
        text = ctx.raw_args.strip()
        if not text:
            await ctx.reply(
                "📝 الاستخدام: note <النص>\n"
                "مثال: note مرحباً بالجميع\n\n"
                "الأسماء البديلة: note / notes / ملاحظة / نوت"
            )
            return

        session = bot_session(bot)
        if session is None:
            await ctx.reply("❌ الجلسة غير جاهزة بعد.")
            return

        try:
            from fbchat_v2._messaging import _createNotes

            result = await _createNotes.func(session, "create", text=text)
        except Exception as error:
            await ctx.reply(f"❌ فشل إنشاء الملاحظة: {error}")
            return

        if isinstance(result, dict) and result.get("error"):
            message = str(result.get("messages") or result)
            if "noncoercible_variable_value" in message or "1675012" in message:
                # Known Facebook quirk: the note may have been created anyway.
                try:
                    current = await _createNotes.func(session, "check")
                except Exception:
                    current = {}
                current_text = ""
                if isinstance(current, dict):
                    description = current.get("description") or {}
                    current_text = str(
                        description.get("text") if isinstance(description, dict) else description or current.get("text") or ""
                    )
                if text[:20] and text[:20] in current_text:
                    await ctx.reply(
                        "✅ تم إضافة ملاحظة Messenger (تم التأكيد بعد استجابة Facebook غير واضحة).\n"
                        f"\n📝 النص: {text}"
                    )
                else:
                    await ctx.reply(
                        "⚠️ أرسلت Facebook استجابة غير واضحة (noncoercible_variable_value)، "
                        "لكن الملاحظة قد تكون أُنشئت بالفعل. تحقق من ملاحظات Messenger.\n"
                        f"\n📝 النص: {text}"
                    )
                return
            await ctx.reply(f"❌ فشل إنشاء الملاحظة: {message}")
            return

        status = ""
        if isinstance(result, dict):
            status = str(result.get("messages") or result.get("status") or "")
        await ctx.reply(
            "✅ تم إضافة ملاحظة Messenger بنجاح.\n"
            f"\n📝 النص: {text}\n📌 الحالة: {status or 'created'}"
        )
