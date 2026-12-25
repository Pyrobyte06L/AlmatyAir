# AlmatyAir

In winter Almaty sits under a lid of smog, and the air can differ several times between streets and between hours of the same evening. AlmatyAir forecasts PM2.5 for every 500 m of the city for the next 48 hours, shows why the forecast looks the way it does, and plans walks, runs and rides through the cleaner side of town.

It is a machine learning final project (December 2026) built on classical ML only: LightGBM, scikit-learn, Isolation Forest and KMeans. The data comes from 146 AirGradient sensors via OpenAQ, ECMWF weather forecasts, Copernicus CAMS and OpenStreetMap.

## What is on the site

The site has three pages and a service with four tabs.

| Page or tab | Address | What it does |
| --- | --- | --- |
| Forecast | `#/` | Live forecast for the whole city with a 48-hour player, and why smog collects in the basin |
| How it works | `#/how` | The tools, how the forecast is made, test results and every model in the project |
| Team | `#/team` | Who made it |
| Map | `#/map` | Smooth PM2.5 field for any hour of the release, hour strip with night shading, district types from KMeans |
| Route | `#/route` | Shortest route against a lower-exposure one, length limits, loops for a run, best time to leave |
| Place | `#/place` | Forecast for one spot: 48 hours, reasons in plain words, days 3 to 7, yearly and winter averages, district type |
| Quality | `#/quality` | Replay a past forecast with only the data known at that time, compare with sensors, compare with CAMS |

Every page has a light and a dark theme. The choice is shared between the site and the service and kept in the browser.

## Quick start with Docker

This works the same on Linux, Windows and macOS. You need Docker with Compose, this repository and the runtime archive from the team's Google Drive folder.

1. Clone the repository and open its folder.
2. Unpack the runtime archive in the project root: `tar -xzf almatyair_runtime_YYYY-MM-DD.tar.gz`. It creates `data/processed/` and `artifacts/*.joblib`.
3. Copy `.env.example` to `.env` and put your OpenAQ API key in it. A free key is in your account settings on explore.openaq.org.
4. Run `docker compose up -d --build`. The first build takes 5 to 10 minutes.
5. Open http://localhost:8088.

Two containers start. `web` serves the site and the API on port 8088; the React site is built inside the image, so you do not need Node.js. `updater` downloads fresh AirGradient readings and publishes a new forecast at the start of every hour, then catches up on hours it missed while the computer was off.

```sh
docker compose logs -f updater                            # what the updater is doing
docker compose exec updater python -m src.map_routing.update   # publish a forecast right now
docker compose up -d --build                              # after pulling new code
docker compose down                                       # stop everything
```

Two things can trip you up:

* Run one scheduler per data folder. If you once installed the Linux user timer, turn it off with `systemctl --user disable --now almatyair-forecast.timer` before starting Compose, and let a running job finish. Otherwise the host checkout takes the shared lock first and Docker skips that hour.
* On Linux the containers write files as UID 1000. If `id -u` prints another number, start with `HOST_UID=$(id -u) HOST_GID=$(id -g) docker compose up -d`.

The basemap comes from OpenStreetMap tiles. The server downloads a tile when someone first opens that place and keeps it in `data/raw/tiles/` for at least a week (up to 500 MB), so streets need internet access only the first time. Do not download tiles in advance: the [OSM tile policy](https://operations.osmfoundation.org/policies/tiles/) forbids it.

## How the forecast is made

1. Every hour the updater takes the last completed hours from 146 AirGradient sensors (OpenAQ reports them with a delay of 2 to 3 hours).
2. A single LightGBM model (E6) forecasts PM2.5 at each sensor for 0 to 48 hours ahead, using lags, the time of day, the heating season, ECMWF IFS weather forecasts, neighbouring sensors and features of the place. Without fresh weather it falls back to E3, and without a model to the last measurement (E0).
3. Inverse distance weighting spreads the sensor forecasts over 2,093 cells of 500 m.
4. The release gets an ID and replaces the previous one at once. The map, routes and place forecasts all read the same release, so an update never mixes two forecasts.

Every forecast uses only data that was available when it was issued: sensor hours that ended by then and weather runs published by issue time plus 10 minutes.

| Model | What it does | Result |
| --- | --- | --- |
| M1 Calibration | Corrects low-cost sensors against reference stations | Improved Respublika (RMSE 5.90 to 5.17) but got worse on KBTU and Qapparov, so it did not transfer to AirGradient and raw readings are used |
| M2 Forecast | LightGBM for 0 to 48 hours at each sensor, daily models for days 3 to 7 | October to December test: 6 h MAE 19.7 against 30.1 for persistence, 24 h MAE 22.1 against 28.4. Day ahead against CAMS: 22.4 against 29.3 |
| M3 Mapping | Spreads sensor values over the 500 m grid | IDW 6.16, LightGBM 6.66, Random Forest 6.81 on hidden stations |
| M4 Sensor faults | Isolation Forest on spikes, offsets and flat readings against nearby sensors | Fresh week 13 to 22 December: precision 0.90, recall 0.87 on injected faults. It misses most days of a real long fault at KBTU, so flags are for review |
| District types | KMeans on daily and seasonal pollution profiles | Three types, silhouette 0.30 |

Details: [comparison with CAMS](docs/forecast-e7.md), [forecast errors](docs/forecast-quality.md), [M4 evaluation](docs/m4-fault-detection.md), [project plan](docs/PLAN.md). Metrics and charts are in [reports/figures](reports/figures).

## Repository layout

| Where | What | Shared via |
| --- | --- | --- |
| `src/collectors/` | Downloads from OpenAQ, Open-Meteo (weather and CAMS) and OpenStreetMap | Git |
| `src/processing/`, `src/features/` | Cleaning, audits and the features for every model | Git |
| `src/models/` | M1 to M4, KMeans, inference, backtests and experiments | Git |
| `src/map_routing/` | FastAPI, the hourly updater, releases, routing, place forecasts and the Quality replay | Git |
| `frontend/` | The site: React 19, Vite, Tailwind CSS, shadcn/ui, Leaflet | Git |
| `tests/`, `docs/`, `reports/` | Tests, plan and write-ups, metrics and figures | Git |
| `data/processed/`, `artifacts/*.joblib` | Prepared tables, street graphs and trained models | Runtime archive in Google Drive |
| `data/raw/`, `artifacts/training/`, `artifacts/mlflow/`, `frontend/node_modules/`, `frontend/dist/` | API caches, training caches, MLflow runs, npm packages and the site build | Not shared, rebuilt locally |

`.env`, `data/` and `artifacts/` never go into git. All time keys are UTC; Asia/Almaty is used only for features and for display.

## Working on the site

All API calls are in `frontend/src/lib/api.js`. You need Node.js 22 or newer. Keep Docker running for the API and start Vite with live reload:

```sh
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. Vite forwards API requests to http://127.0.0.1:8088. To update the site on port 8088, run `docker compose up -d --build`. Without Docker, `npm run build` creates `frontend/dist/`, and FastAPI serves it at `/` when the folder exists.

A few files worth knowing: `src/lib/field.js` turns the 500 m grid into the smooth PM2.5 field, `src/lib/layers.js` decides what each map layer shows, `src/lib/theme.js` keeps the light or dark theme, and `src/pages/Landing.jsx` holds the three site pages. Text on the site is in English; comments in the code are in Russian.

## Working with data and models

Data collection and training run in an isolated Python 3.11 environment (the team uses conda), not in Docker. Run every script from the repository root as `python -m src.<package>.<module>`.

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests
```

The [project plan](docs/PLAN.md) defines the time splits and acceptance criteria. Never use a random row split.

### Inputs

Unpack the team archive into `data/` (not `src/data/`). Keep the original `processed/locations.parquet` and `raw/openaq_hours/*.parquet`. Offline training needs no OpenAQ key and no re-download. Keep credentials in the local `.env` only. For the large building and industrial layers, put an [OSM extract](https://download.geofabrik.de/asia/kazakhstan.html) at `data/raw/osm/kazakhstan.osm.pbf`. OSMnx caches boundary, road and power queries. The weather archive can resume after a break; finish it before comparing models, and do not run two collectors on the same range.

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

The observed tables in `data/processed/observed/` keep missing targets as missing. The older interpolated tables are not training targets. Station and grid features are joined from `geography.parquet` by location ID; grid cells have negative IDs.

### Training and tracking

```sh
python -m src.models.calibration
python -m src.models.forecast hourly
python -m src.models.forecast daily
python -m src.models.mapping
python -m src.models.clusters
python -m src.models.faults
```

M2 is selected by September validation MAE, with priority on horizons 0 to 6 hours. Run `python -m src.models.evaluation` once, after the selection is frozen and the weather archive covers the test period. The October to December test for M2 and the M4 test have already been opened, so do not tune on them; compare new models on data after 12 December 2026 with the station backtest below. Training uses a disk-backed matrix, and scratch files and fitted bundles live under `artifacts/`. Only load bundles you trained yourself or got from the team.

The service uses the forecast bundle named by `SERVICE_FORECAST` in `src/config.py` (currently `hourly`, the reported E6 trained until 31 August 2026). `python -m src.models.forecast_final` retrains E6 on all data as `hourly_final.joblib`; on the fresh week it was 3 to 9% worse, so it stays an experiment.

MLflow runs are local to each computer. View them with `mlflow ui --backend-store-uri sqlite:///artifacts/mlflow/tracking.db`. This is the training database, not the updater's publication store.

### M4 station diagnostics

Use the matching `artifacts/faults.joblib` bundle (schema 2) or train it again with `python -m src.models.faults`. The old four-feature estimator has no thresholds.

```python
from src.models.faults import detect, fresh_values

values = fresh_values()
if values is not None:
    flags = detect(values)
    print(flags[flags.flagged | flags.reference_flagged].tail(20))
```

Each row is one station and UTC day with at least 12 paired hours. The primary flag looks for spikes, persistent offsets and flat signals; the reference flag keeps the previous six-feature detector for comparison. A score ranks anomalies and is not a probability, so look at the raw readings before excluding a sensor.

### Forecast contract

`src.models.inference.batch(issue, observations, geography, weather, cams=None)` returns hourly station, daily station and hourly grid DataFrames. Pass a timezone-aware hour, a wide UTC station matrix of readings available by T+10 min (all station columns, even empty ones), geography indexed by location ID, and weather runs in the format of `src.features.forecast.load_runs`. The current target is the hour [T, T+1h); T itself is never an observed input. A missing weather forecast switches to E3, and grid cells without nearby sensors get no estimate. SHAP values explain the model's output, not physical causes.

Some assumptions behind the numbers:

* Historical sensor arrival times are unknown, so the main simulation assumes the last completed hour is available. Validation also tries delays of 1 to 2 hours.
* ECMWF IFS runs come from [Open-Meteo Single Runs](https://open-meteo.com/en/docs/single-runs-api) and count as published 6 hours after initialization (8 hours as a sensitivity check). ERA5 is never used as future weather.
* [CAMS via Open-Meteo](https://open-meteo.com/en/docs/air-quality-api) gives a continuous history without release times, so it is not a verified historical forecast. The [E7 experiment](docs/forecast-e7.md) uses CAMS Global single runs instead: run `python -m src.collectors.cams_single`, then `python -m src.models.forecast_e7` with `train`, `evaluate` and `report` in that order. The deployed E6 stays untouched.
* [EPA PM2.5 categories](https://aqs.epa.gov/aqsweb/documents/codetables/aqi_breakpoints.html) are daily categories. Hourly bands on the site are a guide, not a regulatory AQI.
* Heating season dates follow the Almaty city announcements for [October 2025](https://www.gov.kz/org/almaty/press/news/details/1082126), [April 2026](https://www.gov.kz/org/almaty/press/news/details/1194183?lang=ru) and [October 2026](https://www.gov.kz/org/almaty/press/news/details/1307530?lang=ru).

### Time-of-day experiment

The [HTML report](reports/time_of_day.html) compares four specialists (morning, day, evening, night by target time in Almaty) with the frozen E6. It is an opt-in experiment and does not change the default forecasts. With the E6 cache, hourly bundle, observed network, station catalog, geography and IFS archive in place, run offline:

```sh
python -m src.models.time_of_day
python -m unittest discover -s tests -v
python -m src.models.time_of_day_evaluation
```

The first command trains the specialists into `artifacts/time_of_day/`; the evaluation writes [CSVs and charts](reports/figures/time_of_day) and logs to the MLflow experiment `M2_TimeOfDay`. The October to December window was already scored for E6, so do not tune on it. For station inference use `src.models.time_of_day_inference.batch(issue, observations, geography, weather)`.

## How the service works

### Routes

Open the Route tab, pick walk, run or bike, click A and B on the map, set the departure and press Compare routes. Distances start and end at the nearest street points, within 100 m of each click.

The shortest route is the reference. The planner tries alternatives up to 25% longer and shows one only if its estimated exposure is at least 1% lower and both routes have reliable coverage. Exposure is the sum of PM2.5 × minutes along the path (µg·min/m³): each piece of street uses its 500 m cell and the forecast hour when you actually pass it, so a walk across an hour boundary uses both hours. Because a detour adds minutes of breathing, the shortest route is often also the cleanest, especially when smog covers the whole centre evenly.

Route length can be Any length, At most (a strict limit) or About (±10%). With a limit the server picks the lowest exposure among routes inside the range; if even the shortest route is longer than the limit, the app says so and shows the minimum distance. It never returns a route outside the range.

Loop needs only a start point and a total distance from 0.3 to 50 km, done in 1, 2 or 3 laps. The planner tries loops within ±10% of the target, takes the lowest exposure with reliable coverage, and among loops within 2% of that prefers fewer turns and longer straight stretches. Layouts that repeat more than 25% of a lap are rejected.

Find the best time ranks up to three departures for today or tomorrow (07:00 to 22:00 Almaty time, or the whole day with Include overnight), at least an hour apart, with reliable coverage along each trip.

### Place

Click anywhere on the map in the Place tab. The panel shows the forecast for that 500 m cell, the cleanest and dirtiest hours of the next day, days 3 to 7, and the main reasons behind each hour. The reasons come from SHAP values of the forecast model at the three nearest stations, grouped into plain words ("Smoke is stuck under a low layer of air", "Wind is carrying the smoke away") and weighted by distance. Below are the yearly and winter averages for the cell, how it ranks in the city, and its district type. The updater computes reasons and daily forecasts together with each release.

### Quality

Choose a past hour in Almaty time and how many hours earlier the forecast was made (1 to 48). Compare with measurements rebuilds that forecast with only the data available then and draws it on the map, with Observed, Forecast and Error layers, MAE, bias and both peaks. Archive hours count as available on time because their OpenAQ release times are unknown; live hours count from the moment they were downloaded, so hours when the updater was off cannot be replayed. Below the replay is the comparison with CAMS by horizon.

### Publishing a forecast by hand

The runtime archive already contains the models and `geography.parquet`. If you received a new delivery from the team instead, keep it in `artifacts-from-teammate/` and import it:

```sh
python -m src.map_routing.forecast import-team artifacts-from-teammate
```

To run without Docker, prepare the street data once, publish a release and start FastAPI:

```sh
python -m src.map_routing.streets --bbox 76.825 43.185 77.03 43.318
python -m src.map_routing.basemap --bbox 76.825 43.185 77.03 43.318
python -m src.map_routing.observations --hours 24
python -m src.map_routing.forecast weather --run 2026-12-18T00:00Z
python -m src.map_routing.forecast publish --weather data/processed/map_routing/ifs_2026121800.parquet
python -m uvicorn src.map_routing.api:app --host 127.0.0.1 --port 8088
```

Use a recent weather run instead of 18 December. Add `--next-hour` to start the release at the next whole UTC hour, or `--issue` for a labelled historical replay. With a local OSM XML extract, append `--osm PATH.osm` to both street commands.

For an archived demo, this replaces the active release with six historical IDW layers, if those hours exist in your table:

```sh
python -m src.map_routing.release observed --observations data/processed/observed/sensor_hourly.parquet --hour 2026-12-15T01:00Z --hours 6
```

Without the team bundle you can train and publish the separate E3 reserve model:

```sh
python -m src.map_routing.forecast train-e3
python -m src.map_routing.observations --hours 24
python -m src.map_routing.forecast publish --demo-e3
```

### Hourly updates without Docker

Each update refreshes a rolling 12-hour window from AirGradient, picks the newest complete ECMWF IFS run published by the start of the hour plus 10 minutes, and runs the existing weights. It saves a version in `data/processed/map_routing/releases/` and replaces `release.parquet` in one step; FastAPI picks it up on the next request. A failed publication leaves the previous release in place. If OpenAQ returns partial data, the backlog keeps the same window for up to three attempts, then logs the missing station-hours and moves on. Recovered hours keep their real download time, up to seven days of backlog per run.

On Linux with a user systemd session:

```sh
python -m src.map_routing.update --install-timer
systemctl --user start almatyair-forecast.service
systemctl --user list-timers almatyair-forecast.timer
journalctl --user -u almatyair-forecast.service -n 40
```

On other systems, run or schedule `python -m src.map_routing.update` yourself. Only one updater can run at a time.

### Station backtest

Both modes work offline:

```sh
python -m src.models.forecast_backtest --mode replay
python -m src.models.forecast_backtest --mode published
```

`replay` compares persistence, `hourly` and `hourly_final` every six hours at horizons 0, 1, 3, 6, 12, 24 and 48, with a cutoff of issue plus 10 minutes. `published` scores the forecasts the service really published: every live release saves a station snapshot in `data/processed/map_routing/releases/stations/` with the same run and grid IDs, model file and SHA-256, weather runs, method and PM2.5 for every station and horizon. Keep both release folders; older maps cannot recover these values.

Reports go to `reports/figures/backtest/<mode>/` (change the root with `--output`). `issues.csv` lists every scheduled start since 13 December 2026 UTC. In published mode `publications.csv` marks each release as `eligible`, `awaiting_observations`, `map_only` (no station snapshot) or `mismatch`, and only eligible pairs are scored. MAE, RMSE and bias use the pairs that have both a prediction and a measurement; coverage uses all slots.

## API

`GET /health` lists the active release and its hours. Map and route requests carry the release ID, so a request made against an old release gets a 409 instead of mixed data.

| Method and path | What it returns |
| --- | --- |
| `GET /health` | Active release, model, issue time and available hours |
| `GET /map?time_utc=` | GeoJSON grid for one hour: PM2.5, coverage and support |
| `GET /forecast?lat=&lon=` | 48 hours for the cell under the point, with reasons per hour and days 3 to 7 |
| `GET /address-score?lat=&lon=` | Yearly and winter averages, place in the city, district type |
| `GET /clusters` | District types from KMeans as GeoJSON cells |
| `GET /streets` | Cached street geometry |
| `GET /tiles/{z}/{x}/{y}.png` | Basemap tile from the disk cache; outside the Almaty area it redirects to OpenStreetMap |
| `POST /route` | One route with distance, duration and snapping offsets |
| `POST /route/compare` | Shortest route, an optional lower-exposure route and the reduction; with `"distance": {"mode": "max" or "around", "km": N}` the best route inside the range |
| `POST /route/loop` | A closed loop with per-lap and total distance, exposure and coverage |
| `POST /route/best-time` | Up to three departures for today or tomorrow with routes and arrival times |
| `GET /evaluation/range` | Hours that can be replayed |
| `GET /evaluation/cells?target=&horizon=` | Replayed forecast with observed, forecast and error per cell, plus metrics |

The server reads the active release and street graphs from `data/processed/map_routing/`. A new release needs no restart; new street graphs do.

## Data and credits

OpenAQ (AirGradient, Clarity, AirNow), Open-Meteo, ECMWF IFS and ERA5, Copernicus CAMS, © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) via OSMnx and Geofabrik, [Leaflet](https://leafletjs.com/). OSM features describe the extract date, not historical road changes. Pedestrian and bicycle access rules apply in the matching routing graphs.

Forecasts are model estimates, not official air quality warnings.

Built by Miroslav Sklyar, Denis Shamrikov and Yevgeniy Frolov. Supervisor Adilet Yerkin.
