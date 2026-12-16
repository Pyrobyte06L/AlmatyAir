import numpy as np
import pandas as pd
from scipy.spatial.distance import cdist

from src import config as c

OBSERVED = c.PROCESSED_DIR / "observed"


def read(name):
    return pd.read_parquet(c.PROCESSED_DIR / f"{name}.parquet")


def stations():
    loc = read("locations").set_index("location_id")
    points = np.array(list(c.WEATHER_POINTS.values()))
    scale = [111, 81]
    nearest = cdist(loc[["lat", "lon"]].values * scale, points * scale).argmin(axis=1)
    loc["point_id"] = np.array(list(c.WEATHER_POINTS))[nearest]
    return loc


def sensors(period):
    return pd.read_parquet(OBSERVED / "sensor_hourly.parquet", filters=[("period", "=", period)])


def pairs():
    d = sensors("calib")[["location_id", "time_utc", "pm25"]].dropna()
    for station, (first, last) in c.KNOWN_FAULTS.items():
        bad = d.time_utc.between(pd.Timestamp(first, tz="UTC"),
                                 pd.Timestamp(last, tz="UTC") + pd.Timedelta(days=1), inclusive="left")
        d = d[~(d.location_id.eq(station) & bad)]
    d = d.merge(read("observed/reference_hourly").dropna(), on="time_utc", validate="m:1")
    d["hour"] = d.time_utc.dt.tz_convert(c.TZ_LOCAL).dt.hour
    d["point_id"] = d.location_id.map(stations().point_id)
    w = read("weather_hourly")
    return d.merge(w[["time_utc", "point_id", "temp", "rh"]], on=["time_utc", "point_id"],
                   validate="m:1").dropna(subset=["temp", "rh"])


def network():
    values = sensors("network").pivot(index="time_utc", columns="location_id", values="pm25")
    return values.asfreq("h").astype("float32")


def cutoff(date):
    return pd.Timestamp(date, tz="UTC")
