"""server - full system + session health report."""

from __future__ import annotations

import os
import platform
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from fbchat_v2 import BotContext, MessengerBot

from lucifer_engine import runtime, session_hold
from lucifer_engine.health import score_session

from . import CommandRegistrar, bot_session
from .server_helpers import format_uptime

STARTED_AT_MONOTONIC = time.monotonic()
STARTED_AT_UTC = datetime.now(timezone.utc)


def _clock_time(at_ms: int | None) -> str:
    if not at_ms:
        return "never"
    return datetime.fromtimestamp(at_ms / 1000, timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )


def _ago(at_ms: int | None, now_ms: int) -> str:
    if not at_ms:
        return "never"
    mins = max(0, int((now_ms - at_ms) / 60000))
    if mins < 1:
        return "just now"
    if mins < 60:
        return f"{mins}m ago"
    hours, rem = divmod(mins, 60)
    if hours < 24:
        return f"{hours}h {rem}m ago" if rem else f"{hours}h ago"
    return f"{hours // 24}d {hours % 24}h ago"


def _in_time(at: float | None, now: float) -> str:
    if not at:
        return "not scheduled"
    diff = at - now
    if diff <= 0:
        return "due now"
    mins = int(diff / 60)
    if mins < 60:
        return f"in {mins}m"
    hours, rem = divmod(mins, 60)
    return f"in {hours}h {rem}m" if rem else f"in {hours}h"


def _bar(score: int) -> str:
    filled = round(max(0, min(100, score)) / 10)
    return "█" * filled + "░" * (10 - filled)


def _icon(score: int) -> str:
    return "🟢" if score >= 85 else "🟡" if score >= 70 else "🟠" if score >= 50 else "🔴"


def _onoff(value: bool) -> str:
    return "🟢 ON" if value else "⚪ OFF"


def _fmt_bytes(num: float) -> str:
    size = float(num or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "server",
        aliases=("سيرفر", "معلومات"),
        admin_only=False,
        category="نظام",
        description="تقرير كامل: النظام + صحة الجلسة + الحماية",
        usage="server",
    )
    async def on_server(ctx: BotContext) -> None:
        try:
            now_ms = int(time.time() * 1000)
            snap = bot.metrics.snapshot()
            health = score_session(runtime.health_inputs(rss_mb=runtime.rss_mb()))
            score = int(health["score"])
            failed = [c for c in health["checks"] if not c["ok"]]
            hold = session_hold.read_hold(Path(os.environ.get("STATE_DIR", ".state")) / "session-hold.json")
            protection = getattr(bot, "_protection", None)
            activity = getattr(protection, "activity", None)
            session = bot_session(bot)
            bot_id = str((session or {}).get("FacebookID") or "unknown")
            cmd_count = len(getattr(bot._lucifer_registrar, "registry", {}))
            restarts_1h = sum(
                1 for at in runtime.restart_times if now_ms - at <= 3_600_000
            )
            restarts_24h = sum(
                1 for at in runtime.restart_times if now_ms - at <= 86_400_000
            )
            rss = runtime.rss_mb()
            try:
                disk = shutil.disk_usage(".")
                disk_line = (
                    f"{_fmt_bytes(disk.used)} / {_fmt_bytes(disk.total)} "
                    f"({disk.used / disk.total * 100:.1f}%)"
                )
            except OSError:
                disk_line = "-"
            try:
                load = " / ".join(f"{v:.2f}" for v in os.getloadavg())
            except (AttributeError, OSError):
                load = "-"
            humanize_enabled = getattr(bot, "_humanizer", None) is not None

            lines = [
                "🖥️ تقرير السيرفر الكامل",
                "",
                f"🛡️ صحة الجلسة: {_icon(score)} {score}/100 — {health['label']}",
                f"{_bar(score)} {score}%",
            ]
            if hold.active:
                record = hold.record or {}
                lines.append(
                    f"⏸️ الجلسة معلّقة: {record.get('reason') or 'checkpoint'} "
                    f"(محاولة {record.get('attempts') or 1})"
                )
            elif not failed:
                lines.append("✅ كل الفحوصات سليمة")
            else:
                for check in failed:
                    lines.append(f"⚠️ {check['name']}: {check['detail']}")
            lines += [
                "",
                "🤖 البوت",
                f"├─ الأبتايم: {format_uptime(time.monotonic() - STARTED_AT_MONOTONIC)}",
                f"├─ معرف البوت: {bot_id}",
                f"├─ الأوامر المحمّلة: {cmd_count}",
                f"├─ إعادة التشغيل: {restarts_1h} في الساعة / {restarts_24h} في 24h",
                "├─ 2FA: ⚪ appstate فقط",
                "",
                "📡 النشاط (Activity)",
                f"├─ آخر بينغ: {_ago(runtime.last_ping_at_ms, now_ms)} ({_clock_time(runtime.last_ping_at_ms)})",
                f"├─ البينغ القادم: {_in_time(activity.next_due('ping') if activity else None, time.time())}",
                f"├─ بينغ ناجح/فاشل: {runtime.ping_count}/{runtime.ping_failures}",
                f"├─ آخر زيارة: {_ago(runtime.last_visit_at_ms, now_ms)}",
                f"├─ الزيارة القادمة: {_in_time(activity.next_due('visit') if activity else None, time.time())}",
                f"└─ زيارة ناجحة/فاشلة: {runtime.visit_count}/{runtime.visit_failures}",
                "",
                "🍪 الكوكيز والحفظ",
                f"├─ كوكيز رئيسية/احتياطية: {runtime.cookie_count}/{runtime.cookie_backup_count}",
                f"├─ آخر حفظ: {_ago(runtime.started_at_ms, now_ms)} (startup)",
                "├─ الحفظ القادم: غير محدد",
                "└─ التجديد: ⚪ متوقف",
                "",
                "🧠 الذاكرة (RAM)",
                f"└─ البوت: RSS {rss:.0f}MB",
                "",
                "⚙️ المعالج (CPU)",
                f"├─ النموذج: {platform.processor() or platform.machine()}",
                f"├─ الأنوية: {os.cpu_count()}",
                f"└─ الحمل: {load}",
                "",
                "💿 التخزين",
                f"└─ الرئيسي: {disk_line}",
                "",
                "🛡️ أنظمة الحماية",
                "├─ تجديد الكوكيز: ⚪ OFF",
                f"├─ زيارة المواقع: {_onoff(activity._config['visit'].get('enabled', True) if activity else False)}",
                f"├─ بينغ تلقائي: {_onoff(activity._config['ping'].get('enabled', True) if activity else False)}",
                f"├─ مؤشرات الكتابة: {_onoff(humanize_enabled)}",
                "├─ Watchdog: 🟢 ON",
                f"├─ Session Hold: {'🔴 ACTIVE' if hold.active else '🟢 Standby'}",
                f"└─ المستمع: {'🟢 متصل' if snap.connection_state == 'connected' else '🔴 غير متصل'}",
                "",
                "📊 النظام",
                f"├─ نظام التشغيل: {platform.system()} {platform.release()}",
                f"├─ المعمارية: {platform.machine()}",
                f"└─ Python: {platform.python_version()}",
            ]
            await ctx.reply("\n".join(lines))
        except Exception as error:
            await ctx.reply(f"❌ فشل في جلب معلومات النظام: {error}")
