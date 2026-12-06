from __future__ import annotations

from typing import Any
import math
import httpx

from main import AgentError, BaseAgent


WEATHER_ICONS = {
    0: "☀️", 1: "🌤️", 2: "⛅", 3: "☁️", 45: "🌫️", 48: "🌫️",
    51: "🌦️", 53: "🌦️", 55: "🌧️", 56: "🌧️", 57: "🌧️",
    61: "🌧️", 63: "🌧️", 65: "🌧️", 66: "🌧️", 67: "🌧️",
    71: "🌨️", 73: "❄️", 75: "❄️", 77: "🌨️", 80: "🌦️",
    81: "🌧️", 82: "⛈️", 85: "🌨️", 86: "❄️", 95: "⛈️", 96: "⛈️", 99: "⛈️",
}


WEATHER_CODES = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Depositing rime fog", 51: "Light drizzle", 53: "Drizzle",
    55: "Dense drizzle", 56: "Freezing drizzle", 57: "Heavy freezing drizzle",
    61: "Slight rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain",
    67: "Heavy freezing rain", 71: "Slight snow", 73: "Snow", 75: "Heavy snow",
    77: "Snow grains", 80: "Rain showers", 81: "Heavy showers", 82: "Violent showers",
    85: "Snow showers", 86: "Heavy snow showers", 95: "Thunderstorm",
    96: "Thunderstorm with hail", 99: "Severe thunderstorm with hail",
}


class Agent(BaseAgent):
    sort_order = 10
    kind = "weather"
    plugin_version = "1.2.0"
    display_name = "Weather Pro"
    description = "Daily local forecasts, rain alerts, wind, UV and sunrise/sunset."
    icon = "🌦️"
    default_id = "weather-pro"
    protected = True
    scheduled = True
    natural_language_triggers = ("weather", "forecast", "temperature", "rain", "sunny", "wind", "uv", "umbrella")
    natural_language_command = "weather"
    telegram_commands = [
        {"command": "start", "description": "Start Weather Pro"},
        {"command": "weather", "description": "Get today's weather and forecast"},
        {"command": "forecast", "description": "Get the next three days"},
        {"command": "rain", "description": "Check the chance of rain"},
        {"command": "uv", "description": "Check today's UV level"},
        {"command": "id", "description": "Show this chat ID"},
        {"command": "help", "description": "Show Weather Pro commands"},
    ]
    config_fields = {"city", "latitude", "longitude", "timezone", "daily_time", "rain_alert_percent", "send_daily_summary", "group_id"}
    settings_fields = [
        {"key": "city", "label": "City", "type": "text", "default": "Oujda"},
        {"key": "daily_time", "label": "Daily report time", "type": "time", "default": "07:00"},
        {"key": "send_daily_summary", "label": "Send me one daily weather update", "type": "checkbox", "default": False, "help": "Off by default. Turn this on only if you want an automatic Telegram forecast."},
        {"key": "latitude", "label": "Latitude", "type": "number", "step": "any", "default": 34.6814},
        {"key": "longitude", "label": "Longitude", "type": "number", "step": "any", "default": -1.9086},
        {"key": "rain_alert_percent", "label": "Rain alert threshold (%)", "type": "number", "min": 0, "max": 100, "default": 60},
    ]

    @classmethod
    def default_config(cls, timezone: str) -> dict[str, Any]:
        return {"city": "Oujda", "latitude": 34.6814, "longitude": -1.9086, "timezone": timezone, "daily_time": "07:00", "rain_alert_percent": 60, "send_daily_summary": False}

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help"}:
            return "🌦️ Weather Pro\n/weather — now + today\n/forecast — next 3 days\n/rain — rain chances\n/uv — UV level"
        if command in {"weather", "report", "status", "tomorrow"}:
            return await self.report()
        if command == "forecast":
            return await self.report(mode="forecast")
        if command == "rain":
            return await self.report(mode="rain")
        if command == "uv":
            return await self.report(mode="uv")
        return await super().handle_command(command, argument, chat_id)

    async def report(self, mode: str = "full") -> str:
        city = str(self.config.get("city", "Oujda")).strip() or "your area"
        timezone = str(self.config.get("timezone", "Africa/Casablanca"))
        try:
            lat = float(self.config.get("latitude", 34.6814))
            lon = float(self.config.get("longitude", -1.9086))
        except (TypeError, ValueError):
            raise AgentError("The weather location settings need valid coordinates. Please check Configure.") from None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise AgentError("The weather location settings are outside the valid coordinate range.")
        params = {
            "latitude": lat,
            "longitude": lon,
            "timezone": timezone,
            "forecast_days": 3,
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset,uv_index_max",
        }
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.get("https://api.open-meteo.com/v1/forecast", params=params)
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            import logging
            logging.getLogger("xrob-community.weather").warning("Weather request failed: %s", type(exc).__name__)
            raise AgentError("I can't reach the weather service right now. Please try again in a moment.") from None

        if not isinstance(data, dict):
            raise AgentError("The weather service returned an unexpected response. Please try again later.")
        current = data.get("current") if isinstance(data.get("current"), dict) else {}
        daily = data.get("daily") if isinstance(data.get("daily"), dict) else {}
        dates = daily.get("time") if isinstance(daily.get("time"), list) else []
        if not dates:
            raise AgentError("The weather service didn't return a forecast for this location.")

        if mode == "rain":
            lines = [f"☔ Rain outlook for {city}"]
            any_rain = False
            for i, day in enumerate(dates[:3]):
                chance = self._at(daily, "precipitation_probability_max", i)
                label = ("Today", "Tomorrow", "The day after")[i]
                if isinstance(chance, (int, float)):
                    any_rain = any_rain or chance >= int(self.config.get("rain_alert_percent", 60))
                    rain_icon = "🌧️" if chance >= 50 else "🌦️" if chance >= 20 else "🌤️"
                    lines.append(f"{rain_icon} {label}: {self._n(chance)}% rain chance")
                else:
                    lines.append(f"🌫️ {label}: rain forecast unavailable")
            lines.append("Take an umbrella just in case." if any_rain else "No strong rain signal in the forecast.")
            return "\n".join(lines)
        if mode == "uv":
            uv = self._at(daily, "uv_index_max", 0)
            if uv is None:
                return f"🌤️ I couldn't get today's UV forecast for {city} right now. Try again later."
            try:
                uv_value = float(uv)
            except (TypeError, ValueError):
                return f"🌤️ Today's UV forecast for {city} is unavailable."
            advice = "Low" if uv_value < 3 else "Moderate" if uv_value < 6 else "High" if uv_value < 8 else "Very high" if uv_value < 11 else "Extreme"
            tip = "Normal outdoor care is enough." if uv_value < 3 else "Shade, sunglasses and sunscreen are a good idea." if uv_value < 8 else "Try to limit midday sun and use strong sun protection."
            return f"🕶️ {city} UV index today: {uv_value:.1f} ({advice}).\n{tip}"

        code = self._code(current.get("weather_code"))
        temperature = self._n(current.get("temperature_2m"))
        feels = self._n(current.get("apparent_temperature"))
        condition = WEATHER_CODES.get(code, "conditions unavailable").lower()
        icon = WEATHER_ICONS.get(code, "🌤️")
        lines = [f"{icon} {city} right now: {condition}", f"🌡️ {temperature}°C · feels like {feels}°C"]

        wind = current.get("wind_speed_10m")
        humidity = current.get("relative_humidity_2m")
        details = []
        if wind is not None:
            try:
                wind_value = float(wind)
                wind_icon = "🌬️" if wind_value >= 30 else "💨"
            except (TypeError, ValueError):
                wind_icon = "💨"
            details.append(f"{wind_icon} {self._n(wind)} km/h wind")
        if humidity is not None:
            details.append(f"💧 {self._n(humidity)}% humidity")
        if details:
            lines.append(" · ".join(details))

        forecast_count = 3 if mode == "forecast" else 1
        for i, day in enumerate(dates[:forecast_count]):
            dcode = self._code(self._at(daily, "weather_code", i))
            high = self._n(self._at(daily, "temperature_2m_max", i))
            low = self._n(self._at(daily, "temperature_2m_min", i))
            rain = self._at(daily, "precipitation_probability_max", i)
            label = ("Today", "Tomorrow", "Day 3")[i]
            day_icon = WEATHER_ICONS.get(dcode, "🌤️")
            day_condition = WEATHER_CODES.get(dcode, "conditions unavailable").lower()
            forecast_line = f"{day_icon} {label}: {day_condition} · {low}–{high}°C"
            if rain is not None:
                forecast_line += f" · ☔ {self._n(rain)}%"
            lines.append(forecast_line)

        today_rain = self._at(daily, "precipitation_probability_max", 0)
        threshold = int(self.config.get("rain_alert_percent", 60))
        if isinstance(today_rain, (int, float)) and today_rain >= threshold:
            lines.append("⚠️ Bring an umbrella — rain is likely today.")

        if mode == "forecast":
            sunrise = self._at(daily, "sunrise", 0)
            sunset = self._at(daily, "sunset", 0)
            if sunrise and sunset:
                lines.append(f"🌅 Sunrise {str(sunrise)[11:16]} · sunset {str(sunset)[11:16]}")
        return "\n".join(lines)

    @staticmethod
    def _code(value: Any) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return -1

    @staticmethod
    def _at(data: dict[str, Any], key: str, index: int) -> Any:
        values = data.get(key, [])
        return values[index] if isinstance(values, list) and 0 <= index < len(values) else None

    @staticmethod
    def _n(value: Any) -> str:
        if value is None:
            return "—"
        try:
            number = float(value)
            return f"{number:.0f}" if math.isfinite(number) else "—"
        except (TypeError, ValueError):
            return "—"
