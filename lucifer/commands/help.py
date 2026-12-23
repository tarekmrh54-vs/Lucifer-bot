"""help - categorized command list with reply navigation."""

from __future__ import annotations

from fbchat_v2 import BotContext, MessengerBot

from . import CommandRegistrar, sent_message_id

CAT_MERGE = {
    "admin": "إدارة البوت",
    "إدارة": "إدارة المجموعة",
    "المجموعة": "إدارة المجموعة",
    "النظام": "نظام",
    "System": "نظام",
    "system": "نظام",
    "Security": "نظام",
    "الأدوات": "أدوات",
    "الذكاء الاصطناعي": "ذكاء اصطناعي",
    "تيست": "مطور",
    "utility": "أدوات",
    "management": "إدارة المجموعة",
}

CAT_ORDER = [
    ("إدارة البوت", "🪭"),
    ("إدارة المجموعة", "☕"),
    ("نظام", "⚖️"),
    ("أدوات", "🪙"),
    ("ألعاب", "🕸"),
    ("ترفيه", "🪶"),
    ("ذكاء اصطناعي", "🧲"),
    ("ميديا", "☢️"),
    ("معلومات", "🪅"),
    ("مطور", "🧬"),
]
CAT_EMOJI = dict(CAT_ORDER)
EXTRA_EMOJIS = ["🌀", "🔮", "🎯", "🧩", "🎲", "🌙", "⚡", "🔭", "🎪", "🧸"]
HEADER = "⌗ ∝ 𝐙͋'𝖆⃪̷͟𝛔͓𝖋̶𝐚̸̷̶̝ƞ͟ິ'͓👁️‍🗨️  𖣴 𝕭ິ︩︪𝐨̸ȶ 🪭"
_BOLD_DIGITS = ["𝟎", "𝟏", "𝟐", "𝟑", "𝟒", "𝟓", "𝟔", "𝟕", "𝟖", "𝟗"]


def _bold_num(number: int) -> str:
    return "".join(_BOLD_DIGITS[int(ch)] if ch.isdigit() else ch for ch in str(number))


def _norm_cat(raw: str) -> str:
    category = (raw or "عام").strip()
    return CAT_MERGE.get(category, category)


def _perm_label(meta: dict) -> str:
    if meta.get("admin_only"):
        return "أدمن البوت"
    return "الجميع"


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    volatile: dict = {}

    def category_map() -> tuple[dict[str, list[str]], list[str]]:
        cats: dict[str, list[str]] = {}
        for meta in commands.registry.values():
            cat = _norm_cat(meta["category"])
            cats.setdefault(cat, []).append(meta["name"])
        ordered = [name for name, _emoji in CAT_ORDER if name in cats]
        ordered += [name for name in cats if name not in CAT_EMOJI]
        return cats, ordered

    def emoji_for(cat: str, extra_index: int) -> str:
        if cat in CAT_EMOJI:
            return CAT_EMOJI[cat]
        return EXTRA_EMOJIS[extra_index % len(EXTRA_EMOJIS)]

    async def show_categories(ctx: BotContext, cats: dict, ordered: list[str]) -> None:
        lines = [HEADER, ""]
        cat_index: list[str] = []
        extra = 0
        total = 0
        for cat in ordered:
            names = cats.get(cat) or []
            if not names:
                continue
            total += len(names)
            emoji = emoji_for(cat, extra)
            if cat not in CAT_EMOJI:
                extra += 1
            cat_index.append(cat)
            num = len(cat_index)
            lines.append(
                f"≼{_bold_num(num)}≽ ⥽ ꐾ̷̷̸'ິ {cat} ↴̶ ໋{emoji}  · {len(names)} أمر"
            )
        lines += [
            "",
            f"📊 {total} أمر · {len(cat_index)} فئة",
            "↩️ رد برقم الفئة لعرض أوامرها",
            f"💡 {commands.prefix}اوامر أمر [اسم] — تفاصيل أمر",
        ]
        result = await ctx.reply("\n".join(lines))
        message_id = sent_message_id(result)
        if message_id:
            bot._replies.register(
                message_id,
                author=ctx.event.sender_id,
                thread_id=str(ctx.event.target),
                kind="help",
                data={"cat_index": cat_index, "cats": cats},
            )

    @commands.command(
        "help",
        aliases=("اوامر", "cmds", "commands", "أوامر", "الاوامر", "helpme", "h", "مساعدة"),
        admin_only=False,
        category="عام",
        description="عرض فئات الأوامر — رد برقم الفئة لعرض أوامرها",
        usage="اوامر | اوامر أمر [اسم]",
    )
    async def on_help(ctx: BotContext) -> None:
        if not commands.registry:
            await ctx.reply("⚠️ لم تُحمَّل الأوامر بعد. انتظر لحظة وأعد المحاولة.")
            return

        if ctx.args and ctx.args[0] in ("أمر", "cmd", "info"):
            search = " ".join(ctx.args[1:]).strip().lower()
            if not search:
                await ctx.reply(f"ℹ️ مثال: {commands.prefix}اوامر أمر ping")
                return
            found = None
            for meta in commands.registry.values():
                names = [meta["name"].lower()] + [a.lower() for a in meta["aliases"]]
                if search in names:
                    found = meta
                    break
            if found is None:
                await ctx.reply(f'❌ الأمر "{" ".join(ctx.args[1:])}" غير موجود.')
                return
            lines = [
                HEADER,
                "",
                f"📋 {found['name']}",
                f"📝 الوصف: {found.get('description') or '—'}",
                f"🔤 الاستخدام: {commands.prefix}{found.get('usage') or found['name']}",
                f"🏷️ الفئة: {_norm_cat(found.get('category') or '—')}",
                f"🔐 الصلاحية: {_perm_label(found)}",
            ]
            if found.get("aliases"):
                lines.append(f"🔗 البدائل: {', '.join(found['aliases'])}")
            await ctx.reply("\n".join(lines))
            return

        cats, ordered = category_map()
        await show_categories(ctx, cats, ordered)

    @commands.reply_handler("help")
    async def on_help_reply(ctx: BotContext, session: dict) -> None:
        data = session["data"]
        cat_index: list[str] = data.get("cat_index") or []
        cats: dict = data.get("cats") or {}
        text = ctx.event.text.strip()
        try:
            num = int(text)
        except ValueError:
            num = 0
        if num < 1 or num > len(cat_index):
            await ctx.reply(
                f"⚠️ ابعث رقم بين 1 و {len(cat_index)} لعرض أوامر الفئة."
            )
            return
        cat = cat_index[num - 1]
        names = cats.get(cat) or []
        emoji = CAT_EMOJI.get(cat, "🌀")
        lines = [
            HEADER,
            "",
            f"≼{_bold_num(num)}≽ ⥽ ꐾ̷̷̸'ິ {cat} ↴̶ ໋{emoji}",
            "",
            *[f"  • {commands.prefix}{name}" for name in names],
            "",
            f"💡 {commands.prefix}اوامر أمر [اسم] — تفاصيل أمر",
            "↩️ رد برقم آخر للتنقل بين الفئات",
        ]
        result = await ctx.reply("\n".join(lines))
        message_id = sent_message_id(result)
        if message_id:
            bot._replies.register(
                message_id,
                author=ctx.event.sender_id,
                thread_id=str(ctx.event.target),
                kind="help",
                data={"cat_index": cat_index, "cats": cats},
            )
