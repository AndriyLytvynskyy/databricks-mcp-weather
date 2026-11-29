"""
Weather Forecast MCP server.

Exposes weather tools over MCP (Model Context Protocol) so a Databricks
Agent Bricks agent can call them like any other tool:
    - get_current_weather(location)
    - get_forecast(location, days)
    - get_travel_recommendation(location, date)

These tools are backed by the Open-Meteo API (free, no key required).
All HTTP/parsing logic lives in weather_broker.py — tool functions here
stay thin and focused on validation + formatting.

Deploy this as its own Databricks App (same app.yaml + FastMCP entrypoint
pattern documented at
https://docs.databricks.com/aws/en/agents/mcp-tools/custom-mcp), separate
from any dashboard app, so an Agent Bricks agent (or any MCP client) can
register its URL as an external MCP server.

Run locally:
    python weather_mcp_server.py
"""

import logging
import os
from datetime import date

import weather_broker
from fastmcp import FastMCP

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("weather-mcp-server")

mcp = FastMCP("weather-forecast")


# ─── Tool 1: Current Conditions ──────────────────────────────────────────────

@mcp.tool
def get_current_weather(location: str) -> dict:
    """
    Get current weather conditions for a location.

    Returns temperature (Celsius and Fahrenheit), humidity, wind speed,
    wind direction, and a human-readable description of conditions.

    Args:
        location: City or place name, e.g. "Chicago", "Austin, TX",
                  "London, UK". Will be geocoded automatically.

    Returns:
        A dict with location metadata and current conditions including
        temperature_c, temperature_f, humidity_pct, wind_speed_kmh,
        weather_description, and observation_time.
    """
    try:
        geo = weather_broker.geocode(location)
        current = weather_broker.get_current_weather(
            geo["latitude"], geo["longitude"], geo["timezone"]
        )
        return {
            "status": "success",
            "location": {
                "name": geo["name"],
                "region": geo["admin1"],
                "country": geo["country"],
                "latitude": geo["latitude"],
                "longitude": geo["longitude"],
            },
            "current": current,
        }
    except Exception as e:
        logger.exception(f"Failed to get current weather for '{location}'")
        return {
            "status": "error",
            "message": str(e),
        }


# ─── Tool 2: Multi-Day Forecast ──────────────────────────────────────────────

@mcp.tool
def get_forecast(location: str, days: int = 5) -> dict:
    """
    Get a multi-day weather forecast for a location.

    Returns daily high/low temperatures, precipitation probability,
    weather conditions, wind speed, and sunrise/sunset times.

    Args:
        location: City or place name, e.g. "Chicago", "Austin, TX".
        days: Number of forecast days (1-16, default 5).

    Returns:
        A dict with location metadata and a list of daily forecasts,
        each containing date, temp_max/min (C and F),
        precipitation_probability_max, weather_description,
        wind_speed_max_kmh, sunrise, and sunset.
    """
    try:
        geo = weather_broker.geocode(location)
        forecast = weather_broker.get_forecast(
            geo["latitude"], geo["longitude"], days=days, timezone_str=geo["timezone"]
        )
        return {
            "status": "success",
            "location": {
                "name": geo["name"],
                "region": geo["admin1"],
                "country": geo["country"],
                "latitude": geo["latitude"],
                "longitude": geo["longitude"],
            },
            "days_requested": days,
            "forecast": forecast,
        }
    except Exception as e:
        logger.exception(f"Failed to get forecast for '{location}'")
        return {
            "status": "error",
            "message": str(e),
        }


# ─── Tool 3: Travel Recommendation ───────────────────────────────────────────

@mcp.tool
def get_travel_recommendation(location: str, target_date: str = "") -> dict:
    """
    Get a travel/activity recommendation for a location on a specific date.

    This tool provides derived judgment — not just raw data, but actionable
    advice: whether to bring an umbrella, pack a jacket, or avoid outdoor
    activities. It uses precipitation probability, temperature, wind, and
    weather severity to make recommendations.

    Decision rules:
      - Umbrella needed if precipitation probability >= 40% or expected rain >= 2mm
      - Jacket needed if low temp < 12°C or wind > 35 km/h
      - Outdoor not recommended if severe weather code, wind > 50 km/h,
        temp > 40°C, or temp < -10°C

    Args:
        location: City or place name, e.g. "Austin, TX".
        target_date: ISO date string (YYYY-MM-DD). If empty or today,
                     uses tomorrow's forecast. Must be within the next
                     16 days.

    Returns:
        A dict with umbrella_needed, jacket_needed, outdoor_suitable,
        a human-readable summary, and the reasoning (threshold values
        that triggered each recommendation).
    """
    try:
        geo = weather_broker.geocode(location)

        # Determine which forecast day to use
        today = date.today()
        if target_date:
            try:
                req_date = date.fromisoformat(target_date)
            except ValueError:
                return {
                    "status": "error",
                    "message": f"Invalid date format: '{target_date}'. Use YYYY-MM-DD.",
                }
        else:
            # Default to tomorrow
            from datetime import timedelta
            req_date = today + timedelta(days=1)

        days_ahead = (req_date - today).days
        if days_ahead < 0:
            return {
                "status": "error",
                "message": "Cannot provide recommendations for past dates.",
            }
        if days_ahead > 15:
            return {
                "status": "error",
                "message": "Forecast data only available up to 16 days ahead.",
            }

        # Fetch enough days to include the target date
        forecast_days = max(days_ahead + 1, 1)
        forecast = weather_broker.get_forecast(
            geo["latitude"], geo["longitude"],
            days=forecast_days, timezone_str=geo["timezone"],
        )

        # Find the matching day
        target_str = req_date.isoformat()
        matching_day = None
        for day in forecast:
            if day["date"] == target_str:
                matching_day = day
                break

        if not matching_day:
            # Use the last available day if exact match not found
            matching_day = forecast[-1] if forecast else None

        if not matching_day:
            return {
                "status": "error",
                "message": "No forecast data available for the requested date.",
            }

        recommendation = weather_broker.get_recommendation(matching_day)

        return {
            "status": "success",
            "location": {
                "name": geo["name"],
                "region": geo["admin1"],
                "country": geo["country"],
            },
            "recommendation": recommendation,
        }
    except Exception as e:
        logger.exception(f"Failed to get recommendation for '{location}'")
        return {
            "status": "error",
            "message": str(e),
        }


# ─── Tool 4 (Stretch): Compare Weather Across Cities ─────────────────────────

@mcp.tool
def compare_weather(locations: list[str]) -> dict:
    """
    Compare current weather conditions across multiple cities side-by-side.

    Useful for deciding which destination has better weather right now,
    or for getting a quick overview of conditions in several places.

    Args:
        locations: A list of 2-5 city/place names to compare,
                   e.g. ["Chicago", "Miami", "Denver"].

    Returns:
        A dict with a list of city comparisons (temperature, conditions,
        humidity, wind) sorted by temperature descending.
    """
    if not locations or len(locations) < 2:
        return {
            "status": "error",
            "message": "Provide at least 2 locations to compare.",
        }
    if len(locations) > 5:
        return {
            "status": "error",
            "message": "Maximum 5 locations for comparison.",
        }

    results = []
    errors = []

    for loc in locations:
        try:
            geo = weather_broker.geocode(loc)
            current = weather_broker.get_current_weather(
                geo["latitude"], geo["longitude"], geo["timezone"]
            )
            results.append({
                "location": f"{geo['name']}, {geo['admin1']}" if geo["admin1"] else geo["name"],
                "country": geo["country"],
                "temperature_c": current["temperature_c"],
                "temperature_f": current["temperature_f"],
                "humidity_pct": current["humidity_pct"],
                "wind_speed_kmh": current["wind_speed_kmh"],
                "weather_description": current["weather_description"],
                "is_day": current["is_day"],
            })
        except Exception as e:
            logger.exception(f"Failed to get weather for '{loc}' in comparison")
            errors.append({"location": loc, "error": str(e)})

    # Sort by temperature descending (warmest first)
    results.sort(key=lambda x: x.get("temperature_c") or -999, reverse=True)

    return {
        "status": "success",
        "comparison": results,
        "errors": errors if errors else None,
    }


# ─── Entrypoint ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    # Databricks Apps route external HTTP traffic to this port via app.yaml;
    # streamable-http is the transport Databricks' MCP client/gateway expects.
    port = int(os.getenv("DATABRICKS_APP_PORT", os.getenv("PORT", "8000")))
    mcp.run(transport="http", host="0.0.0.0", port=port)
