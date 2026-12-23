"""groupimg - lock the group picture (URL or attached/replied image)."""

from __future__ import annotations

import ipaddress
import re
import urllib.parse

import httpx
from fbchat_v2 import BotContext, MessengerBot

from . import CommandRegistrar

MAX_IMAGE_BYTES = 5 * 1024 * 1024


def _is_private_ip(host: str) -> bool:
    try:
        addr = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return bool(
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def validate_image_url(raw: str) -> tuple[bool, str]:
    try:
        url = urllib.parse.urlparse(str(raw))
        port = url.port
    except ValueError:
        return False, "رابط غير صالح"
    if url.scheme not in ("http", "https"):
        return False, "يسمح فقط بروابط http/https"
    host = (url.hostname or "").lower().strip().rstrip(".")
    if not host:
        return False, "رابط غير صالح"
    if (
        host == "localhost"
        or host.endswith(".localhost")
        or host.endswith(".local")
        or host.endswith(".internal")
    ):
        return False, "رابط غير مسموح"
    try:
        ipaddress.ip_address(host)
        is_ip = True
    except ValueError:
        is_ip = False
    if is_ip and _is_private_ip(host):
        return False, "رابط غير مسموح"
    return True, ""


async def download_image(url: str) -> bytes:
    ok, error = validate_image_url(url)
    if not ok:
        raise ValueError(error)
    current = url
    async with httpx.AsyncClient(
        timeout=25,
        follow_redirects=False,
        headers={"User-Agent": "ZAO-GroupImg/1.0"},
    ) as client:
        for _ in range(5):
            response = await client.get(current)
            if response.is_redirect:
                location = response.headers.get("location") or ""
                resolved = urllib.parse.urljoin(current, location)
                ok, error = validate_image_url(resolved)
                if not ok:
                    raise ValueError(f"إعادة توجيه غير مسموحة: {error}")
                current = resolved
                continue
            response.raise_for_status()
            content_type = (response.headers.get("content-type") or "").lower()
            if not content_type.startswith("image/"):
                raise ValueError("المحتوى ليس صورة")
            data = response.content
            break
        else:
            raise ValueError("Too many redirects")
    if not data:
        raise ValueError("ملف صورة فارغ")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("الصورة أكبر من الحد المسموح (5MB)")
    return data


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "groupimg",
        aliases=("gcimg", "imglock"),
        category="إدارة المجموعة",
        description="قفل صورة المجموعة",
        usage="groupimg [url|reply image] | groupimg off | groupimg status",
    )
    async def on_groupimg(ctx: BotContext) -> None:
        store = bot._groupimg_store
        tid = str(ctx.event.target)
        sub = str(ctx.args[0] if ctx.args else "").lower()

        if sub == "off":
            store.clear_lock(tid)
            await ctx.reply("✅ تم إيقاف قفل صورة المجموعة.")
            return
        if sub == "status":
            await ctx.reply(
                "✅ صورة المجموعة مقفلة." if store.is_locked(tid) else "❌ غير مقفلة."
            )
            return

        image_bytes: bytes | None = None
        image_url = ""
        for arg in ctx.args:
            if isinstance(arg, str) and arg.startswith(("http://", "https://")):
                image_url = arg
                break

        if not image_url:
            for attachment in ctx.event.attachments or ():
                if attachment.type in ("image", "photo"):
                    try:
                        image_bytes = await bot.download_attachment(attachment)
                    except Exception:
                        image_bytes = None
                    break

        if image_bytes is None and image_url:
            ok, error = validate_image_url(image_url)
            if not ok:
                await ctx.reply(f"❌ {error}")
                return
            try:
                image_bytes = await download_image(image_url)
            except Exception as error:
                await ctx.reply(f"❌ فشل: {str(error)[:120]}")
                return

        if not image_bytes:
            await ctx.reply(
                f"❌ أرسل صورة أو رابط صورة. الاستخدام: {commands.prefix}groupimg <url> | reply صورة"
            )
            return

        store.set_lock(tid, image_bytes)
        try:
            await bot._set_group_image_fn(tid, image_bytes)
        except Exception as error:
            await ctx.reply(
                "⚠️ تم حفظ قفل صورة المجموعة، لكن فشل تطبيقها الآن: "
                f"{str(error)[:120]}"
            )
            return
        await ctx.reply("✅ تم قفل صورة المجموعة وتم تطبيقها.")
