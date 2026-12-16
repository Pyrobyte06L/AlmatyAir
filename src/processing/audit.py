import pandas as pd

from src import config as c
from src.collectors.openaq import load_raw, sensor_map
from src.processing.dataset import read, sensors


def audit():
    locs = read("locations")
    raw = load_raw()
    raw = raw.merge(sensor_map(locs), how="left", on="sensor_id", validate="m:1")
    pm = raw[raw.param == "pm25"]
    ref = pm.location_id == c.OPENAQ_REFERENCE_LOCATION_ID
    weather = read("weather_hourly")
    cams = read("cams_hourly")
    geo = read("geography")
    rows = []

    def record(source, original, observed, keys):
        if observed.duplicated(keys).any():
            raise ValueError(f"Duplicate keys: {source}")
        rows.append(dict(source=source, input_rows=len(original), observed_rows=len(observed)))

    record("AirNow", pm[ref], read("observed/reference_hourly").dropna(), ["time_utc"])
    for period in ["calib", "network"]:
        record(period, pm[~ref & pm.period.eq(period)], sensors(period).dropna(subset=["pm25"]),
               ["time_utc", "location_id"])
    record("ERA5", weather, weather.dropna(), ["time_utc", "point_id"])
    record("CAMS history", cams, cams.dropna(), ["time_utc"])
    record("OSM + elevation", geo, geo.dropna(subset=["road_m", "industrial_fraction", "plant_m",
                                                       "houses_500m", "elevation"]), ["location_id"])
    runs = pd.read_parquet(c.PROCESSED_DIR / "weather_runs")
    forecast = runs.dropna(subset=["temp", "rh", "wind_speed", "wind_dir", "precip", "blh"])
    record("IFS", runs, forecast, ["point_id", "init_at", "time_utc"])
    expected = pd.date_range(pd.Timestamp(c.NETWORK_START, tz="UTC") - pd.Timedelta(days=1),
                             pm.time_utc.max() - pd.Timedelta("6h"), freq="6h")
    missing = expected.difference(runs.init_at.unique())
    print("Missing IFS cycles:", len(missing), list(missing[:10]))
    table = pd.DataFrame(rows)
    print(table)
    table.to_csv(c.FIGURES_DIR / "source_counts.csv", index=False)


if __name__ == "__main__":
    audit()
