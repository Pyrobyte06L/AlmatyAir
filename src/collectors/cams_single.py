# Собираем отдельные прогнозы CAMS Global из Open-Meteo для эксперимента E7.
# Вход — даты и центр Алматы из конфигурации, выход — локальный кэш JSON и таблица Parquet.
# Запуск из корня: python -m src.collectors.cams_single

from concurrent.futures import ThreadPoolExecutor
from time import sleep

import pandas as pd
import requests

from src import config as c
from src.collectors.weather import fetch

CACHE = c.RAW_DIR / "cams" / "single"
FILE = c.PROCESSED_DIR / "cams_single.parquet"
INIT = pd.date_range("2026-04-02T00Z", "2026-12-22T00Z", freq="12h")


def unpack(payload, init):
    if payload["utc_offset_seconds"] != 0 or payload["hourly_units"]["pm2_5"] != "μg/m³":
        raise ValueError("Unexpected CAMS units or time zone")
    frame = pd.DataFrame(payload["hourly"]).rename(columns={"pm2_5": "pm25_cams"})
    frame["time_utc"] = pd.to_datetime(frame.pop("time"), utc=True)
    if not pd.DatetimeIndex(frame.time_utc).equals(pd.date_range(init, periods=96, freq="h")):
        raise ValueError("Unexpected CAMS time axis")
    if not frame.pm25_cams.notna().any() or frame.pm25_cams.lt(0).any():
        raise ValueError("Invalid or empty CAMS forecast")
    return frame.assign(init_at=init, point_id="center")


def download(init):
    lat, lon = c.ALMATY_CENTER
    params = dict(latitude=lat, longitude=lon, hourly="pm2_5", models="cams_global",
                  run=init.strftime("%Y-%m-%dT%H:%M"), forecast_hours=96)
    cache = CACHE / f"{init:%Y%m%d%H}.json"
    try:
        if not cache.exists():
            sleep(.25)
        return unpack(fetch(c.OPEN_METEO_RUNS, params, cache, attempts=2, timeout=20), init)
    except (requests.RequestException, RuntimeError, ValueError) as error:
        print(init, str(error)[:160], flush=True)
        return None


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=3) as pool:
        runs = [r for r in pool.map(download, INIT) if r is not None]
    print(f"Usable runs: {len(runs)}/{len(INIT)}")
    if runs:
        pd.concat(runs, ignore_index=True).to_parquet(FILE, index=False)
