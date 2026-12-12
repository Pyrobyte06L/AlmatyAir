import json
import time

import pandas as pd
import requests

from src import config

HEADERS = {"X-API-Key": config.OPENAQ_API_KEY}
RADIUS_M = 25_000      # максимальный радиус поиска, который разрешает API
PAGE_LIMIT = 1000      # сколько станций просим за один запрос

PARAMS = {
    "pm25": "pm25_sensor_id",
    "pm10": "pm10_sensor_id",
    "temperature": "temp_sensor_id",
    "relativehumidity": "rh_sensor_id",
}


def get(path, params=None, retries=5):
    url = f"{config.OPENAQ_BASE}{path}"
    for attempt in range(retries):
        r = requests.get(url, headers=HEADERS, params=params, timeout=30)
        if r.status_code == 429 or r.status_code >= 500:
            wait = max(1, int(r.headers.get("x-ratelimit-reset", 10 * (attempt + 1))))
            print(f"HTTP {r.status_code}, waiting {wait} s (attempt {attempt + 1}/{retries})")
            time.sleep(wait)
            continue
        r.raise_for_status()   
        return r.json()
    raise RuntimeError(f"OpenAQ request failed after {retries} attempts: {url}")


def fetch_locations():
    lat, lon = config.ALMATY_CENTER
    results, page = [], 1
    while True:
        data = get("/locations", {
            "coordinates": f"{lat},{lon}",
            "radius": RADIUS_M,
            "limit": PAGE_LIMIT,
            "page": page,
        })
        batch = data["results"]
        results.extend(batch)
        if len(batch) < PAGE_LIMIT:   
            break
        page += 1
    return results



def to_table(locs):
    rows = []
    for loc in locs:
        row = {
            "location_id": loc["id"],
            "name": loc["name"],
            "provider": (loc.get("provider") or {}).get("name"),
            "is_reference": bool(loc.get("isMonitor")),
            "lat": loc["coordinates"]["latitude"],
            "lon": loc["coordinates"]["longitude"],
            "first_utc": (loc.get("datetimeFirst") or {}).get("utc"),
            "last_utc": (loc.get("datetimeLast") or {}).get("utc"),
        }
        for col in PARAMS.values():
            row[col] = None
        for s in loc.get("sensors", []):
            col = PARAMS.get(s["parameter"]["name"])
            if col and row[col] is None:     
                row[col] = s["id"]
        rows.append(row)

    df = pd.DataFrame(rows)
    df["first_utc"] = pd.to_datetime(df["first_utc"], utc=True)
    df["last_utc"] = pd.to_datetime(df["last_utc"], utc=True)
    for col in PARAMS.values():
        df[col] = df[col].astype("Int64")    
    return df


def filter_almaty(df):
    south, west, north, east = config.ALMATY_BBOX
    in_box = df["lat"].between(south, north) & df["lon"].between(west, east)
    return df[in_box & df["pm25_sensor_id"].notna()].reset_index(drop=True)

def main():
    locs = fetch_locations()

    # сырой ответ сохраняем как есть: если позже понадобится другое поле, качать заново не придётся
    raw_path = config.RAW_DIR / "openaq_locations.json"
    raw_path.write_text(json.dumps(locs, ensure_ascii=False, indent=1), encoding="utf-8")

    df = filter_almaty(to_table(locs))
    df["active"] = df["last_utc"] >= pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=30)

    out = config.PROCESSED_DIR / "locations.parquet"
    df.to_parquet(out, index=False)

    print(f"Locations from API: {len(locs)}")
    print(f"With PM2.5 inside the Almaty box: {len(df)} (active in last 30 days: {df['active'].sum()})")
    print(df.groupby("provider")["active"].agg(total="size", active="sum"))
    ref = df[df["location_id"] == config.OPENAQ_REFERENCE_LOCATION_ID]
    print("Reference station:", ref[["name", "pm25_sensor_id", "first_utc", "last_utc"]].to_dict("records"))
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()