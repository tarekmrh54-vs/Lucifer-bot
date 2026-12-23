"""Current weather lookup via Open-Meteo (no API key required)."""
from __future__ import annotations

import httpx
from fbchat_v2 import BotContext, MessengerBot
from . import CommandRegistrar

WMO = {
    0: "سماء صافية", 1: "صحو غالباً", 2: "غائم جزئياً", 3: "غائم",
    45: "ضباب", 48: "ضباب متجمد", 51: "رذاذ خفيف", 61: "مطر خفيف",
    63: "مطر متوسط", 65: "مطر غزير", 71: "ثلوج خفيفة", 80: "زخات مطر",
    95: "عواصف رعدية",
}


def register(commands: CommandRegistrar, bot: MessengerBot) -> None:
    @commands.command(
        "weather", aliases=("طقس", "الطقس", "meteo"),
        admin_only=False, category="أدوات",
        description="حالة الطقس الحالية لمدينة",
        usage="weather <city>",
    )
    async def on_weather(ctx: BotContext) -> None:
        city = ctx.raw_args.strip()
        if not city:
            await ctx.reply(f"🌤️ الاستخدام: {commands.prefix}weather Oran")
            return
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                geo = await client.get(
                    "https://geocoding-api.open-meteo.com/v1/search",
                    params={"name": city, "count": 1, "language": "ar", "format": "json"},
                )
                geo.raise_for_status()
                results = geo.json().get("results") or []
                if not results:
                    await ctx.reply("لم أجد هذه المدينة.")
                    return
                place = results[0]
                weather = await client.get(
                    "https://api.open-meteo.com/v1/forecast",
                    params={
                        "latitude": place["latitude"], "longitude": place["longitude"],
                        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
                    },
                )
                weather.raise_for_status()
                current = weather.json().get("current") or {}
            code = int(current.get("weather_code", -1))
            await ctx.reply(
                f"🌤️ الطقس في {place.get('name', city)}\n"
                f"الحالة: {WMO.get(code, 'حالة جوية متغيرة')}\n"
                f"الحرارة: {current.get('temperature_2m', '—')}°C\n"
                f"المحسوسة: {current.get('apparent_temperature', '—')}°C\n"
                f"الرطوبة: {current.get('relative_humidity_2m', '—')}%\n"
                f"الرياح: {current.get('wind_speed_10m', '—')} كم/س"
            )
        except Exception as error:
            await ctx.reply(f"❌ تعذر جلب الطقس: {type(error).__name__}")


