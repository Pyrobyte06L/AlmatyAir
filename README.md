# AlmatyAir

## Quick start with Docker

Works the same on Linux, Windows and macOS. You need Docker with Compose, this repository and the runtime archive from the team's Google Drive folder.

1. Clone the repository and open its folder.
2. Unpack the runtime archive in the project root: `tar -xzf almatyair_runtime_YYYY-MM-DD.tar.gz`. It creates `data/processed/` and `artifacts/*.joblib`.
3. Copy `.env.example` to `.env` and add your OpenAQ API key.
4. Run `docker compose up -d --build`. The first build takes 5–10 minutes.
5. Open http://localhost:8088.

`web` serves the site and the API. The React site is built inside the image, so Node.js is not needed on the host. `updater` refreshes AirGradient observations and publishes a new forecast at the start of every hour. Logs: `docker compose logs -f updater`. Stop: `docker compose down`.

Use one scheduler per data directory. If you previously installed the Linux
user timer, run `systemctl --user disable --now almatyair-forecast.timer`
before starting Compose. Let any running service finish. Otherwise the host
checkout can acquire the shared lock first and Docker skips that hour.

On Linux, the containers write files as UID 1000. If `id -u` shows a different number, start with `HOST_UID=$(id -u) HOST_GID=$(id -g) docker compose up -d`.

## Project layout

| Where | What | Shared via |
| --- | --- | --- |
| `src/`, `tests/`, `docs/`, `reports/` | Code, tests, plan, metrics and figures | Git |
| `frontend/` | React site (Vite, Tailwind CSS, shadcn/ui, JavaScript) | Git |
| `data/processed/`, `artifacts/*.joblib` | Prepared tables, street graphs and trained models | Runtime archive in Google Drive |
| `data/raw/`, `artifacts/training/`, `artifacts/mlflow/`, `frontend/node_modules/`, `frontend/dist/` | Raw API caches, training caches, MLflow runs, npm packages and the site build | Not shared, rebuilt locally |

Data collection and model training run in the conda environment (Python 3.11, `requirements.txt`), not in Docker. The service uses the forecast bundle named by `SERVICE_FORECAST` in `src/config.py`. `python -m src.models.forecast_final` retrains E6 on all data (`hourly_final.joblib`). The original December comparison in `reports/figures/backtest_by_*.csv` used revised observations and E6-only rows. Those historical figures do not measure live performance. See the station backtest below.

## Frontend development

The site is in `frontend/` (React 19, Vite, Tailwind CSS, shadcn/ui). All API
calls are in `frontend/src/lib/api.js`. You need Node.js 22 or newer. Keep
Docker running for the API and start Vite with live reload:

```sh
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. Vite forwards API requests to http://127.0.0.1:8088.
To update the site on port 8088, run `docker compose up -d --build`. Without
Docker, `npm run build` creates `frontend/dist/`, and FastAPI serves it at `/`
when the folder exists.

## Optional time-of-day comparison

The [standalone HTML report](reports/time_of_day.html) compares four hourly
specialists with frozen global E6. This is an opt-in experiment, not a change
to the default forecasts. It uses **target** time in Asia/Almaty: morning
[07:00, 10:00), day [10:00, 17:00), evening [17:00, 21:00), night otherwise.

With the existing E6 hourly cache, frozen hourly bundle, observed network,
station catalog, geography and archived IFS runs already in place, run offline:

```sh
python -m src.models.time_of_day
python -m unittest discover -s tests -v
python -m src.models.time_of_day_evaluation
```

The first command only trains the four specialists in `artifacts/time_of_day/`.
The comparison writes [separate CSVs and charts](reports/figures/time_of_day)
and logs to the local MLflow experiment `M2_TimeOfDay`. The October–December
window is retrospective: it was already scored for E6. Do not tune on it.

For station inference use `src.models.time_of_day_inference.batch(issue,
observations, geography, weather)` with the same inputs as the original hourly
batch. The return value is a single DataFrame for h=0 through 48, including
the assigned period, actual method and top-three contributions. Missing weather
uses the original E3 fallback. Daily models, grid publication and the default
entry point are not affected.

## Backend models

Run from the repository root in an isolated **Python 3.11** environment.
Install with `python -m pip install -r requirements.txt`. The [project plan](docs/PLAN.md)
defines the time splits and acceptance criteria. Do not use a random row split.

### Inputs

Unpack the team archive into `data/` (not `src/data/`). Keep the original
`processed/locations.parquet` and `raw/openaq_hours/*.parquet`. No OpenAQ key
or re-download is needed for offline training. Keep all credentials in the local
`.env` only. Use an [OSM extract](https://download.geofabrik.de/asia/kazakhstan.html)
at `data/raw/osm/kazakhstan.osm.pbf` for the large building and industrial layers.
OSMnx caches boundary, road and power queries. The weather archive is resumable;
finish it before comparing models. Do not run two collectors on the same range.

```sh
python -m src.collectors.weather archive
python -m src.collectors.weather runs --workers 4
python -m src.collectors.cams
python -m src.collectors.osm
python -m src.collectors.openaq observed
python -m src.processing.audit
python -m src.processing.eda
python -m unittest discover -s tests
```

The observed tables preserve missing targets in `data/processed/observed/`.
The original interpolated tables are not training targets. Station and grid
features are joined from `geography.parquet` by location ID (negative for cells).
All time keys are UTC. Local days and calendar features use Asia/Almaty.

### Training and tracking

```sh
python -m src.models.calibration
python -m src.models.forecast hourly
python -m src.models.forecast daily
python -m src.models.mapping
python -m src.models.clusters
python -m src.models.faults
```

The calibration transfer check failed on Qapparov. This snapshot uses observed
AirGradient readings, not Clarity corrections. Reassess this decision if an
updated calibration passes transfer. M1, M3 and M4 include their own holdout
reports; do not tune on those reports. M2 selects by September validation MAE
(hourly priority: h=0–6). Run `python -m src.models.evaluation` **once** after
freezing the selection and completing the weather archive through the test period.
Training uses a disk-backed matrix; scratch files and fitted joblib bundles live
under `artifacts/`. Only load locally trained, trusted bundles.

View runs locally with
`mlflow ui --backend-store-uri sqlite:///artifacts/mlflow/tracking.db`.
This is a training database, **not** the updater's publication database.
See [reports/figures](reports/figures) for tracked comparisons and plots.

### M4 station diagnostics

Use the matching `artifacts/faults.joblib` bundle (schema 2) or regenerate it
with `python -m src.models.faults`. The legacy four-feature estimator lacks
thresholds. Run from the repository root with local AirGradient data.

```python
from src.models.faults import detect, fresh_values

values = fresh_values()
if values is not None:
    flags = detect(values)
    print(flags[flags.flagged | flags.reference_flagged].tail(20))
```

Each row covers one station and UTC day with at least 12 paired hours.
The primary flag targets spikes, persistent offsets and flat signals.
The reference flag preserves the previous six-feature detector for review.
A score is an anomaly ranking, not a probability. Keep both flags separate
and review raw readings before excluding sensors. See the
[M4 evaluation](docs/m4-fault-detection.md) for transfer limits on KBTU.

### Forecast contract

`src.models.inference.batch(issue, observations, geography, weather, cams=None)`
returns hourly station, daily station and hourly grid DataFrames. Supply a
timezone-aware hour, a wide UTC station matrix of readings available by T+10 min,
geography indexed by location ID, and forecast runs in the format returned by
`src.features.forecast.load_runs`. Supply all station columns, even if missing.
The current target is [T,T+1h); T itself is never an observed input. A missing
weather forecast triggers E3. Unsupported grid cells have no PM2.5 estimate.
SHAP values explain model output, not physical causes.

* Historical sensor arrival times are unavailable: the primary simulation assumes
  the last completed hour is available. Validation also simulates 1–2 hours of delay.
* [Open-Meteo Single Runs](https://open-meteo.com/en/docs/single-runs-api):
  ECMWF IFS, simulated publication at initialization +6h, with +8h sensitivity.
  Historical runs may include hindcasts. ERA5 is not future forecast weather.
* [CAMS via Open-Meteo](https://open-meteo.com/en/docs/air-quality-api) provides
  a continuous history without release times. It is **not** a verified historical
  forecast. The [offline E7 experiment](docs/forecast-e7.md) uses
  [Open-Meteo Single Runs](https://open-meteo.com/en/docs/single-runs-api)
  from CAMS Global (Copernicus / ECMWF) in `data/processed/cams_single.parquet`.
  Release availability is simulated. Run `python -m src.collectors.cams_single`
  and then `python -m src.models.forecast_e7` with each stage in order
  (`train`, `evaluate`, `report`). This leaves the deployed E6 artifact intact.
* [EPA PM2.5 categories](https://aqs.epa.gov/aqsweb/documents/codetables/aqi_breakpoints.html)
  are daily categories. Hourly category agreement is a concentration-band proxy,
  not a regulatory AQI. Day labels use complete local days only.
* Heating flags use the Almaty city announcements for [October 2025](https://www.gov.kz/org/almaty/press/news/details/1082126),
  [April 2026](https://www.gov.kz/org/almaty/press/news/details/1194183?lang=ru)
  and [October 2026](https://www.gov.kz/org/almaty/press/news/details/1307530?lang=ru).

Sources: OpenAQ (AirGradient, Clarity, AirNow), Open-Meteo, ECMWF/Copernicus
ERA5 and CAMS, © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
via OSMnx and Geofabrik. OSM features describe the extract date, not historical road changes.

## Local map, A-to-B comparison and loops

Run from the repository root with the project environment. Prepare the street
data once. Create an active release by following
[Publish a forecast for the map](#publish-a-forecast-for-the-map), then start
FastAPI. An existing release is available as soon as the server starts.

```sh
python -m src.map_routing.streets --bbox 76.825 43.185 77.03 43.318
python -m src.map_routing.basemap --bbox 76.825 43.185 77.03 43.318
python -m uvicorn src.map_routing.api:app --host 127.0.0.1 --port 8088
```

Build the site once with `npm run build` in `frontend/`, or run `npm run dev`
there (see [Frontend development](#frontend-development)). Open the **Route**
tab, choose a travel mode, click A and B on the map, set the departure hour
and minute and select **Compare routes**. Route distance starts and ends at the snapped points,
within 100 m of each click. The shortest route is the reference. The algorithm
tests alternative paths within a 25% detour and only shows a lower-exposure
route if the estimated reduction is at least 1% with reliable coverage along
both routes.

For A → B, set **Route length** to **At most** for a strict upper limit or
**About** (±10%) for a distance interval. The server returns the lowest estimated PM2.5 exposure
among eligible candidates with reliable data. The 25% automatic detour rule
only applies when the route length is **Any length**. If the shortest path
exceeds the upper bound, the app shows the minimum distance. If a longer
route is needed and the search finds no candidate in the interval, the app
reports that separately. It never selects a route outside the requested range.

Select **Loop** to use just the start point and a total distance from 0.3 to
50 km. Set the maximum lap count to 1, 2 or 3. The planner tests routes within
±10% of the target and chooses the lowest estimated PM2.5 exposure among
candidates with reliable coverage as the reference. Within 2% of that minimum,
the planner prefers fewer significant turns over the whole trip and longer
stretches between turns. Each lap follows the same streets and uses
its own traversal times. The search discards layouts with more than 25%
repeated distance within a lap. If only partial reliable coverage is available, the
app labels that limitation. If the search finds no loop within tolerance, it
reports that result without changing the requested distance.

Exposure is the sum of PM2.5 × minutes along the path (µg·min/m³). Each portion
uses its 500 m cell and the map hour at the actual time of traversal. A portion
crossing an hour boundary uses both hours. The figure is a concentration-time
measure. The search tests a limited set of candidates.

For the archived demo, run the following command if those hours exist in your
AirGradient table. It replaces the active release with six historical IDW layers.

```sh
python -m src.map_routing.release observed --observations data/processed/observed/sensor_hourly.parquet --hour 2026-12-15T01:00Z --hours 6
```

The site shows OpenStreetMap tiles in grayscale under the PM2.5 grid, so the
browser needs internet access for the basemap. Access restrictions for
pedestrians and bicycles apply in the corresponding routing graphs.
`GET /streets` still returns the cached street geometry.

With a local, unfiltered OSM XML extract, append `--osm PATH.osm` to both
the routing and basemap preparation commands. For a Geofabrik Kazakhstan PBF, use `osmium extract` with the same
bounding box and convert the clipped extract to XML with `osmium cat`.
Street data is © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
[Leaflet](https://leafletjs.com/) is installed as an npm package.

### Best time to walk

Select **Find the best time** in the route planner, configure an A-to-B trip or a
loop, and choose **Today** or **Tomorrow**. The planner ranks up to three
route and departure pairs by estimated exposure, allows at least one hour
between trips and requires reliable coverage along each trip. The default
hours are 07:00–22:00 Almaty time. Enable **Include overnight** to use the
full selected calendar day. The first recommendation is drawn immediately.

`POST /route/best-time` takes `day`, `include_overnight`, optional `run_id` and
a `route` object with `type` (`point-to-point` or `loop`) and the same route
settings as the manual planner. It returns departure and arrival times, route
GeoJSON and the forecast methods. E3 is labelled when present. If today's
remaining time is too short, the interface offers to try tomorrow.

### Publish a forecast for the map

If you unpacked the runtime archive, the models and `geography.parquet` are already in place: skip the import below and go to refreshing observations.
Keep the team's delivery in `artifacts-from-teammate/`. Import the trusted
hourly and mapping bundles into the project's existing `artifacts/` directory.
The importer also prepares `data/processed/geography.parquet`. If the delivery
has no geography table, it recovers the E6 station features from the validation
cache and adds the local 500 m grid for IDW. The original delivery, including
reports, daily models, and training caches, can stay in place.

```sh
python -m src.map_routing.forecast import-team artifacts-from-teammate
```

Refresh the last completed AirGradient hours before publishing. For E6,
capture an available ECMWF IFS run or supply a weather Parquet file in the
`models` format. The following example uses the run available for the local
demo on 18 December 2026. Use a recent run for subsequent releases.

```sh
python -m src.map_routing.observations --hours 24
python -m src.map_routing.forecast weather --run 2026-12-18T00:00Z
python -m src.map_routing.forecast publish --weather data/processed/map_routing/ifs_2026121800.parquet
```

The command uses the hourly part of `src.models.inference`, including the
team spatial interpolation, and atomically publishes horizons 0–48.
Without eligible forecast weather, the team bundle falls back to E3. The map
shows the variants actually used. You can browse the map hour independently
of the departure hour and minute. Live routing accepts future times within
the active release. Add `--next-hour` to start the release at the next whole UTC
hour using data already available, or `--issue` for a labelled historical replay.

### Hourly updates

The updater publishes the current forecast before catching up on older hours.
If OpenAQ returns empty or partial data, the backlog keeps the same window for
up to three attempts on separate update cycles. Complete stations are reused
from local data. If gaps remain after the third attempt, the updater logs the
number of missing station-hours and advances to the next window.

The following setup is an alternative for hosts without the Docker updater.
Run these commands from the repository root with the project environment and
an OpenAQ key in `.env`. On Linux with a user systemd session, install the timer
and start one initial update.

```sh
python -m src.map_routing.update --install-timer
systemctl --user start almatyair-forecast.service
systemctl --user list-timers almatyair-forecast.timer
journalctl --user -u almatyair-forecast.service -n 40
```

The timer starts every hour on the hour while the user service manager is
running. Each job refreshes a rolling 12-hour window from AirGradient, selects
the newest complete ECMWF IFS run observed by the start hour plus 10 minutes and
runs the existing model weights. It records a version in
`data/processed/map_routing/releases/` and atomically replaces
`release.parquet`. FastAPI reads the new version on its next request. A failed
publication leaves the previous release active. A missing weather run allows
E3, and a failed AirGradient request can reuse observations that pass the
freshness check. The job writes its inputs and result to the systemd journal.
Only one updater can run at a time. On systems without systemd, run or schedule
`python -m src.map_routing.update` directly.

After the live publication attempt, the updater catches up on older AirGradient
hours from its saved checkpoint (or the end of the local observation archive
on first use). It retrieves up to seven days of backlog per run and retries a
failed window on the next successful live refresh. Recovered measurements keep
their actual download time. Hours absent from OpenAQ remain missing.

### Station backtest

Run from the repository root with local data. Both commands work offline.

```sh
python -m src.models.forecast_backtest --mode replay
python -m src.models.forecast_backtest --mode published
```

* **replay** compares persistence, `hourly` and `hourly_final` every six hours
  at horizons 0, 1, 3, 6, 12, 24 and 48. The cutoff is issue + 10 minutes.
  Only pre-evaluation history is assumed available. Later observations require
  a recorded download time. At least three stations must have data from the
  previous six hours. Missing or incomplete local IFS runs allow fallback.
  A real publication can have an earlier cutoff.
* **published** reads the first archived live station forecast per UTC issue
  without loading weights. Each new live map gets a matching Parquet file in
  `data/processed/map_routing/releases/stations/` with the same name, run and
  grid IDs, timestamps, model filename and SHA-256, weather provenance, method
  and PM2.5 for every station and horizon (0–48). Demo and replay runs are
  excluded. Older maps cannot recover these values. Preserve both directories.

Reports go to `reports/figures/backtest/<mode>/` (override the root with
`--output`). `issues.csv` lists scheduled starts since 13 December 2026 UTC
through the last observed hour. Unavailable includes hours before station
logging began. With no eligible issues the score tables are omitted.
In published mode, `publications.csv` also lists live maps from this period,
including new releases beyond the last observed hour. Check for
`awaiting_observations` while measurements catch up. A `map_only` release
lacks a station snapshot. A `mismatch` means the snapshot disagrees with
the map's issue, run ID, grid ID or mode. Only `eligible` pairs enter selection
and individual stations may still lack measurements.
`by_h.csv` and `by_period.csv` count all station slots for eligible starts
through the last observed hour, including missing predictions. Coverage and
method shares use all slots. MAE, RMSE and bias use the `n` pairs with a
prediction and a measurement. Later revisions can change scores. Replay also
writes `paired_by_h.csv` restricted to common pairs across all three models.

### Historical forecast evaluation

Open the **Quality** tab. Choose a target date and hour in Almaty time and how
many hours earlier the forecast was made (1–48). Hours that cannot be replayed
are disabled. **Compare with measurements** recreates that forecast and draws
it on the main map. Switch between **Observed**, **Forecast** and **Error**
(forecast − observed: blue means too low, red too high). The panel shows MAE,
bias and both peaks over the cells that have both values.

The replay runs the reported E6 model (`hourly`) and IDW in memory. Sensor
hours must end by the forecast issue. Archive hours count as available on time,
because historical OpenAQ release times are unknown. Live observations count
from the time they were downloaded, so hours when the updater was offline
cannot be replayed even after the backfill. The replay assumes the ECMWF cycle
becomes available six hours after initialization and uses the existing
issue-plus-ten-minute cutoff. The panel shows the model used, including E3 when
eligible weather is unavailable. Replays use a separate weather cache and never
publish a live map release.

`GET /evaluation/range` returns the replayable target and issue hours as spans.
`GET /evaluation/cells?target=...&horizon=...` returns GeoJSON cells with
`observed`, `forecast` and `error`, plus the metrics.

For a local demo without the team bundle, train and publish the separate E3
reserve model on the local network archive. Its weights are kept apart from
the team weights. It uses the E3 features and model parameters from `models`.

```sh
python -m src.map_routing.forecast train-e3
python -m src.map_routing.observations --hours 24
python -m src.map_routing.forecast publish --demo-e3
```

To publish an existing grid already exported by `inference.batch()`, use
`python -m src.map_routing.release forecast --grid data/processed/grid_forecast.parquet
--geography data/processed/geography.parquet --issue 2026-12-15T06:00Z`.

The server reads the active release and cached street graphs from
`data/processed/map_routing/`. A new release is picked up without restarting.
Map and route requests carry the release ID so an update cannot silently mix
two forecasts. Restart the server after replacing the street graphs.
`GET /health` lists the release and available hours. `GET /map` returns
GeoJSON for the selected UTC hour, and `POST /route` returns a GeoJSON line
with distance, duration and snapping offsets. `POST /route/compare` adds a
timezone-aware `departure_utc` and returns the shortest reference, an optional
lower-exposure route, coverage, time spent per hour and the estimated reduction. `POST /route/loop` takes
`start`, `distance_km`, `max_laps`, the profile and the departure time. It
returns a closed GeoJSON line, per-lap and total distance, exposure and coverage.

For a constrained comparison, pass `"distance": {"mode": "max", "km": 10}`
or `"distance": {"mode": "around", "km": 10}` in `POST /route/compare`.
The backend returns `selected`, the applied bounds and the shortest reference.
The site sends inputs and draws the returned GeoJSON. The updater publishes one
forecast release per hour, and every route request is evaluated against that release.
