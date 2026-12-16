import pandas as pd

from src import config as c
from src.collectors.weather import fetch


def archive():
    # Склеенный ряд без даты выпуска — только для анализа, не для оценки прогноза.
    lat, lon = c.ALMATY_CENTER
    end = pd.Timestamp.now(tz="UTC").date()
    params = dict(latitude=lat, longitude=lon, start_date=c.NETWORK_START, end_date=str(end),
                  timezone="UTC", hourly="pm2_5,pm10", domains="cams_global")
    data = fetch(c.OPEN_METEO_AIR_QUALITY, params, c.RAW_DIR / f"cams_{end}.json")
    if data["utc_offset_seconds"] or data["hourly_units"]["pm2_5"] != "μg/m³":
        raise ValueError(f"Unexpected CAMS units: {data['hourly_units']}")
    df = pd.DataFrame(data["hourly"]).rename(columns={"pm2_5": "pm25_cams", "pm10": "pm10_cams"})
    df["time_utc"] = pd.to_datetime(df.pop("time"), utc=True)
    print(df.count())
    df.to_parquet(c.PROCESSED_DIR / "cams_hourly.parquet", index=False)


if __name__ == "__main__":
    archive()
