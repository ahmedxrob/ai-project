from __future__ import annotations

import asyncio
import os
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

from main import AgentError, BaseAgent


OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
HA_CORE_STATES_URL = "http://supervisor/core/api/states"


class Agent(BaseAgent):
    sort_order = 15
    kind = "solar"
    display_name = "XROB SolarBot"
    description = "Reads Home Assistant inverter and battery sensors and estimates today's solar generation from the weather forecast."
    icon = "☀️"
    default_id = "solar-bot"
    protected = True
    scheduled = True
    natural_language_triggers = ("solar", "solar production", "solar generation", "pv", "photovoltaic", "battery", "inverter")
    natural_language_command = "solar"
    telegram_commands = [
        {"command": "start", "description": "Start XROB SolarBot"},
        {"command": "solar", "description": "Estimate today's solar generation"},
        {"command": "generation", "description": "Show PV forecast and inverter readings"},
        {"command": "id", "description": "Show this chat ID"},
        {"command": "help", "description": "Show solar commands"},
    ]
    config_fields = {
        "timezone", "city", "latitude", "longitude", "daily_time", "pv_capacity_kw",
        "panel_tilt", "panel_azimuth", "performance_ratio", "pv_power_entity",
        "pv_energy_today_entity", "battery_soc_entity", "battery_power_entity",
        "load_power_entity", "group_id",
    }
    settings_fields = [
        {"key": "city", "label": "Location name", "type": "text", "default": "Oujda"},
        {"key": "latitude", "label": "Latitude", "type": "number", "step": "any", "default": 34.6814},
        {"key": "longitude", "label": "Longitude", "type": "number", "step": "any", "default": -1.9086},
        {"key": "pv_capacity_kw", "label": "Total PV panel capacity (kWp)", "type": "number", "min": 0, "step": "0.01", "default": 0, "help": "Add all panel wattages and divide by 1,000. Example: 4 × 450 W = 1.80 kWp. This is not your battery capacity or inverter rating."},
        {"key": "panel_tilt", "label": "Panel tilt from horizontal (degrees)", "type": "number", "min": 0, "max": 90, "default": 30},
        {"key": "panel_azimuth", "label": "Panel direction (Open-Meteo azimuth: S=0, E=-90, W=90, N=±180)", "type": "number", "min": -180, "max": 180, "default": 0, "help": "Use the documented Open-Meteo convention. For example, South-facing panels = 0°, East = -90°, West = +90°, North = ±180°."},
        {"key": "performance_ratio", "label": "System performance ratio (0.50–1.00)", "type": "number", "min": 0.5, "max": 1, "step": "0.01", "default": 0.80, "help": "0.80 is a reasonable starting assumption for inverter, heat, wiring and system losses; adjust if you know your system's value."},
        {"key": "daily_time", "label": "Daily solar report time", "type": "time", "default": "07:00"},
        {"key": "pv_power_entity", "label": "Home Assistant PV power entity (optional)", "type": "text", "placeholder": "sensor.inverter_pv_power", "help": "Choose a live PV output power sensor (W or kW)."},
        {"key": "pv_energy_today_entity", "label": "Home Assistant PV energy today entity (optional)", "type": "text", "placeholder": "sensor.inverter_pv_energy_today", "help": "Choose a daily-reset energy sensor (Wh or kWh), not a lifetime total."},
        {"key": "battery_soc_entity", "label": "Home Assistant battery state-of-charge entity (optional)", "type": "text", "placeholder": "sensor.battery_soc", "help": "A battery percentage sensor."},
        {"key": "battery_power_entity", "label": "Home Assistant battery power entity (optional)", "type": "text", "placeholder": "sensor.battery_power", "help": "Optional battery charge/discharge power sensor."},
        {"key": "load_power_entity", "label": "Home Assistant load/consumption power entity (optional)", "type": "text", "placeholder": "sensor.inverter_load_power", "help": "Optional home load power sensor."},
    ]

    @classmethod
    def default_config(cls, timezone: str) -> dict[str, Any]:
        return {
            "timezone": timezone,
            "city": "Oujda",
            "latitude": 34.6814,
            "longitude": -1.9086,
            "pv_capacity_kw": 0,
            "panel_tilt": 30,
            "panel_azimuth": 0,
            "performance_ratio": 0.80,
            "daily_time": "07:00",
            "pv_power_entity": "",
            "pv_energy_today_entity": "",
            "battery_soc_entity": "",
            "battery_power_entity": "",
            "load_power_entity": "",
        }

    async def handle_command(self, command: str, argument: str, chat_id: int | str) -> str:
        if command in {"start", "help"}:
            return (
                "☀️ XROB SOLARBOT\nUse /solar to estimate today's PV generation and read your configured inverter/battery sensors. "
                "Set panel capacity and discover your Home Assistant sensors in XROB Community → Configure."
            )
        if command in {"solar", "generation", "production", "pv", "report", "status"}:
            return await self.report()
        return await super().handle_command(command, argument, chat_id)

    async def report(self) -> str:
        timezone = str(self.config.get("timezone", "Africa/Casablanca"))
        try:
            local_now = datetime.now(ZoneInfo(timezone))
        except Exception as exc:
            raise AgentError(f"SolarBot has an invalid timezone: {timezone}") from exc

        readings, sensor_warnings = await self._read_configured_sensors()
        forecast = await self._get_solar_forecast(local_now)
        capacity_kw = self._number(self.config.get("pv_capacity_kw"), 0.0)
        performance_ratio = min(1.0, max(0.5, self._number(self.config.get("performance_ratio"), 0.80)))
        lines = [f"☀️ XROB SOLARBOT · {str(self.config.get('city', 'Oujda')).upper()}", f"Today · {local_now.date().isoformat()}"]

        if forecast:
            full_day_irradiation = self._irradiation_kwh_m2(forecast, local_now, include_past=True)
            remaining_irradiation = self._irradiation_kwh_m2(forecast, local_now, include_past=False)
            if capacity_kw > 0:
                actual_energy = self._reading_energy_kwh(readings.get("pv_energy_today_entity"))
                forecast_remaining_kwh = remaining_irradiation * capacity_kw * performance_ratio
                if actual_energy is not None:
                    estimated_today = actual_energy + forecast_remaining_kwh
                    lines.append(f"🔋 Estimated generation today: ~{estimated_today:.2f} kWh")
                    lines.append(f"   Metered so far: {actual_energy:.2f} kWh · Forecast remainder: ~{forecast_remaining_kwh:.2f} kWh")
                else:
                    estimated_today = full_day_irradiation * capacity_kw * performance_ratio
                    lines.append(f"🔆 Weather-based estimated generation today: ~{estimated_today:.2f} kWh")
                    lines.append("   Full-day forecast model; no daily energy meter was configured.")
                max_irradiance = max((self._number(x, 0.0) for x in forecast.get("irradiance", [])), default=0.0)
                peak_kw = max_irradiance / 1000.0 * capacity_kw * performance_ratio
                lines.append(f"   Expected peak PV output: ~{peak_kw:.2f} kW")
                lines.append(f"   Model: {capacity_kw:.2f} kWp array · {performance_ratio:.0%} performance ratio")
            else:
                lines.append("⚠️ Solar forecast is available, but PV panel capacity is not configured yet.")
                lines.append("   Enter the total panel wattage ÷ 1,000 in Configure to calculate today's kWh.")
            daily = forecast.get("daily", {})
            sunrise = (daily.get("sunrise") or [None])[0]
            sunset = (daily.get("sunset") or [None])[0]
            if sunrise and sunset:
                lines.append(f"Sunrise {str(sunrise)[11:16]} · Sunset {str(sunset)[11:16]}")
        else:
            lines.append("⚠️ Solar irradiance forecast is temporarily unavailable.")

        labels = {
            "pv_power_entity": "PV output",
            "pv_energy_today_entity": "PV energy today",
            "battery_soc_entity": "Battery charge",
            "battery_power_entity": "Battery power",
            "load_power_entity": "Home load",
        }
        available = [(labels[key], self._format_reading(value)) for key, value in readings.items() if value]
        if available:
            lines.append("\nLIVE HOME ASSISTANT READINGS")
            for label, value in available:
                lines.append(f"{label}: {value}")
        elif any(str(self.config.get(key, "")).strip() for key in labels):
            lines.append("\nLIVE HOME ASSISTANT READINGS")
            lines.append("No configured sensor returned a usable value. Check the entity IDs and sensor availability.")

        if sensor_warnings:
            lines.append("\nSensor notes: " + "; ".join(sensor_warnings[:3]))
        if capacity_kw <= 0:
            lines.append("Configure PV panel capacity before relying on the kWh estimate.")
        lines.append("Source: Open-Meteo tilted solar irradiance + your configured system details. Estimate only, not a measured or guaranteed yield.")
        return "\n".join(lines)

    async def _get_solar_forecast(self, local_now: datetime) -> dict[str, Any] | None:
        params = {
            "latitude": self._number(self.config.get("latitude"), 34.6814),
            "longitude": self._number(self.config.get("longitude"), -1.9086),
            "timezone": str(self.config.get("timezone", "Africa/Casablanca")),
            "forecast_days": 1,
            "hourly": "global_tilted_irradiance,temperature_2m,cloud_cover",
            "daily": "sunrise,sunset",
            "tilt": self._number(self.config.get("panel_tilt"), 30.0),
            "azimuth": self._number(self.config.get("panel_azimuth"), 0.0),
        }
        try:
            async with httpx.AsyncClient(timeout=18) as client:
                response = await client.get(OPEN_METEO_URL, params=params)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError):
            return None
        hourly = payload.get("hourly") or {}
        times = hourly.get("time") or []
        irradiance = hourly.get("global_tilted_irradiance") or []
        if not times or len(times) != len(irradiance):
            return None
        return {"times": times, "irradiance": irradiance, "daily": payload.get("daily") or {}}

    async def _read_configured_sensors(self) -> tuple[dict[str, dict[str, Any]], list[str]]:
        keys = (
            "pv_power_entity", "pv_energy_today_entity", "battery_soc_entity",
            "battery_power_entity", "load_power_entity",
        )
        configured = {key: str(self.config.get(key) or "").strip() for key in keys}
        configured = {key: entity for key, entity in configured.items() if entity}
        if not configured:
            return {}, []
        token = os.getenv("SUPERVISOR_TOKEN", "").strip()
        if not token:
            return {}, ["Home Assistant API token unavailable; verify homeassistant_api: true in the app configuration and restart."]

        async def read_one(client: httpx.AsyncClient, key: str, entity_id: str):
            try:
                response = await client.get(
                    f"{HA_CORE_STATES_URL}/{quote(entity_id, safe='')}"
                )
                if response.status_code == 404:
                    return key, None, f"{entity_id} was not found"
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    return key, None, f"{entity_id} returned invalid data"
                state = str(payload.get("state", "")).strip()
                attributes = payload.get("attributes") or {}
                if not state or state.casefold() in {"unknown", "unavailable", "none"}:
                    return key, None, f"{entity_id} is unavailable"
                return key, {"entity_id": entity_id, "state": state, "unit": str(attributes.get("unit_of_measurement") or "")}, None
            except (httpx.HTTPError, ValueError):
                return key, None, f"could not read {entity_id}"

        try:
            async with httpx.AsyncClient(
                timeout=12,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            ) as client:
                results = await asyncio.gather(*(read_one(client, key, entity) for key, entity in configured.items()))
        except Exception:
            return {}, ["Home Assistant sensor lookup failed; check Core API access."]
        readings: dict[str, dict[str, Any]] = {}
        warnings: list[str] = []
        for key, reading, warning in results:
            if reading:
                readings[key] = reading
            elif warning:
                warnings.append(warning)
        return readings, warnings

    @staticmethod
    def _irradiation_kwh_m2(forecast: dict[str, Any], now: datetime, include_past: bool) -> float:
        """Integrate Open-Meteo's preceding-hour mean over today's remaining intervals."""
        total_wh_m2 = 0.0
        now_local = now.replace(tzinfo=None)
        day_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)
        for raw_time, raw_irradiance in zip(forecast.get("times", []), forecast.get("irradiance", [])):
            try:
                interval_end = datetime.fromisoformat(str(raw_time))
                if interval_end.tzinfo is not None:
                    if now.tzinfo is not None:
                        interval_end = interval_end.astimezone(now.tzinfo).replace(tzinfo=None)
                    else:
                        interval_end = interval_end.replace(tzinfo=None)
                irradiance = max(0.0, float(raw_irradiance or 0))
            except (TypeError, ValueError):
                continue

            # Open-Meteo timestamps the mean at the end of its preceding hour:
            # e.g. 13:00 represents the 12:00–13:00 interval.
            interval_start = interval_end - timedelta(hours=1)
            overlap_start = max(interval_start, day_start)
            overlap_end = min(interval_end, day_end)
            if overlap_end <= overlap_start:
                continue
            if not include_past:
                overlap_start = max(overlap_start, now_local)
                if overlap_end <= overlap_start:
                    continue
            hour_weight = (overlap_end - overlap_start).total_seconds() / 3600.0
            total_wh_m2 += irradiance * min(1.0, max(0.0, hour_weight))
        return total_wh_m2 / 1000.0

    @staticmethod
    def _reading_energy_kwh(reading: dict[str, Any] | None) -> float | None:
        if not reading:
            return None
        try:
            value = float(reading["state"])
        except (KeyError, TypeError, ValueError):
            return None
        unit = str(reading.get("unit", "")).strip().casefold().replace(" ", "")
        if unit in {"kwh", "kw·h"}:
            return max(0.0, value)
        if unit in {"wh", "w·h"}:
            return max(0.0, value / 1000.0)
        return None

    @staticmethod
    def _format_reading(reading: dict[str, Any]) -> str:
        value = str(reading.get("state", "—"))
        unit = str(reading.get("unit", ""))
        try:
            numeric = float(value)
            value = f"{numeric:.0f}" if numeric.is_integer() else f"{numeric:.2f}".rstrip("0").rstrip(".")
        except (TypeError, ValueError):
            pass
        return f"{value} {unit}".strip()

    @staticmethod
    def _number(value: Any, fallback: float) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return fallback
