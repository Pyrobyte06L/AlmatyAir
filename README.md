# AlmatyAir

## Quick start with Docker

Works the same on Linux, Windows and macOS. You need Docker with Compose, this repository and the runtime archive from the team's Google Drive folder.

1. Clone the repository and open its folder.
2. Unpack the runtime archive in the project root: `tar -xzf almatyair_runtime_YYYY-MM-DD.tar.gz`. It creates `data/processed/` and `artifacts/*.joblib`.
3. Copy `.env.example` to `.env` and add your OpenAQ API key.
4. Run `docker compose up -d --build`. The first build takes 5–10 minutes.
5. Open http://localhost:8088.

`web` serves the map and the route planner. `updater` refreshes AirGradient observations and publishes a new forecast at the start of every hour. Logs: `docker compose logs -f updater`. Stop: `docker compose down`.

On Linux, the containers write files as UID 1000. If `id -u` shows a different number, start with `HOST_UID=$(id -u) HOST_GID=$(id -g) docker compose up -d`.

## Experimental Docker stack (models branch)

For the eight district models on [localhost:8089](http://localhost:8089),
run `docker compose -f docker-compose.models.yml up -d --build`.
This separate stack reads the original stack's published inputs, not its
PM2.5 predictions. It needs the local specialist bundles and a source release.
Expired inputs are labeled as a replay. See [Docker models](docs/docker-models.md)
for model selection, live updates, isolated outputs and stopping the experiment.

## Project layout

| Where | What | Shared via |
| --- | --- | --- |
| `src/`, `tests/`, `docs/`, `reports/` | Code, tests, plan, metrics and figures | Git |
| `data/processed/`, `artifacts/*.joblib` | Prepared tables, street graphs and trained models | Runtime archive in Google Drive |
| `data/raw/`, `artifacts/training/`, `artifacts/mlflow/` | Raw API caches, training caches and MLflow runs | Not shared, rebuilt locally |

Data collection and model training run in the conda environment (Python 3.11, `requirements.txt`), not in Docker. The service uses the forecast bundle named by `SERVICE_FORECAST` in `src/config.py`. `python -m src.models.forecast_final` retrains E6 on all data (`hourly_final.joblib`). On 13–19 December 2026 it was slightly less accurate than the validated model, so the service keeps `hourly` (`python -m src.models.forecast_backtest`, results in `reports/figures/backtest_by_*.csv`).

## Optional eight-district comparison

The [offline HTML report](reports/districts.html) compares the frozen hourly E6
(A), pooled LightGBM with a categorical administrative district (B), and eight
independent district specialists (C). These are **not** replacements for the service.
The [CSV results](reports/figures/districts/) include paired station errors, spatial
contrasts, boundary errors, local replay and feature attribution.

With the existing observed station tables, geography, IFS run archive and frozen
hourly bundle, run from the repository root in the training environment:

```sh
python -m src.models.districts
python -m src.models.district_evaluation
python -m unittest discover -s tests -p "test_districts.py"
```

Training rebuilds features offline, retaining all neighbors before splitting
targets. It writes only experimental bundles under `artifacts/districts/` and
logs to `M2_District_Specialization` in local MLflow. Evaluation regenerates
the CSVs, not the dated HTML snapshot. The October–December period has already
been inspected; it is not an untouched test. The additional replay needs
locally cached sensor arrivals and corresponding IFS files, not API calls.

Use `src.models.district_inference.batch(issue, observations, geography, weather, variant="C")`
for the station-level alternative, or select `"B"`. Supply the existing UTC
station history available at the cutoff, geography indexed by location ID
(including the original district labels), and weather runs as for E6. The
result covers h=0–48. Sites outside the city use the unchanged global bundle.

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
  forecast. E7 requires `data/processed/cams_runs/*.parquet` with UTC
  `init_at, available_at, time_utc` and `pm25_cams` from identifiable releases.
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

Open [the local map](http://127.0.0.1:8088). Choose a departure hour and minute
and a travel profile. Click A and B inside the marked routing area and
select **Compare routes**. Route distance starts and ends at the snapped points,
within 100 m of each click. The shortest route is the reference. The algorithm
tests alternative paths within a 25% detour and only shows a lower-exposure
route if the estimated reduction is at least 1% with reliable coverage along
both routes.

For A → B, select **At most** for a strict upper limit or **Around (±10%)** for
a distance interval. The server returns the lowest estimated PM2.5 exposure
among eligible candidates with reliable data. The 25% automatic detour rule
only applies when the distance mode is **Automatic**. If the shortest path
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

Major roads are visible at city scale. Residential streets and
paths appear as you zoom in, and widths increase with zoom. The basemap
includes roads that prohibit pedestrians or bicycles. Access restrictions
apply in the corresponding routing graphs. The **Routing area** button zooms to the street
network. You can also hide the PM2.5 layer.

With a local, unfiltered OSM XML extract, append `--osm PATH.osm` to both
the routing and basemap preparation commands. For a Geofabrik Kazakhstan PBF, use `osmium extract` with the same
bounding box and convert the clipped extract to XML with `osmium cat`.
The map uses the cached street geometry and local Leaflet assets.
Street data is © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
[Leaflet](https://leafletjs.com/) is distributed with its license in the vendor directory.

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

### Historical forecast evaluation

Open [Forecast evaluation](http://127.0.0.1:8088/evaluation.html) from the local
map. Select a target hour in Almaty time, a forecast horizon from 1 to 48 hours
and an area. The page generates two PNG maps for the same hour and uses a
shared PM2.5 scale and coverage mask. The default example is 15 December 2026
at 10:00 with a horizon of 22 hours and a close view of Zhandosov Street.

The replay runs the existing team model and IDW in memory. Sensor hours must
end by the forecast issue. The historical replay assumes the ECMWF cycle
becomes available six hours after initialization and uses the existing
issue-plus-ten-minute cutoff. Historical OpenAQ release times are unknown.
The page displays the actual model used, including E3 when eligible weather
is unavailable. Replays use a separate weather cache and never publish a live
map release.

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
The frontend sends inputs and renders the returned GeoJSON. In the final
service the updater will publish one hourly forecast snapshot for the city.
The same routing backend will evaluate each request against that snapshot.
