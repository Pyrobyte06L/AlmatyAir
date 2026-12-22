# AlmatyAir experimental Docker stack

This is an independent Compose project and image named `almatyair-models`.
It uses the existing Dockerfile. The application on [port 8089](http://localhost:8089/)
shows the **district** forecast by default. The original project and its E6
configuration on port 8088 are unchanged. No training runs at startup.

## Requirements

Use the models branch, Docker Compose v2.24+ (optional env file support), the
existing project data, and the local trained artifacts. The models are **not**
inside the image or Git. Check that the expected bundles are present before starting.

- Shared inputs: `data/processed/` with locations, geography, station observations,
  and `map_routing/` containing the original forecast release, recent observations,
  matching weather files, street graphs and basemap.
- All variants require `artifacts/mapping.joblib` and the appropriate trusted
  forecast bundles below. A basic runtime archive may not include the specialists.
- No OpenAQ key or separate data collector is needed in this stack. To obtain
  **new live** issues, run the original stack with its own API key as described
  in the [main quick start](../README.md). If the original stack is stopped,
  a previously published issue and its saved inputs are sufficient for replay.

## Start

Run these in the repository root:

```powershell
docker compose -f docker-compose.models.yml up -d --build
docker compose -f docker-compose.models.yml ps
docker compose -f docker-compose.models.yml logs --tail 30 updater
```

The web service waits for a complete release in its own variant directory.
Visit [the map](http://localhost:8089/) and [health metadata](http://localhost:8089/health).
The host port is bound to loopback only. On Linux, create the writable directory
`data/processed/map_routing_models/` first as your own user and set `HOST_UID`
and `HOST_GID` to your user and group IDs if different from 1000.

## Select a model

If absent, copy `.env.models.example` to `.env.models`. Edit the single
`FORECAST_VARIANT=district` line. Leave production's `.env` alone.

| Value | Model | Required forecast files under artifacts/ |
| --- | --- | --- |
| `district` | C: eight district specialists | hourly.joblib and districts/ bundles |
| `district_feature` | B: pooled categorical district | hourly.joblib and districts/ bundles |
| `time_of_day` | Four target-hour specialists | hourly.joblib and time_of_day/ bundles |
| `global` | Frozen global E6 control | hourly.joblib |
| `final` | E6 refit through December 12 | hourly_final.joblib |

Both district variants use the existing district loader, which checks B and
all eight specialists. The original E6 handles stations outside the city.
Forecasts use E3 when suitable weather is absent, and persistence for fresh
stations if model inference fails. Look at `methods` as well as `model` to
identify the actual methods used. A missing model file is not a reason to
silently switch to another experiment.

Recreate **only** the experimental services and reload the page:

```powershell
docker compose -f docker-compose.models.yml up -d --force-recreate --wait
```

## Input and output isolation

The updater has no network access. It polls the original atomically published
release every 30 seconds. A new source run triggers one forecast with the
same issue, local observations and referenced weather runs. Inputs are limited
to observations closed before the issue and available by the earlier of source
publication or issue +10 minutes. A missing weather file can trigger fallback.
The experimental release is not a copy of production's pollution grid.

`source_run_id` in the experimental health response identifies the original
release. Compare it with `run_id` on port 8088 before comparing the maps.
The experimental `run_id` identifies the grid used by experimental routes.
Each release contains h=0 through h=48, including the ongoing hour.
An expired source or a historical replay is marked **Forecast replay**.
Replay times and routes are historical, not current recommendations.

Shared data and model mounts are read-only. Only the experimental updater
writes `data/processed/map_routing_models/<variant>/` (active release, archive
and lock). An unsuccessful refresh retains that variant's previous release.
If no release appears, inspect the updater logs for missing source data,
missing bundles, mismatched timestamps or insufficient fresh observations.
After a failed first startup, correct the input and rerun the start command.

## Stop just this stack

```powershell
docker compose -f docker-compose.models.yml down
```

This does not remove host files or affect the original containers. Always
include `-f docker-compose.models.yml`; plain Compose commands target production.
