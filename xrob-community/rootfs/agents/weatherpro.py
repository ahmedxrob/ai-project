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
    plugin_version = "1.6.0"
    display_name = "Weather Pro"
    description = "Friendly local weather updates, simple rain advice and easy-to-read forecasts."
    icon = "🌦️"
    default_id = "weather-pro"
    protected = True
    scheduled = True
    natural_language_triggers = ("weather", "weather like", "forecast", "temperature", "rain", "is it raining", "rain chance", "sunny", "wind", "uv", "umbrella", "cloudy", "clouds", "humidity", "humid", "cold", "hot", "fog", "snow", "temperature today", "weather tomorrow")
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
    def king_greeting(self) -> str:
        if not self.is_king():
            return ""
        city = str(self.config.get("city") or "your area").strip()
        return f"👑 At your service, Your Majesty. Want a quick weather check for {city}, or a look at the next few days?"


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
            return "🌦️ Weather Pro here. Want to know how it feels outside, whether rain is coming, or how the next few days look? Try /weather, /forecast, /rain or /uv."
        if command in {"weather", "report", "status"}:
            return await self.report(mode="today")
        if command == "forecast":
            return await self.report(mode="forecast")
        if command == "tomorrow":
            return await self.report(mode="tomorrow")
        if command == "rain":
            return await self.report(mode="rain")
        if command == "uv":
            return await self.report(mode="uv")
        return await super().handle_command(command, argument, chat_id)

    async def report(self, mode: str = "today") -> str:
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
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,uv_index_max",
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
            parts = []
            threshold = max(0, min(100, int(self.config.get("rain_alert_percent", 60))))
            rainy_days = []
            labels = ("Today", "Tomorrow", "The day after")
            for index, raw_date in enumerate(dates[:3]):
                chance = self._at(daily, "precipitation_probability_max", index)
                if chance is None:
                    continue
                chance_value = max(0, min(100, int(float(chance))))
                label = labels[index] if index < len(labels) else str(raw_date)
                parts.append(f"{label}: {chance_value}%")
                if chance_value >= threshold:
                    rainy_days.append(label.lower())
            if not parts:
                return f"☔ I couldn't get the rain forecast for {city} just now. Try again in a little while."
            if rainy_days:
                advice = "I'd take an umbrella " + ("and expect some rain " if len(rainy_days) > 1 else "") + ", ".join(rainy_days) + "."
            else:
                advice = "No heavy rain is showing in the forecast, so an umbrella probably isn't needed."
            return f"☔ Rain chance in {city}\n" + " · ".join(parts) + f".\n{advice}"

        if mode == "uv":
            uv = self._at(daily, "uv_index_max", 0)
            if uv is None:
                return f"🌤️ I couldn't get today's UV forecast for {city} right now. Try again later."
            try:
                uv_value = float(uv)
            except (TypeError, ValueError):
                return f"🌤️ Today's UV forecast for {city} is unavailable."
            level = "low" if uv_value < 3 else "moderate" if uv_value < 6 else "high" if uv_value < 8 else "very high" if uv_value < 11 else "extreme"
            if uv_value < 3:
                tip = "You should be fine outdoors with normal sun care."
            elif uv_value < 8:
                tip = "Sunglasses, shade and sunscreen are a good idea around midday."
            else:
                tip = "Try to avoid the strongest midday sun and use strong sun protection."
            return f"🕶️ The UV level in {city} will be {level} today ({uv_value:.0f}/11).\n{tip}"

        current_code = self._code(current.get("weather_code"))
        temperature = self._n(current.get("temperature_2m"))
        feels = self._n(current.get("apparent_temperature"))
        condition = self._friendly_condition(current_code)
        icon = WEATHER_ICONS.get(current_code, "🌤️")
        lines = [f"{icon} Here's the weather in {city}"]
        if mode != "tomorrow":
            lines.append(f"Right now: {condition}, {temperature}°C (feels like {feels}°C).")
        wind = current.get("wind_speed_10m")
        humidity = current.get("relative_humidity_2m")
        if mode != "tomorrow" and wind is not None:
            wind_value = self._n(wind)
            try:
                wind_speed = float(wind)
            except (TypeError, ValueError):
                wind_speed = 0
            wind_word = "calm" if wind_speed < 8 else "a light breeze" if wind_speed < 20 else "breezy" if wind_speed < 35 else "strong"
            lines.append(f"Wind: {wind_word}, around {wind_value} km/h.")
        if mode != "tomorrow" and humidity is not None:
            lines.append(f"Humidity: {self._n(humidity)}%.")

        count = 3 if mode == "forecast" else 1 if mode == "tomorrow" else 2
        start_index = 1 if mode == "tomorrow" else 0
        day_labels = ("Today", "Tomorrow", "The day after")
        for index in range(start_index, min(len(dates), start_index + count)):
            date_label = day_labels[index] if index < len(day_labels) else str(dates[index])
            code = self._code(self._at(daily, "weather_code", index))
            high = self._n(self._at(daily, "temperature_2m_max", index))
            low = self._n(self._at(daily, "temperature_2m_min", index))
            rain = self._at(daily, "precipitation_probability_max", index)
            summary = f"{date_label}: {self._friendly_condition(code).lower()}, {low}°–{high}°C"
            if rain is not None:
                summary += f" · {self._n(rain)}% chance of rain"
            lines.append(summary + ".")

        today_rain = self._at(daily, "precipitation_probability_max", 0)
        threshold = max(0, min(100, int(self.config.get("rain_alert_percent", 60))))
        if mode != "tomorrow" and today_rain is not None:
            try:
                if float(today_rain) >= threshold:
                    lines.append("☔ I'd take an umbrella today — rain is quite likely.")
            except (TypeError, ValueError):
                pass
        elif mode == "tomorrow":
            tomorrow_rain = self._at(daily, "precipitation_probability_max", 1)
            if tomorrow_rain is not None:
                try:
                    if float(tomorrow_rain) >= threshold:
                        lines.append("☔ Tomorrow looks wet, so take an umbrella.")
                except (TypeError, ValueError):
                    pass
        lines.append("That's the weather — hope it helps you plan your day!")
        return "\n".join(lines)

    @staticmethod
    def _friendly_condition(code: int) -> str:
        friendly = {
            0: "Clear skies", 1: "Mostly sunny", 2: "Partly cloudy", 3: "Cloudy",
            45: "Foggy", 48: "Foggy", 51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
            56: "Freezing drizzle", 57: "Icy drizzle", 61: "Light rain", 63: "Rain", 65: "Heavy rain",
            66: "Freezing rain", 67: "Heavy freezing rain", 71: "Light snow", 73: "Snow", 75: "Heavy snow",
            77: "Snow grains", 80: "Light showers", 81: "Heavy showers", 82: "Very heavy showers",
            85: "Snow showers", 86: "Heavy snow showers", 95: "Thunderstorms", 96: "Thunderstorms with hail",
            99: "Severe thunderstorms with hail",
        }
        return friendly.get(code, "Weather conditions unavailable")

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
