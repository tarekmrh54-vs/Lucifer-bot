"""cp - interactive control panel (reply-driven menus).

Ported from the old Djamel-Fca ``cp.js`` panel: main menu -> message requests,
groups, DM management and systems overview, with per-group actions for the
engine, name lock, nickname locks/protection and group image.
"""

from __future__ import annotations

import asyncio
import random
import re

from fbchat_v2 import BotContext, MessengerBot

from lucifer_engine.auto_engine import format_delay, parse_engine_args

from . import CommandRegistrar, bot_session, sent_message_id
from .groupimg import download_image

_SESSIONS: dict[str, dict] = {}


def _text(value: object, max_len: int = 120) -> str:
    return " ".join(str(value if value is not None else "").split())[:max_len]


def _target(value: object):
    text = str(value or "")
    return int(text) if text.isdigit() else text


def _panel_prompt(title: str, options=(), footer: str = "↩️ رد بالرقم لاختيار ما تريد") -> str:
    rows = [title, "━━━━━━━━━━━━━━━"]
    rows.extend(options)
    rows += ["━━━━━━━━━━━━━━━", footer]
    return "\n".join(rows)


async def _fetch_threads(bot: MessengerBot) -> list[dict]:
    session = bot_session(bot)
    if session is None:
        return []
    try:
        from fbchat_v2._features._thread import _all_thread_data

        result = await _all_thread_data.func(session)
        data_get = str(result.get("dataGet") or "")
        threads = []
        listing = result.get("dataAllThread") or {}
        for tid, name in zip(
            listing.get("threadIDList") or [], listing.get("threadNameList") or []
        ):
            info = await _all_thread_data.features(data_get, tid, "threadInfomation")
            # Prefer explicit thread type metadata. A normal one-to-one DM
            # has two members (the account and its contact), so memberCount>1
            # incorrectly classifies every DM as a group.
            is_group = False
            if isinstance(info, dict):
                explicit = info.get("isGroup", info.get("is_group"))
                raw_type = info.get("threadType", info.get("thread_type", info.get("type")))
                if isinstance(explicit, bool):
                    is_group = explicit
                elif str(raw_type).lower() in {"2", "group", "group_thread"}:
                    is_group = True
                elif str(raw_type).lower() in {"1", "user", "direct", "dm"}:
                    is_group = False
                else:
                    try:
                        is_group = int(info.get("memberCount") or 0) > 2
                    except (TypeError, ValueError):
                        is_group = False
            threads.append(
                {
                    "threadID": str(tid),
                    "name": _text(name or "مجموعة بلا اسم", 50),
                    "isGroup": is_group,
                }
            )
        return threads
    except Exception:
        return []


async def _fetch_requests(bot: MessengerBot) -> list[dict]:
    session = bot_session(bot)
    if session is None:
        return []
    try:
        from fbchat_v2._messaging import _message_requests

        result = await _message_requests.func(session)
        data = result.get("data") or {}
        requests = []
        for key in sorted(k for k in data if str(k).isdigit()):
            entry = data[key]
            if isinstance(entry, dict) and entry.get("senderID"):
                requests.append(
                    {
                        "senderID": str(entry["senderID"]),
                        "snippet": _text(entry.get("snippet") or "", 60),
                    }
                )
        return requests
    except Exception:
        return []


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    prefix = commands.prefix

    # -- typing bubble ------------------------------------------------------------
    async def start_typing(session: dict, event) -> None:
        protection = getattr(bot, "_protection", None)
        if protection is not None and protection.is_sleeping():
            return
        if event.e2ee:
            return
        try:
            await bot.send_typing(
                _target(session["threadID"]),
                is_typing=True,
                is_group=bool(session.get("isGroup")),
                thread_type=2 if session.get("isGroup") else 1,
            )
            session["typing"] = True
        except Exception:
            return
        humanizer = getattr(bot, "_humanizer", None)
        bounds = [500, 3000]
        if humanizer is not None:
            raw = humanizer.config.get("reactDelayMs") or bounds
            bounds = [int(raw[0]), int(raw[-1])]
        await asyncio.sleep(random.uniform(bounds[0], bounds[1]) / 1000)

    async def stop_typing(session: dict) -> None:
        if not session.get("typing"):
            return
        session["typing"] = False
        try:
            await bot.send_typing(
                _target(session["threadID"]),
                is_typing=False,
                is_group=bool(session.get("isGroup")),
                thread_type=2 if session.get("isGroup") else 1,
            )
        except Exception:
            pass

    # -- sending ---------------------------------------------------------------------
    async def send_panel(session: dict, body: str) -> None:
        await stop_typing(session)
        result = await bot.send_text(_target(session["threadID"]), body)
        session["botMessageID"] = sent_message_id(result)
        if session["botMessageID"]:
            bot._replies.register(
                session["botMessageID"],
                author=session["senderID"],
                thread_id=session["threadID"],
                kind="cp",
                data={},
            )

    def main_panel_text(is_group: bool) -> str:
        return _panel_prompt(
            "💬 إدارة المحادثات",
            [
                "1 - طلبات المراسلة",
                "2 - الغروبات الحالية",
                (
                    "3 - إدارة المحادثة الخاصة مع البوت"
                    if is_group
                    else "3 - إدارة هذه المحادثة الخاصة"
                ),
                "4 - ملخص الأنظمة في هذه المحادثة",
            ],
        )

    async def show_main(session: dict) -> None:
        session["step"] = "main"
        session["selected"] = None
        await send_panel(session, main_panel_text(bool(session.get("isGroup"))))

    async def show_groups(session: dict) -> None:
        threads = await _fetch_threads(bot)
        groups = [t for t in threads if t["isGroup"]][:25]
        if not groups:
            await send_panel(
                session,
                _panel_prompt(
                    "👥 الغروبات الحالية",
                    ["لا توجد مجموعات في قائمة المحادثات."],
                    "↩️ رد 0 للعودة",
                ),
            )
            return
        session["step"] = "group_list"
        session["list"] = groups
        options = [
            f"{i + 1} - {g['name']} | ID: {g['threadID']}"
            for i, g in enumerate(groups)
        ]
        options.append("0 - رجوع")
        await send_panel(session, _panel_prompt("👥 الغروبات الحالية", options))

    async def show_dm_list(session: dict) -> None:
        threads = await _fetch_threads(bot)
        dms = [t for t in threads if not t["isGroup"]][:25]
        if not dms:
            await send_panel(
                session,
                _panel_prompt(
                    "💬 المحادثات الخاصة",
                    ["لا توجد محادثات خاصة في صندوق الوارد."],
                    "↩️ رد 0 للعودة",
                ),
            )
            return
        session["step"] = "dm_list"
        session["list"] = dms
        options = [
            f"{i + 1} - 👤 {d['name']} | ID: {d['threadID']}"
            for i, d in enumerate(dms)
        ]
        options.append("0 - رجوع")
        await send_panel(session, _panel_prompt("💬 المحادثات الخاصة", options))

    def dm_target(session: dict) -> str:
        selected = session.get("selected") or {}
        if selected.get("threadID") and selected.get("isGroup") is False:
            return str(selected["threadID"])
        return str(session["threadID"])

    async def show_dm_menu(session: dict, status: str = "") -> None:
        session["step"] = "dm_menu"
        tid = dm_target(session)
        engine_state = bot._engine_manager.state(tid)
        engine_on = bool(engine_state and engine_state.get("enabled"))
        dm_nick = bot._group_locks.dm_nick_state(tid)
        await send_panel(
            session,
            _panel_prompt(
                "💬 إدارة المحادثة الخاصة: "
                + str((session.get("selected") or {}).get("name") or tid),
                [
                    status,
                    "Engine: "
                    + (
                        f"🟢 مفعّل — {_text(engine_state.get('message'), 60)}"
                        if engine_on
                        else "⚫ غير مفعّل"
                    ),
                    "قفل ألقاب DM: "
                    + (f"🟢 {dm_nick['nickname']}" if dm_nick else "⚫ غير مفعّل"),
                    "1 - حالة Engine",
                    "2 - تفعيل Engine بإعداد كامل",
                    "3 - إيقاف Engine",
                    "4 - حالة قفل الألقاب",
                    "5 - تفعيل قفل الألقاب في هذه المحادثة",
                    "6 - إيقاف قفل الألقاب في هذه المحادثة",
                    "0 - رجوع",
                ],
                "↩️ رد بالرقم لاختيار ما تريد | اغلاق للإغلاق",
            ),
        )

    async def show_requests(session: dict) -> None:
        requests = await _fetch_requests(bot)
        if not requests:
            await send_panel(
                session,
                _panel_prompt(
                    "📨 طلبات المراسلة",
                    ["لا توجد طلبات مراسلة معلّقة."],
                    "↩️ رد 0 للعودة",
                ),
            )
            return
        session["step"] = "request_list"
        session["list"] = requests
        options = [
            f"{i + 1} - 👤 {_text(r['snippet'] or r['senderID'], 50)}"
            for i, r in enumerate(requests)
        ]
        options.append("0 - قبول جميع الطلبات")
        await send_panel(
            session,
            _panel_prompt(f"📨 طلبات المراسلة ({len(requests)})", options),
        )

    async def show_group_actions(session: dict, status: str = "") -> None:
        selected = session["selected"]
        tid = str(selected["threadID"])
        session["step"] = "group_action"
        engine_state = bot._engine_manager.state(tid)
        nm_state = bot._group_locks.nm_state(tid)
        nick_state = bot._group_locks.nicknames_state(tid)
        cp_status = bot._control_state.get_status(tid)
        nick_lock = cp_status.get("nicknameLock")
        options = [
            status,
            "⚙️ Engine: " + ("🟢 مفعّل" if engine_state and engine_state.get("enabled") else "⚫ متوقف"),
            "🔒 NM: " + (f"🟢 {nm_state['groupName']}" if nm_state else "⚫ متوقف"),
            "🏷️ Nicknames: "
            + (f"🟢 {nick_state['nickname']}" if nick_state and nick_state.get("enabled") else "⚫ متوقف"),
            "🔐 قفل الكنية: "
            + (
                ("البوت — " if nick_lock["scope"] == "bot" else "الجميع — ")
                + _text(nick_lock["nickname"], 35)
                if nick_lock
                else "⚫ متوقف"
            ),
            "🖼️ GroupImg: " + ("🟢 مقفول" if bot._groupimg_store.is_locked(tid) else "⚫ متوقف"),
            "🛡️ حماية الكنيات: " + ("🟢 مفعّلة" if cp_status.get("nicknameProtection") else "⚫ متوقفة"),
            "1 - تفعيل Engine (إعداد كامل)",
            "2 - إيقاف Engine",
            "3 - إرسال رسالة للمجموعة",
            "4 - إخراج البوت من المجموعة",
            "5 - قفل اسم المجموعة",
            "6 - قفل كنية البوت",
            "7 - تغيير لقب عضو مرة واحدة (منشن أو ID)",
            "8 - قفل كنيات الجميع",
            "9 - قفل صورة المجموعة",
            "10 - حماية الكنيات الحالية",
        ]
        await send_panel(
            session,
            _panel_prompt(
                f"👥 إدارة المجموعة: {selected['name']}\n🆔 {tid}",
                [line for line in options if line],
                "↩️ رد بالرقم لاختيار ما تريد | 0 - رجوع",
            ),
        )

    def split_query(text: str) -> list[str]:
        normalized = re.sub(r"^t(?=\s)", "-t", text.strip(), flags=re.I)
        return [token.strip('"') for token in re.findall(r'(?:[^\s"]+|"[^"]*")+', normalized)]

    # -- reply handling -----------------------------------------------------------------
    @commands.reply_handler("cp")
    async def on_cp_reply(ctx: BotContext, reply_session: dict) -> None:
        event = ctx.event
        session = _SESSIONS.get(str(event.sender_id))
        if not session or str(session["threadID"]) != str(event.target):
            return
        if str(event.reply_to_id) != str(session.get("botMessageID") or ""):
            return
        await start_typing(session, event)
        try:
            await handle_panel_reply(ctx, session)
        finally:
            await stop_typing(session)

    async def handle_panel_reply(ctx: BotContext, session: dict) -> None:
        event = ctx.event
        text = (event.text or "").strip()
        if not text:
            return
        if text.lower() in ("اغلاق", "close"):
            _SESSIONS.pop(str(event.sender_id), None)
            await ctx.reply("✅ تم إغلاق لوحة التحكم.")
            return

        step = session.get("step", "main")
        if text == "0" and step not in ("main", "request_list"):
            if step == "group_action":
                await show_groups(session)
            elif step in ("group_list", "dm_list"):
                session["selected"] = None
                await show_main(session)
            elif step in ("request_action", "request_accept_msg"):
                await show_requests(session)
            elif step in ("dm_menu", "dm_engine_query", "dm_nick_query"):
                if session.get("dmBack") == "list" and session.get("isGroup"):
                    await show_dm_list(session)
                else:
                    await show_main(session)
            elif session.get("selected") and session["selected"].get("isGroup") is False:
                await show_main(session)
            elif session.get("selected"):
                await show_group_actions(session)
            else:
                await show_main(session)
            return

        if step == "main":
            if text == "1":
                await show_requests(session)
            elif text == "2":
                try:
                    await show_groups(session)
                except Exception as error:
                    await send_panel(session, f"❌ تعذّر جلب المجموعات: {_text(error, 120)}")
            elif text == "3":
                if session.get("isGroup"):
                    session["dmBack"] = "list"
                    try:
                        await show_dm_list(session)
                    except Exception as error:
                        await send_panel(
                            session,
                            f"❌ تعذّر جلب المحادثات الخاصة: {_text(error, 120)}",
                        )
                else:
                    session["dmBack"] = "main"
                    session["selected"] = {
                        "threadID": str(event.target),
                        "name": "هذه المحادثة الخاصة",
                        "isGroup": False,
                    }
                    await show_dm_menu(session)
            elif text == "4":
                tid = str(event.target)
                engine_state = bot._engine_manager.state(tid)
                nm_state = bot._group_locks.nm_state(tid)
                nick_state = bot._group_locks.nicknames_state(tid)
                active = lambda s: bool(s and s.get("enabled"))
                await send_panel(
                    session,
                    "🧭 حالة الأنظمة في "
                    + tid
                    + "\nEngine: "
                    + ("🟢" if active(engine_state) else "⚫")
                    + "\nNM: "
                    + ("🟢" if active(nm_state) else "⚫")
                    + "\nNicknames: "
                    + ("🟢" if active(nick_state) else "⚫")
                    + "\nDM Nicknames: "
                    + ("🟢" if bot._group_locks.dm_nick_state(tid) else "⚫")
                    + "\n0 — رجوع",
                )
                session["step"] = "main"
            else:
                await send_panel(session, "⚠️ اختر 1 أو 2 أو 3 أو 4، أو اكتب اغلاق.")
            return

        if step in ("dm_list", "group_list"):
            items = session.get("list") or []
            try:
                index = int(text) - 1
            except ValueError:
                index = -1
            if index < 0 or index >= len(items):
                await send_panel(
                    session, "❌ رقم غير صحيح. أرسل رقماً من القائمة أو 0 للعودة."
                )
                return
            session["selected"] = items[index]
            if step == "dm_list":
                session["dmBack"] = "list"
                await show_dm_menu(session)
            else:
                await show_group_actions(session)
            return

        if step == "request_list":
            items = session.get("list") or []
            if text == "0":
                accepted = failed = 0
                for request in items:
                    try:
                        await bot.send_text(_target(request["senderID"]), ".")
                        accepted += 1
                    except Exception:
                        failed += 1
                session["step"] = "main"
                await send_panel(
                    session,
                    "📬 اكتملت معالجة الطلبات.\n"
                    f"تمت محاولة قبول: {accepted}\nفشل: {failed}\n\n"
                    + main_panel_text(bool(session.get("isGroup"))),
                )
                return
            try:
                index = int(text) - 1
            except ValueError:
                index = -1
            if index < 0 or index >= len(items):
                await send_panel(session, "❌ رقم طلب غير صحيح.")
                return
            session["selected"] = items[index]
            session["step"] = "request_action"
            await send_panel(
                session,
                "📨 "
                + _text(session["selected"].get("snippet") or session["selected"]["senderID"], 50)
                + "\n1 — قبول الطلب وإرسال نقطة واحدة\n2 — رفض وحذف الطلب\n3 — إرسال رسالة مخصصة ثم قبول\n0 — رجوع",
            )
            return

        if step == "request_action":
            selected = session["selected"]
            if text == "1":
                try:
                    await bot.send_text(_target(selected["senderID"]), ".")
                    await send_panel(
                        session, "✅ تمت محاولة قبول الطلب وإرسال نقطة واحدة."
                    )
                except Exception as error:
                    await send_panel(session, f"❌ فشل قبول الطلب: {_text(error, 120)}")
            elif text == "2":
                await send_panel(
                    session, "❌ حذف الطلب غير متاح في هذه النسخة (لا يوجد API حذف)."
                )
            elif text == "3":
                session["step"] = "request_accept_msg"
                await send_panel(
                    session, "✏️ أرسل الرسالة التي تريد إرسالها بعد قبول الطلب."
                )
            else:
                await send_panel(session, "⚠️ اختر 1 أو 2 أو 3 أو 0.")
            return

        if step == "request_accept_msg":
            selected = session["selected"]
            try:
                await bot.send_text(_target(selected["senderID"]), text or "مرحباً! 👋")
                await send_panel(session, "✅ تم قبول الطلب وإرسال الرسالة المخصصة.")
            except Exception as error:
                await send_panel(
                    session,
                    f"❌ تعذّر قبول الطلب أو إرسال الرسالة: {_text(error, 120)}",
                )
            return

        if step == "group_action":
            tid = str(session["selected"]["threadID"])
            prompts = {
                "1": ("engine_query", "⚙️ أرسل إعداد Engine كاملاً. مثال: t r 45s-2m -m مرحباً -f إلى اللقاء."),
                "3": ("group_message", "✉️ أرسل نص الرسالة للمجموعة."),
                "4": ("leave_confirm", "⚠️ أرسل نعم لتأكيد إخراج البوت من المجموعة أو لا للإلغاء."),
                "5": ("group_set_name", "🔒 أرسل الاسم المراد تثبيته، أو ايقاف لإلغاء القفل."),
                "6": ("group_lock_bot_nick", "🏷️ أرسل كنية البوت، أو ايقاف لإلغاء القفل."),
                "7": ("group_set_user_nick", "أرسل منشن العضو والكنية، أو ID العضو ثم مسافة ثم الكنية."),
                "8": ("group_lock_all_nick", "🏷️ أرسل كنية/قالب الجميع ({name} و{index} و{id} مدعومة)، أو ايقاف."),
                "9": ("group_img_action", "🖼️ قفل صورة المجموعة\n1 — الحالة\n2 — إيقاف\n3 — تعيين رابط صورة\n0 — رجوع"),
            }
            if text == "2":
                state = bot._engine_manager.state(tid)
                was = bool(state and state.get("enabled"))
                bot._engine_manager.stop(tid)
                await show_group_actions(
                    session, "✅ تم إيقاف Engine." if was else "⚠️ Engine غير مفعّل في هذه المجموعة."
                )
            elif text == "10":
                try:
                    if bot._control_state.get_status(tid).get("nicknameProtection"):
                        bot._control_state.stop_nickname_protection(tid)
                        await show_group_actions(session, "🔓 تم إيقاف حماية الكنيات.")
                    else:
                        count = await bot._control_state.set_nickname_protection(tid)
                        await show_group_actions(
                            session, f"🛡️ تم حفظ وحماية {count} كنية."
                        )
                except Exception as error:
                    await show_group_actions(session, f"❌ {_text(error, 120)}")
            elif text in prompts:
                session["step"] = prompts[text][0]
                await send_panel(session, prompts[text][1])
            else:
                await send_panel(session, "⚠️ اختر رقماً من 1 إلى 10 أو 0 للعودة.")
            return

        if step == "group_set_name":
            tid = str(session["selected"]["threadID"])
            if re.match(r"^(ايقاف|إيقاف|off)$", text, re.I):
                bot._group_locks.stop_nm(tid)
                bot._control_state.stop_name_lock(tid)
                await show_group_actions(session, "🔓 تم إيقاف قفل الاسم.")
                return
            try:
                await bot._group_locks.start_nm(tid, text)
                bot._control_state.set_name_lock(tid, text)
                await bot._set_title_fn(tid, text)
                await show_group_actions(session, "🔒 تم تفعيل قفل الاسم.")
            except Exception as error:
                await show_group_actions(session, f"⚠️ {_text(error, 120)}")
            return

        if step in ("group_lock_bot_nick", "group_lock_all_nick"):
            tid = str(session["selected"]["threadID"])
            scope = "bot" if step == "group_lock_bot_nick" else "all"
            if re.match(r"^(ايقاف|إيقاف|off)$", text, re.I):
                lock = bot._control_state.get_status(tid).get("nicknameLock")
                if lock and lock.get("scope") == scope:
                    bot._control_state.stop_nickname_lock(tid)
                await show_group_actions(session, "🔓 تم إيقاف قفل الكنية.")
                return
            try:
                await bot._control_state.set_nickname_lock(tid, scope, text)
                await show_group_actions(session, "🔒 تم تفعيل قفل الكنية.")
            except Exception as error:
                await show_group_actions(session, f"❌ {_text(error, 120)}")
            return

        if step == "group_set_user_nick":
            tid = str(session["selected"]["threadID"])
            mention = re.search(r"@(\d{5,})", text)
            by_id = re.match(r"^(\d{5,})\s+(.+)$", text)
            uid = mention.group(1) if mention else (by_id.group(1) if by_id else "")
            nickname = (
                by_id.group(2).strip()
                if by_id
                else re.sub(r"@\S+", "", text).strip()
            )
            if not uid or not nickname:
                await send_panel(
                    session, "❌ استخدم منشن العضو والكنية أو ID الكنية."
                )
                return
            try:
                await bot._change_nickname_fn(tid, uid, nickname)
                await show_group_actions(session, "✅ تم تغيير لقب العضو مرة واحدة.")
            except Exception as error:
                await show_group_actions(session, f"❌ {_text(error, 120)}")
            return

        if step == "group_img_action":
            tid = str(session["selected"]["threadID"])
            if text == "1":
                await send_panel(
                    session,
                    "✅ صورة المجموعة مقفولة."
                    if bot._groupimg_store.is_locked(tid)
                    else "⚫ لا يوجد قفل صورة لهذه المجموعة.",
                )
            elif text == "2":
                bot._groupimg_store.clear_lock(tid)
                await show_group_actions(session, "🔓 تم إيقاف قفل صورة المجموعة.")
            elif text == "3":
                session["step"] = "group_img_url"
                await send_panel(
                    session, "أرسل رابط الصورة المباشر لتعيين قفل صورة المجموعة."
                )
            else:
                await show_group_actions(session)
            return

        if step == "group_img_url":
            tid = str(session["selected"]["threadID"])
            image_bytes = None
            if text.startswith(("http://", "https://")):
                try:
                    image_bytes = await download_image(text)
                except Exception as error:
                    await send_panel(session, f"❌ {_text(error, 120)}")
                    return
            if image_bytes is None:
                for attachment in event.attachments or ():
                    if attachment.type in ("image", "photo"):
                        try:
                            image_bytes = await bot.download_attachment(attachment)
                        except Exception:
                            image_bytes = None
                        break
            if not image_bytes:
                await send_panel(
                    session, "❌ أرسل رابط صورة مباشر أو أرفق صورة مع الرد."
                )
                return
            bot._groupimg_store.set_lock(tid, image_bytes)
            try:
                await bot._set_group_image_fn(tid, image_bytes)
                await show_group_actions(session, "✅ تم قفل صورة المجموعة وتم تطبيقها.")
            except Exception as error:
                await show_group_actions(
                    session,
                    f"⚠️ تم حفظ قفل صورة المجموعة، لكن فشل تطبيقها الآن: {_text(error, 120)}",
                )
            return

        if step == "engine_query":
            tid = str(session["selected"]["threadID"])
            tokens = split_query(text)
            if not tokens:
                await send_panel(session, "❌ إعداد Engine فارغ.")
                return
            parsed = parse_engine_args("on " + text)
            if parsed.get("error") or not parsed.get("message"):
                await send_panel(session, f"❌ {parsed.get('error') or 'إعداد غير صالح'}")
                return
            config = dict(parsed["config"])
            config["isGroup"] = bool(session["selected"].get("isGroup"))
            await bot._engine_manager.start(tid, parsed["message"], config)
            await show_group_actions(session, "✅ تم تفعيل Engine.")
            return

        if step == "group_message":
            tid = str(session["selected"]["threadID"])
            try:
                await bot.send_text(_target(tid), text)
                await show_group_actions(session, "✅ تم إرسال الرسالة.")
            except Exception as error:
                await show_group_actions(
                    session, f"❌ فشل إرسال الرسالة: {_text(error, 120)}"
                )
            return

        if step == "leave_confirm":
            tid = str(session["selected"]["threadID"])
            if text.lower() in ("نعم", "yes"):
                try:
                    await bot._leave_group_fn(tid)
                    await send_panel(session, "✅ تم طلب إخراج البوت من المجموعة.")
                except Exception as error:
                    await show_group_actions(
                        session, f"❌ فشل إخراج البوت: {_text(error, 100)}"
                    )
            else:
                await show_group_actions(session, "❎ تم إلغاء العملية.")
            return

        if step == "dm_menu":
            tid = dm_target(session)
            engine_state = bot._engine_manager.state(tid)
            active = bool(engine_state and engine_state.get("enabled"))
            if text == "1":
                await send_panel(
                    session,
                    "💬 Engine DM ("
                    + tid
                    + "): "
                    + (
                        f"🟢 مفعّل — {_text(engine_state.get('message'), 100)}"
                        if active
                        else "⚫ غير مفعّل"
                    )
                    + "\nأرسل 0 للعودة.",
                )
            elif text == "2":
                session["step"] = "dm_engine_query"
                await send_panel(
                    session,
                    "أرسل إعداد Engine كاملاً: t r 45s-2m -m مرحباً -f إلى اللقاء",
                )
            elif text == "3":
                if active:
                    bot._engine_manager.stop(tid)
                await show_dm_menu(
                    session,
                    "✅ تم إيقاف Engine DM." if active else "⚠️ لا يوجد Engine في هذه المحادثة.",
                )
            elif text == "4":
                lock = bot._group_locks.dm_nick_state(tid)
                await send_panel(
                    session,
                    f"🔒 قفل الألقاب في DM مفعّل: {lock['nickname']}"
                    if lock
                    else "🔓 قفل الألقاب في DM غير مفعّل.",
                )
            elif text == "5":
                session["step"] = "dm_nick_query"
                await send_panel(
                    session,
                    "أرسل اللقب الذي تريد قفله، أو اكتب current لاستخدام اللقب الحالي.",
                )
            elif text == "6":
                stopped = await bot._group_locks.stop_dm_nick_lock(tid)
                await send_panel(
                    session,
                    "✅ تم إيقاف قفل الألقاب في هذه المحادثة الخاصة."
                    if stopped
                    else "⚠️ لا يوجد قفل ألقاب مفعّل هنا.",
                )
            else:
                await send_panel(session, "⚠️ اختر 1 أو 2 أو 3 أو 4 أو 5 أو 6 أو 0.")
            return

        if step == "dm_nick_query":
            tid = dm_target(session)
            try:
                nickname = None if text.lower() == "current" else text
                lock = await bot._group_locks.start_dm_nick_lock(tid, nickname)
                await show_dm_menu(
                    session,
                    f"✅ تم تفعيل قفل الألقاب في DM على: {_text(lock['nickname'], 100)}",
                )
            except Exception as error:
                await send_panel(
                    session, f"❌ تعذّر تفعيل قفل الألقاب: {_text(error, 140)}"
                )
            return

        if step == "dm_engine_query":
            tid = dm_target(session)
            parsed = parse_engine_args("on " + text)
            if parsed.get("error") or not parsed.get("message"):
                await send_panel(
                    session, f"❌ {parsed.get('error') or 'إعداد Engine غير صالح'}"
                )
                return
            config = dict(parsed["config"])
            config["isGroup"] = False
            await bot._engine_manager.start(tid, parsed["message"], config)
            await show_dm_menu(session, f"✅ تم تفعيل Engine DM ({tid}).")
            return

    # -- command ---------------------------------------------------------------------------
    @commands.command(
        "cp",
        aliases=("control", "التحكم", "panel"),
        category="إدارة البوت",
        description="لوحة تحكم البوت",
        usage="cp",
    )
    async def on_cp(ctx: BotContext) -> None:
        sub = str(ctx.args[0] if ctx.args else "menu").lower()
        event = ctx.event
        tid = str(event.target)

        if sub == "help":
            await ctx.reply(
                "🛠️ لوحة التحكم (CP)\n"
                "\n"
                "الأقسام:\n"
                "1. نظرة عامة على حالة الأنظمة\n"
                "2. Engine (المحرك)\n"
                "3. NM (قفل الاسم)\n"
                "4. Nicknames (الألقاب)\n"
                "5. المحادثات الخاصة (DM)\n"
                "6. إدارة المجموعات\n"
                "\n"
                "الأوامر:\n"
                f"{prefix}cp overview                       - ملخص حالة الأنظمة في المحادثة الحالية\n"
                f"{prefix}cp groups                         - عرض المجموعات التي يشارك فيها البوت\n"
                f"{prefix}cp engine status [threadID]\n"
                f"{prefix}cp engine on [threadID] <query>   (مثال: {prefix}cp engine on -t r 45s-2m -m hi -f bye)\n"
                f"{prefix}cp engine off [threadID]\n"
                f"{prefix}cp nm on <name> | {prefix}cp nm off\n"
                f"{prefix}cp nick on <nickname> | {prefix}cp nick off\n"
                f"{prefix}cp dm engine status|on <query>|off\n"
                f"{prefix}cp dm nicklock status|on|off\n"
                "\n"
                "ملاحظة: أضف threadID لإدارة محرك محادثة أخرى."
            )
            return

        if sub in ("", "menu"):
            if event.e2ee:
                is_group = str(event.target).endswith("@g.us")
            else:
                is_group = int(event.thread_type or 0) in {2, 3, 8, 11, 16, 18, 19, 22, 23, 24, 25, 26, 200}
            session = {
                "senderID": str(event.sender_id),
                "threadID": tid,
                "isGroup": bool(is_group),
                "step": "main",
                "botMessageID": None,
                "typing": False,
            }
            _SESSIONS[str(event.sender_id)] = session
            await send_panel(session, main_panel_text(session["isGroup"]))
            return

        if sub in ("overview", "status", "الحالة"):
            engine_state = bot._engine_manager.state(tid)
            nm_state = bot._group_locks.nm_state(tid)
            nick_state = bot._group_locks.nicknames_state(tid)
            active = lambda s: bool(s and s.get("enabled"))
            await ctx.reply(
                f"🧭 حالة الأنظمة في {tid}\n"
                f"⚙️ Engine: {'🟢 مفعّل' if active(engine_state) else '⚫ غير مفعّل'}\n"
                f"🔒 NM: {'🟢 مفعّل' if active(nm_state) else '⚫ غير مفعّل'}"
                + (f" — {nm_state['groupName']}" if active(nm_state) and nm_state.get("groupName") else "")
                + f"\n🏷️ Nicknames: {'🟢 مفعّل' if active(nick_state) else '⚫ غير مفعّل'}"
                + (f" — {nick_state['nickname']}" if active(nick_state) and nick_state.get("nickname") else "")
                + f"\n🔒 DM Nicknames: {'🟢 مفعّل' if bot._group_locks.dm_nick_state(tid) else '⚫ غير مفعّل'}"
                + f"\nنوع المحادثة: {'مجموعة' if int(event.thread_type or 0) == 2 else 'خاصة'}"
            )
            return

        if sub in ("groups", "group", "المجموعات"):
            try:
                threads = await _fetch_threads(bot)
                groups = [t for t in threads if t["isGroup"]]
                if not groups:
                    await ctx.reply("⚠️ لم يتم العثور على مجموعات.")
                    return
                msg = f"📋 المجموعات ({len(groups)}):\n"
                for i, group in enumerate(groups[:40], 1):
                    msg += f"{i}. {group['name']}  —  {group['threadID']}\n"
                msg += f"\nاستخدم threadID مع {prefix}cp engine ... لإدارة مجموعة محددة."
                await ctx.reply(msg)
            except Exception as error:
                await ctx.reply(f"❌ فشل جلب المجموعات: {_text(error, 120)}")
            return

        if sub == "engine":
            act = str(ctx.args[1] if len(ctx.args) > 1 else "").lower()
            target_thread = tid
            rest_start = 2
            if len(ctx.args) > 2 and str(ctx.args[2]).isdigit() and len(str(ctx.args[2])) >= 5:
                target_thread = str(ctx.args[2])
                rest_start = 3
            if act in ("status", ""):
                state = bot._engine_manager.state(target_thread)
                active = bool(state and state.get("enabled"))
                from lucifer_engine.auto_engine import status_delay

                await ctx.reply(
                    f"⚙️ المحرك ({target_thread}): {'✅ مفعّل' if active else '❌ معطّل/غير مفعل'}\n"
                    f"الرسالة: {state.get('message') if active and state else '-'}\n"
                    f"الفاصل: {status_delay(state) if active and state else '-'}\n"
                    f"النهاية: {state.get('finale') if active and state else '-'}"
                )
                return
            if act == "off":
                if not (bot._engine_manager.state(target_thread) or {}).get("enabled"):
                    await ctx.reply("⚠️ لا يوجد محرك مفعل في هذه المحادثة.")
                    return
                bot._engine_manager.stop(target_thread)
                await ctx.reply(f"✅ تم إيقاف المحرك في {target_thread}.")
                return
            if act == "on":
                raw = "on " + " ".join(ctx.args[rest_start:])
                parsed = parse_engine_args(raw, prefix=prefix)
                if parsed.get("error") or not parsed.get("message"):
                    await ctx.reply(
                        f"❌ {parsed.get('error') or 'إعداد Engine غير صالح'}"
                    )
                    return
                config = dict(parsed["config"])
                config["isGroup"] = (
                    event.thread_type == 2
                    if target_thread == tid
                    else await _is_group_thread(bot, target_thread)
                )
                await bot._engine_manager.start(
                    target_thread, parsed["message"], config
                )
                await ctx.reply(f"✅ تم تفعيل Engine في {target_thread}.")
                return
            await ctx.reply(f"❌ استخدام: {prefix}cp engine status|on <query>|off")
            return

        if sub == "nm":
            act = str(ctx.args[1] if len(ctx.args) > 1 else "").lower()
            if act == "off":
                was = bot._group_locks.nm_state(tid) is not None
                bot._group_locks.stop_nm(tid)
                bot._control_state.stop_name_lock(tid)
                await ctx.reply("✅ تم إيقاف NM." if was else "⚠️ معطّل أصلاً.")
                return
            if act == "on":
                name = " ".join(ctx.args[2:])
                if not name:
                    await ctx.reply("❌ أدخل الاسم.")
                    return
                await bot._group_locks.start_nm(tid, name)
                bot._control_state.set_name_lock(tid, name)
                try:
                    await bot._set_title_fn(tid, name)
                except Exception:
                    pass
                await ctx.reply(f"✅ NM مفعّل: {name}")
                return
            state = bot._group_locks.nm_state(tid)
            await ctx.reply(
                f"NM: {'✅' if state else '❌'} {(state or {}).get('groupName') or '-'}"
            )
            return

        if sub in ("nick", "nicknames"):
            act = str(ctx.args[1] if len(ctx.args) > 1 else "").lower()
            if act == "off":
                was = bool((bot._group_locks.nicknames_state(tid) or {}).get("enabled"))
                bot._group_locks.stop_nicknames(tid)
                await ctx.reply("✅ تم إيقاف الأسماء." if was else "⚠️ معطّل أصلاً.")
                return
            if act == "on":
                nickname = " ".join(ctx.args[2:])
                if not nickname:
                    await ctx.reply("❌ أدخل الاسم.")
                    return
                await bot._group_locks.start_nicknames(tid, nickname, 30_000)
                await ctx.reply(f"✅ الأسماء مفعّلة: {nickname}")
                return
            state = bot._group_locks.nicknames_state(tid)
            await ctx.reply(
                f"Nicknames: {'✅' if state and state.get('enabled') else '❌'} {(state or {}).get('nickname') or '-'}"
            )
            return

        if sub == "dm":
            area = str(ctx.args[1] if len(ctx.args) > 1 else "").lower()
            if area == "engine":
                act = str(ctx.args[2] if len(ctx.args) > 2 else "").lower()
                if act in ("status", ""):
                    state = bot._engine_manager.state(tid)
                    active = bool(state and state.get("enabled"))
                    await ctx.reply(
                        f"💬 المحرك (DM): {'✅ مفعّل' if active else '❌ معطّل/غير مفعل في هذه المحادثة'}\n"
                        f"الرسالة: {state.get('message') if active and state else '-'}"
                    )
                    return
                if act == "off":
                    if (bot._engine_manager.state(tid) or {}).get("enabled"):
                        bot._engine_manager.stop(tid)
                        await ctx.reply("✅ تم إيقاف محرك DM.")
                    else:
                        await ctx.reply("⚠️ لا يوجد محرك مفعل في هذه المحادثة.")
                    return
                if act == "on":
                    if await _is_group_thread(bot, tid):
                        await ctx.reply("❌ محرك DM يعمل في المحادثات الخاصة فقط.")
                        return
                    raw = "on " + " ".join(ctx.args[3:])
                    parsed = parse_engine_args(raw, prefix=prefix)
                    if parsed.get("error") or not parsed.get("message"):
                        await ctx.reply(
                            f"❌ {parsed.get('error') or 'إعداد Engine غير صالح'}"
                        )
                        return
                    config = dict(parsed["config"])
                    config["isGroup"] = False
                    await bot._engine_manager.start(tid, parsed["message"], config)
                    await ctx.reply("✅ تم تفعيل Engine DM.")
                    return
                await ctx.reply(f"❌ {prefix}cp dm engine status|on <query>|off")
                return
            if area == "nicklock":
                act = str(ctx.args[2] if len(ctx.args) > 2 else "status").lower()
                lock = bot._group_locks.dm_nick_state(tid)
                if act in ("status", ""):
                    await ctx.reply(
                        f"🔒 قفل ألقاب DM: ✅ {lock['nickname']}"
                        if lock
                        else "🔓 قفل ألقاب DM غير مفعّل."
                    )
                    return
                if act == "on":
                    nickname = " ".join(ctx.args[3:]).strip() or None
                    try:
                        started = await bot._group_locks.start_dm_nick_lock(tid, nickname)
                        await ctx.reply(
                            f"✅ تم تفعيل قفل ألقاب DM: {started['nickname']}"
                        )
                    except Exception as error:
                        await ctx.reply(
                            f"❌ تعذّر تفعيل قفل ألقاب DM: {_text(error, 140)}"
                        )
                    return
                if act == "off":
                    stopped = await bot._group_locks.stop_dm_nick_lock(tid)
                    await ctx.reply(
                        "✅ تم إيقاف قفل ألقاب DM."
                        if stopped
                        else "⚠️ القفل غير مفعّل أصلاً."
                    )
                    return
            await ctx.reply(f"❌ {prefix}cp dm engine|nicklock ...")
            return

        await ctx.reply(f"❌ قسم غير معروف. استخدم {prefix}cp")


async def _is_group_thread(bot: MessengerBot, tid: str) -> bool:
    info_fn = getattr(bot, "_thread_info_fn", None)
    if info_fn is None:
        return False
    try:
        info = await info_fn(tid)
        return info.get("is_group") is True
    except Exception:
        return False
