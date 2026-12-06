from __future__ import annotations

from typing import Any
import httpx

from main import AgentError, BaseAgent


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
    display_name = "Weather Pro"
    description = "Daily local forecasts, rain alerts, wind, UV and sunrise/sunset."
    icon = "☀"
    default_id = "weather-pro"
    protected = True
    scheduled = True
    natural_language_triggers = ("weather", "forecast", "temperature", "rain", "sunny", "wind")
    natural_language_command = "weather"
    telegram_commands = [
        {"command": "start", "description": "Start Weather Pro"},
        {"command": "weather", "description": "Get today's weather and forecast"},
        {"command": "forecast", "description": "Get the two-day forecast"},
        {"command": "id", "description": "Show this chat ID"},
        {"command": "help", "description": "Show Weather Pro commands"},
    ]
    config_fields = {"city", "latitude", "longitude", "timezone", "daily_time", "rain_alert_percent", "send_daily_summary", "group_id"}
    settings_fields = [
        {"key": "city", "label": "City", "type": "text", "default": "Oujda"},
        {"key": "daily_time", "label": "Daily report time", "type": "time", "default": "07:00"},
        {"key": "latitude", "label": "Latitude", "type": "number", "step": "any", "default": 34.6814},
        {"key": "longitude", "label": "Longitude", "type": "number", "step": "any", "default": -1.9086},
        {"key": "rain_alert_percent", "label": "Rain alert threshold (%)", "type": "number", "min": 0, "max": 100, "default": 60},
    ]

    @classmethod
    def default_config(cls, timezone: str) -> dict[str, Any]:
        return {"city": "Oujda", "latitude": 34.6814, "longitude": -1.9086, "timezone": timezone, "daily_time": "07:00", "rain_alert_percent": 60, "send_daily_summary": True}

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help"}:
            return "🌦️ Weather Pro is ready. Use /weather or /forecast for the latest forecast."
        if command in {"weather", "forecast", "report", "status"}:
            return await self.report()
        return await super().handle_command(command, argument, chat_id)

    async def report(self) -> str:
        city = str(self.config.get("city", "Oujda"))
        timezone = str(self.config.get("timezone", "Africa/Casablanca"))
        lat = float(self.config.get("latitude", 34.6814))
        lon = float(self.config.get("longitude", -1.9086))
        params = {
            "latitude": lat,
            "longitude": lon,
            "timezone": timezone,
            "forecast_days": 2,
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m,wind_gusts_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,uv_index_max,sunrise,sunset",
        }
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.get("https://api.open-meteo.com/v1/forecast", params=params)
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise AgentError(f"Weather provider unavailable: {exc}") from exc

        current = data.get("current", {})
        daily = data.get("daily", {})
        dates = daily.get("time", [])
        if not dates:
            raise AgentError("Weather provider returned no daily forecast.")

        code = int(current.get("weather_code", -1))
        now_temp = current.get("temperature_2m")
        feels = current.get("apparent_temperature")
        wind = current.get("wind_speed_10m")
        gust = current.get("wind_gusts_10m")
        humidity = current.get("relative_humidity_2m")
        lines = [f"🌦️ WEATHER PRO · {city.upper()}", f"Now: {WEATHER_CODES.get(code, 'Conditions unavailable')} · {self._n(now_temp)}°C (feels {self._n(feels)}°C)"]
        lines.append(f"Wind {self._n(wind)} km/h · Gusts {self._n(gust)} km/h · Humidity {self._n(humidity)}%")
        for i, day in enumerate(dates[:2]):
            dcode = self._at(daily, "weather_code", i)
            high = self._at(daily, "temperature_2m_max", i)
            low = self._at(daily, "temperature_2m_min", i)
            rain = self._at(daily, "precipitation_probability_max", i)
            mm = self._at(daily, "precipitation_sum", i)
            uv = self._at(daily, "uv_index_max", i)
            label = "Today" if i == 0 else "Tomorrow"
            lines.append(f"{label} ({day}): {WEATHER_CODES.get(int(dcode), 'Unknown')} · {self._n(low)}–{self._n(high)}°C · rain {self._n(rain)}% ({self._n(mm)} mm) · UV {self._n(uv)}")
        today_rain = self._at(daily, "precipitation_probability_max", 0)
        threshold = int(self.config.get("rain_alert_percent", 60))
        if isinstance(today_rain, (int, float)) and today_rain >= threshold:
            lines.append("☔ Take an umbrella: rain probability is above your alert threshold.")
        sunrise = self._at(daily, "sunrise", 0)
        sunset = self._at(daily, "sunset", 0)
        if sunrise and sunset:
            lines.append(f"Sunrise {str(sunrise)[11:16]} · Sunset {str(sunset)[11:16]}")
        lines.append("Source: Open-Meteo")
        return "\n".join(lines)

    @staticmethod
    def _at(data: dict[str, Any], key: str, index: int) -> Any:
        values = data.get(key, [])
        return values[index] if index < len(values) else None

    @staticmethod
    def _n(value: Any) -> str:
        if value is None:
            return "—"
        try:
            return f"{float(value):.0f}"
        except (TypeError, ValueError):
            return str(value)
