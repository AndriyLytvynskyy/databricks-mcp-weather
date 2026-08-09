"""
Open-Meteo weather API adapter.

This module contains all HTTP calls and response parsing for the Open-Meteo
API (https://open-meteo.com/). It provides clean dicts to the MCP tool layer
so that @mcp.tool functions stay thin.

Open-Meteo is completely free, requires no API key, and has generous rate
limits — ideal for a teaching/demo MCP server.

APIs used:
  - Geocoding: https://geocoding-api.open-meteo.com/v1/search
  - Current + Forecast: https://api.open-meteo.com/v1/forecast
"""

import logging
from datetime import date, datetime, timezone

import requests

logger = logging.getLogger("weather-broker")

_GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_TIMEOUT = 15


# ─── Geocoding ────────────────────────────────────────────────────────────────

def geocode(location: str) -> dict:
    """
    Resolve a city/place name to latitude, longitude, and metadata.

    Args:
        location: A place name, e.g. "Chicago", "Austin, TX", "Paris".

    Returns:
        A dict with name, country, latitude, longitude, timezone, and
        admin1 (state/region). Raises RuntimeError if not found.
    """
    resp = requests.get(
        _GEOCODING_URL,
        params={"name": location, "count": 1, "language": "en", "format": "json"},
        timeout=_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()

    results = data.get("results")
    if not results:
        raise RuntimeError(
            f"Could not resolve location '{location}'. "
            "Try a more specific name like 'Austin, Texas' or 'London, UK'."
        )

    hit = results[0]
    return {
        "name": hit.get("name", location),
        "country": hit.get("country", ""),
        "admin1": hit.get("admin1", ""),  # state / region
        "latitude": hit["latitude"],
        "longitude": hit["longitude"],
        "timezone": hit.get("timezone", "UTC"),
    }


# ─── Current Weather ──────────────────────────────────────────────────────────

def get_current_weather(latitude: float, longitude: float, timezone_str: str = "auto") -> dict:
    """
    Fetch current conditions for a lat/lon from Open-Meteo.

    Returns:
        Dict with temperature_c, temperature_f, humidity_pct, wind_speed_kmh,
        wind_direction_deg, weather_code, weather_description, is_day, and
        observation_time (ISO).
    """
    params = {
        "latitude": latitude,
        "longitude": longitude,
        "current": (
            "temperature_2m,relative_humidity_2m,apparent_temperature,"
            "weather_code,wind_speed_10m,wind_direction_10m,is_day"
        ),
        "temperature_unit": "celsius",
        "wind_speed_unit": "kmh",
        "timezone": timezone_str,
    }

    resp = requests.get(_FORECAST_URL, params=params, timeout=_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()

    current = data.get("current", {})
    temp_c = current.get("temperature_2m")
    temp_f = round(temp_c * 9 / 5 + 32, 1) if temp_c is not None else None

    return {
        "temperature_c": temp_c,
        "temperature_f": temp_f,
        "apparent_temperature_c": current.get("apparent_temperature"),
        "humidity_pct": current.get("relative_humidity_2m"),
        "wind_speed_kmh": current.get("wind_speed_10m"),
        "wind_direction_deg": current.get("wind_direction_10m"),
        "weather_code": current.get("weather_code"),
        "weather_description": _wmo_description(current.get("weather_code")),
        "is_day": bool(current.get("is_day")),
        "observation_time": current.get("time"),
    }


# ─── Multi-Day Forecast ───────────────────────────────────────────────────────

def get_forecast(
    latitude: float,
    longitude: float,
    days: int = 5,
    timezone_str: str = "auto",
) -> list[dict]:
    """
    Fetch a multi-day daily forecast from Open-Meteo.

    Args:
        latitude/longitude: Coordinates.
        days: Number of forecast days (1-16).
        timezone_str: IANA timezone or "auto".

    Returns:
        A list of dicts (one per day) with date, temp_max_c, temp_max_f,
        temp_min_c, temp_min_f, precipitation_probability_max,
        precipitation_sum_mm, weather_code, weather_description,
        wind_speed_max_kmh, sunrise, sunset.
    """
    days = max(1, min(16, days))

    params = {
        "latitude": latitude,
        "longitude": longitude,
        "daily": (
            "temperature_2m_max,temperature_2m_min,"
            "precipitation_probability_max,precipitation_sum,"
            "weather_code,wind_speed_10m_max,sunrise,sunset"
        ),
        "temperature_unit": "celsius",
        "wind_speed_unit": "kmh",
        "timezone": timezone_str,
        "forecast_days": days,
    }

    resp = requests.get(_FORECAST_URL, params=params, timeout=_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()

    daily = data.get("daily", {})
    dates = daily.get("time", [])
    results = []

    for i, d in enumerate(dates):
        temp_max_c = daily["temperature_2m_max"][i]
        temp_min_c = daily["temperature_2m_min"][i]
        results.append({
            "date": d,
            "temp_max_c": temp_max_c,
            "temp_max_f": round(temp_max_c * 9 / 5 + 32, 1) if temp_max_c is not None else None,
            "temp_min_c": temp_min_c,
            "temp_min_f": round(temp_min_c * 9 / 5 + 32, 1) if temp_min_c is not None else None,
            "precipitation_probability_max": daily["precipitation_probability_max"][i],
            "precipitation_sum_mm": daily["precipitation_sum"][i],
            "weather_code": daily["weather_code"][i],
            "weather_description": _wmo_description(daily["weather_code"][i]),
            "wind_speed_max_kmh": daily["wind_speed_10m_max"][i],
            "sunrise": daily["sunrise"][i],
            "sunset": daily["sunset"][i],
        })

    return results


# ─── Recommendation Logic ─────────────────────────────────────────────────────

def get_recommendation(forecast_day: dict) -> dict:
    """
    Generate a simple recommendation based on a single day's forecast.

    This is where we add derived judgment — not just a passthrough of raw
    API data, but actionable advice built from it.

    Args:
        forecast_day: One element from get_forecast()'s return list.

    Returns:
        Dict with umbrella_needed, jacket_needed, outdoor_suitable,
        summary (human-readable recommendation string), and the
        reasoning dict showing which thresholds triggered.
    """
    precip_prob = forecast_day.get("precipitation_probability_max") or 0
    precip_mm = forecast_day.get("precipitation_sum_mm") or 0
    temp_max_c = forecast_day.get("temp_max_c")
    temp_min_c = forecast_day.get("temp_min_c")
    wind_kmh = forecast_day.get("wind_speed_max_kmh") or 0
    weather_code = forecast_day.get("weather_code") or 0

    # Decision rules
    umbrella_needed = precip_prob >= 40 or precip_mm >= 2.0
    jacket_needed = (temp_min_c is not None and temp_min_c < 12) or wind_kmh > 35

    # Outdoor suitability score (simple heuristic)
    outdoor_suitable = True
    outdoor_reasons = []

    if weather_code >= 65:  # heavy rain / snow / thunderstorm codes
        outdoor_suitable = False
        outdoor_reasons.append("severe weather expected")
    if wind_kmh > 50:
        outdoor_suitable = False
        outdoor_reasons.append(f"high winds ({wind_kmh} km/h)")
    if temp_max_c is not None and temp_max_c > 40:
        outdoor_suitable = False
        outdoor_reasons.append(f"extreme heat ({temp_max_c}°C)")
    if temp_min_c is not None and temp_min_c < -10:
        outdoor_suitable = False
        outdoor_reasons.append(f"extreme cold ({temp_min_c}°C)")

    # Build summary string
    parts = []
    if umbrella_needed:
        parts.append(f"Bring an umbrella ({precip_prob}% chance of rain, {precip_mm}mm expected)")
    if jacket_needed:
        reason = f"low of {temp_min_c}°C" if (temp_min_c is not None and temp_min_c < 12) else f"wind {wind_kmh} km/h"
        parts.append(f"Bring a jacket ({reason})")
    if not outdoor_suitable:
        parts.append(f"Outdoor activities not recommended: {'; '.join(outdoor_reasons)}")
    if not parts:
        parts.append("Great conditions — no special gear needed, enjoy your day!")

    return {
        "date": forecast_day.get("date"),
        "umbrella_needed": umbrella_needed,
        "jacket_needed": jacket_needed,
        "outdoor_suitable": outdoor_suitable,
        "summary": " | ".join(parts),
        "reasoning": {
            "precipitation_probability": precip_prob,
            "precipitation_mm": precip_mm,
            "temp_min_c": temp_min_c,
            "temp_max_c": temp_max_c,
            "wind_speed_max_kmh": wind_kmh,
            "weather_code": weather_code,
            "weather_description": forecast_day.get("weather_description", ""),
        },
    }


# ─── WMO Weather Code Descriptions ───────────────────────────────────────────

def _wmo_description(code: int | None) -> str:
    """Map a WMO weather interpretation code to a human description."""
    if code is None:
        return "Unknown"
    _WMO_CODES = {
        0: "Clear sky",
        1: "Mainly clear",
        2: "Partly cloudy",
        3: "Overcast",
        45: "Foggy",
        48: "Depositing rime fog",
        51: "Light drizzle",
        53: "Moderate drizzle",
        55: "Dense drizzle",
        56: "Light freezing drizzle",
        57: "Dense freezing drizzle",
        61: "Slight rain",
        63: "Moderate rain",
        65: "Heavy rain",
        66: "Light freezing rain",
        67: "Heavy freezing rain",
        71: "Slight snowfall",
        73: "Moderate snowfall",
        75: "Heavy snowfall",
        77: "Snow grains",
        80: "Slight rain showers",
        81: "Moderate rain showers",
        82: "Violent rain showers",
        85: "Slight snow showers",
        86: "Heavy snow showers",
        95: "Thunderstorm",
        96: "Thunderstorm with slight hail",
        99: "Thunderstorm with heavy hail",
    }
    return _WMO_CODES.get(code, f"Unknown (code {code})")
