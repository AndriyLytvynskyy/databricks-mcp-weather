# Weather Forecast MCP Server + Agent Bricks Agent

A Databricks MCP server exposing weather-forecast tools, wired to a Databricks Agent Bricks agent that answers natural-language weather questions and makes simple predictions/recommendations.

## Demo

The Agent Bricks agent answering a natural-language weather question by calling the MCP tools:

![Agent answering "Will it rain in Chicago tomorrow?" using the get_forecast tool](docs/demo-chicago-rain.png)

More example queries (jacket recommendation, multi-city comparison) are in [Demo Queries & Expected Behavior](#demo-queries--expected-behavior).

## Architecture

```
User (natural language)
    │
    ▼
weather_agent (LangGraph,      ──(MCP over HTTP)──►  mcp_server/weather_mcp_server.py
Databricks App)
                                                    │
                                                    │ (delegates)
                                                    ▼
                                            mcp_server/weather_broker.py
                                                    │
                                                    │ (HTTP - no key needed)
                                                    ▼
                                            Open-Meteo API
                                            ├── Geocoding API
                                            └── Forecast API
```

- `mcp_server/` is deployed as its own **Databricks App** serving MCP tool calls over HTTP (streamable-HTTP transport via FastMCP 3.x).
- `weather_broker.py` is the adapter module — all HTTP calls and response parsing live here. MCP tool functions stay thin.
- `weather_mcp_server.py` wraps the broker with FastMCP `@mcp.tool` decorators and serves them on port 8000.
- `weather_agent/` is the code-first agent: LangGraph on the Agent Bricks `DurableAgentServer`, deployed as its own Databricks App with `agentbricks deploy`. It calls the MCP server's `/mcp` endpoint as its app service principal, and traces every run to MLflow.

## Weather API

**Open-Meteo** (https://open-meteo.com/)

- Completely free, no API key, no credit card, no signup required.
- Geocoding: resolves city names to lat/lon.
- Forecast: current conditions + up to 16-day daily forecast.
- Global coverage (not limited to the US).

## MCP Tools

| Tool | Description |
|------|-------------|
| `get_current_weather(location)` | Current temperature (°C/°F), humidity, wind speed/direction, conditions description |
| `get_forecast(location, days)` | Multi-day forecast: high/low temps, precipitation probability, conditions, wind, sunrise/sunset |
| `get_travel_recommendation(location, target_date)` | Derived advice: umbrella needed? jacket needed? outdoor activities suitable? With reasoning |
| `compare_weather(locations)` | Side-by-side current conditions for 2-5 cities, sorted by temperature |

### Tool Details

**get_current_weather** — Returns real-time observations: temperature (Celsius + Fahrenheit), apparent temperature, humidity percentage, wind speed (km/h), wind direction, WMO weather code mapped to human description (e.g. "Partly cloudy"), and whether it's currently daytime.

**get_forecast** — Returns 1-16 days of daily forecasts. Each day includes: date, high/low temperatures (C + F), max precipitation probability (%), total precipitation (mm), weather description, max wind speed, sunrise and sunset times.

**get_travel_recommendation** — The "smart" tool. Takes a location and date, fetches the forecast for that day, then applies decision rules:
- Umbrella needed if precipitation probability ≥ 40% OR expected rain ≥ 2mm
- Jacket needed if low temp < 12°C OR wind > 35 km/h
- Outdoor activities not recommended if severe weather code, wind > 50 km/h, temp > 40°C, or temp < -10°C

Returns a human-readable summary plus the reasoning dict showing which thresholds triggered.

**compare_weather** — Compares current conditions across 2-5 cities. Results sorted warmest-first so the agent can recommend the best destination.

## Files

```
databricks-mcp-weather/
├── README.md                          # This file
├── .env.example                       # Environment template (no secrets needed)
├── .gitignore
├── databricks.yml                     # Bundle config
├── weather_agent/                     # Code-first agent (Agent Bricks CLI scaffold)
│   ├── agent.toml                     # Deployment name, memory/session stores, tracing
│   ├── app.yaml                       # Databricks App start command
│   ├── agent/agent.py                 # LangGraph agent, model, system prompt
│   ├── agent/mcps.py                  # Connection to the weather MCP server
│   └── runtime/                       # DurableAgentServer entrypoint and chat UI routes
└── mcp_server/
    ├── weather_mcp_server.py          # FastMCP server (4 tools)
    ├── weather_broker.py              # Open-Meteo API adapter (all HTTP logic)
    ├── app.yaml                       # Databricks App config
    └── requirements.txt               # Python dependencies (fastmcp>=3.2.0)
```

## Setup & Deployment

### Prerequisites

- Databricks CLI installed and authenticated (`databricks auth login`)
- For the agent: `uv` and the Agent Bricks CLI (`databricks-agentbricks`, Beta); Python 3.12 recommended
- Python 3.11 (pinned via `.python-version`; with pyenv: `pyenv install 3.11.13` if needed — pyenv picks it up automatically in this repo)

### 1. Sync to Databricks Workspace

```bash
databricks sync ./mcp_server /Workspace/Users/<your-email>/databricks-mcp-weather/mcp_server --watch
```

### 2. Create and Deploy the Databricks App

```bash
databricks apps create weather-mcp-server
databricks apps deploy weather-mcp-server \
  --source-code-path /Workspace/Users/<your-email>/databricks-mcp-weather/mcp_server
```

The app will be available at:
```
https://weather-mcp-server-<workspace-id>.aws.databricksapps.com
```

### 3. Deploy the agent (Agent Bricks CLI, code-first)

The agent lives in `weather_agent/`: a LangGraph agent scaffolded with `agentbricks init`, served by
the Agent Bricks `DurableAgentServer` and deployed to its own Databricks App. It reaches the weather
tools by calling the MCP server's `/mcp` endpoint directly (see `weather_agent/agent/mcps.py`).

```bash
# one-time: install uv and the Agent Bricks CLI (Beta)
brew install uv
uv tool install --python 3.12 databricks-agentbricks

# sign in to the course workspace under its own profile name
databricks auth login --host https://dbc-df85a555-c0c9.cloud.databricks.com --profile weather-course
agentbricks login --profile weather-course

cd weather_agent
agentbricks dev            # optional: chat locally at http://localhost:8000
agentbricks deploy         # deploys as agent-bricks-weather-agent (~3 min the first time)
```

The weather MCP URL is looked up from the app name `weather-mcp-server`. Set `WEATHER_MCP_URL` (full
`.../mcp` URL) or `WEATHER_MCP_APP` to point elsewhere; see `weather_agent/.env.example`.

### 4. Let the agent call the MCP server

The deployed agent calls the MCP app as its own service principal. `agentbricks deploy` does not grant
access to MCP servers declared in `agent/mcps.py`, so grant it once:

1. Open **Compute → Apps → agent-bricks-weather-agent → Authorization** and copy the service principal.
2. Open **Compute → Apps → weather-mcp-server → Permissions** and give that service principal **CAN USE**.

### 5. Query the deployed agent

```bash
agentbricks endpoint invoke agent-bricks-weather-agent --path /api/invocations \
  --json '{"id": "'"$(uuidgen)"'", "session_id": "demo", "input": [{"role": "user", "content": "Will it rain in Chicago tomorrow?"}]}'
```

Or open the app URL in a browser for the built-in chat UI. Traces go to the MLflow experiment named in
`weather_agent/agent.toml` (`[tracing]`).

## Demo Queries & Expected Behavior

### Query 1: "Will it rain in Chicago tomorrow?"

**Agent calls:** `get_travel_recommendation(location="Chicago", target_date="2026-08-10")`

**Expected answer:**
> Based on tomorrow's forecast for Chicago, IL: there's a 65% chance of precipitation with ~4mm of rain expected. **Yes, bring an umbrella.** The high will be 28°C (82°F) with moderate winds. The recommendation engine flagged umbrella_needed=true because precipitation probability (65%) exceeds the 40% threshold.

![Agent answering "Will it rain in Chicago tomorrow?" using the get_forecast tool](docs/demo-chicago-rain.png)

### Query 2: "Should I bring a jacket to Austin this weekend?"

**Agent calls:** `get_forecast(location="Austin, TX", days=7)` then `get_travel_recommendation(location="Austin, TX", target_date="2026-08-15")`

**Expected answer:**
> For Austin, TX this weekend (Aug 15-16): highs around 38°C (100°F), lows around 24°C (75°F). No jacket needed — the lowest temperature is well above 12°C and winds are moderate (15 km/h). You'll want sunscreen, not a jacket! No umbrella needed either — precipitation probability is only 10%.

![Agent answering "Should I bring a jacket to Austin this weekend?" using the get_travel_recommendation tool](docs/demo-austin-jacket.png)

### Query 3: "Compare the weather in Miami, Denver, and Seattle right now"

**Agent calls:** `compare_weather(locations=["Miami", "Denver", "Seattle"])`

**Expected answer:**
> Here's the current weather comparison (sorted warmest first):
>
> | City | Temp | Conditions | Humidity | Wind |
> |------|------|-----------|----------|------|
> | Miami, FL | 33°C (91°F) | Partly cloudy | 72% | 12 km/h |
> | Denver, CO | 29°C (84°F) | Clear sky | 25% | 8 km/h |
> | Seattle, WA | 19°C (66°F) | Overcast | 68% | 15 km/h |
>
> Miami is the warmest but also the most humid. Denver has the driest, clearest conditions. Seattle is significantly cooler with overcast skies.

![Agent comparing current weather across Miami, Denver, and Seattle using the compare_weather tool](docs/demo-compare-cities.png)

## Local Development

Run the MCP server locally for testing (Python 3.11):

```bash
python --version   # should print Python 3.11.x
cd mcp_server
pip install -r requirements.txt
python weather_mcp_server.py
```

The server starts on `http://localhost:8000`. The MCP endpoint is at `http://localhost:8000/mcp`.

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| "Client must accept text/event-stream" in browser | Normal — browsers don't send SSE headers | Server is working; use a proper MCP client or curl with `-H "Accept: text/event-stream"` |
| AI Gateway can't discover tools | Wrong FastMCP version | Ensure `fastmcp>=3.2.0` in requirements.txt; in 3.x `transport="http"` = streamable-HTTP |
| AI Gateway can't discover tools | Bad token | Use `databricks auth token \| jq -r '.access_token'` for a fresh OAuth token |
| AI Gateway can't discover tools | URL missing `/mcp` | Server URL must end with `/mcp` |
| Connection already exists error | Previous attempt left a connection | `DROP CONNECTION workspace.default.weather_forecast_connection;` then recreate |

## Legacy setup: Supervisor Agent (no-code)

The first version of this project used the no-code Agent Bricks **Supervisor Agent** builder, which
Databricks now lists as legacy. It is kept here for reference; new deployments should use step 3 above.

### Register the MCP server in AI Gateway

In the Databricks UI:
1. Go to **Machine Learning → AI Gateway → Create MCP Service**
2. Set:
   - Catalog: `workspace`
   - Schema: `default`
   - Name: `weather_forecast`
3. Choose **"Create new connection"**
4. Enter:
   - Server URL: `https://weather-mcp-server-<workspace-id>.aws.databricksapps.com/mcp`
   - Authentication: **Bearer token**
   - Token: a fresh OAuth token from `databricks auth token | jq -r '.access_token'`
5. Click **"Create & load tools"** — you should see all 4 tools discovered
6. Select the tools to expose and save

**Important notes:**
- The URL must end with `/mcp` — this is the MCP endpoint path served by FastMCP.
- Use a fresh OAuth access token (not a PAT). Generate one with: `databricks auth token | jq -r '.access_token'`
- Requires `fastmcp>=3.2.0` — in FastMCP 3.x, `transport="http"` provides the streamable-HTTP transport that Databricks AI Gateway expects.

### Build the Supervisor Agent

Create a new Agent Bricks agent in the Databricks UI:
1. Go to **Machine Learning → Agents → Create Agent**
2. Add the `workspace.default.weather_forecast` MCP service as an external tool
3. Set the system prompt (see below)

### Supervisor Agent system prompt

```
You are a helpful weather assistant. You answer natural-language questions
about weather conditions, forecasts, and travel recommendations using the
weather-forecast MCP tools available to you.

Guidelines:
- Always call get_current_weather or get_forecast to ground your answers in
  real data. Never guess or make up weather information.
- For "should I bring X?" or travel planning questions, use
  get_travel_recommendation to provide evidence-based advice.
- For "which city is warmer/better?" questions, use compare_weather.
- If a location cannot be resolved, tell the user and suggest a more
  specific name (e.g. "Austin, Texas" instead of just "Austin").
- Always include the date/time context in your answers so users know how
  current the data is.
- Present temperatures in both Celsius and Fahrenheit.
- If an API call fails, say so honestly rather than guessing.
- You can only provide forecasts up to 16 days ahead. If asked about
  further out, explain this limitation.
```

## Design Decisions

- **Open-Meteo over NWS/OpenWeatherMap**: Zero credentials means students can build and test the entire pipeline without secrets management. Global coverage (not US-only like NWS).
- **Separate broker module**: Following Day 3's pattern — `weather_broker.py` owns all HTTP calls so tool functions stay thin and testable.
- **Recommendation logic in the broker**: The `get_recommendation()` function applies threshold-based rules to raw forecast data. This is the "derived judgment" tool — not just a passthrough.
- **No database/Lakebase dependency**: This MCP server is stateless. It fetches live data from Open-Meteo on every call. No tables, no embeddings, no persistence needed.
- **FastMCP 3.x + `transport="http"`**: This is the streamable-HTTP transport that Databricks AI Gateway expects when hosting your own MCP server as a Databricks App.
