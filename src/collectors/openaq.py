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

HOURS_DIR = config.RAW_DIR / "openaq_hours"   # сюда кладём по файлу на сенсор
CHUNK_DAYS = 40      # 40 дней = 960 часов, это меньше 1000 строк, значит, один запрос = одна страница
PAUSE_S = 1.1        # пауза между запросами: ~55 в минуту, чтобы не упираться в лимит 60

def get(path, params=None, retries=5):
    url = f"{config.OPENAQ_BASE}{path}"
    for attempt in range(retries):
        try:
            r = requests.get(url, headers=HEADERS, params=params, timeout=30)
        except requests.exceptions.RequestException as e:
            # пропал интернет, сервер не ответил вовремя и т.п. — ждём и пробуем снова
            wait = 10 * (attempt + 1)
            print(f"Network error ({type(e).__name__}), waiting {wait} s (attempt {attempt + 1}/{retries})")
            time.sleep(wait)
            continue
        if r.status_code == 429 or r.status_code >= 500:
            try:
                wait = max(1, int(float(r.headers.get("x-ratelimit-reset", 0))))
            except ValueError:
                wait = 0
            wait = wait or 10 * (attempt + 1)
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


def to_utc(t):
    # приводим любое время к UTC: если пояса нет - назначаем UTC, если есть - переводим в UTC
    t = pd.Timestamp(t)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")

def fetch_hours(sensor_id, start, end):
    # почасовые значения одного сенсора за период [start, end), кусками по CHUNK_DAYS дней
    rows = []
    t0 = to_utc(start)
    t_end = to_utc(end)
    while t0 < t_end:
        t1 = min(t0 + pd.Timedelta(days=CHUNK_DAYS), t_end)
        data = get(f"/sensors/{sensor_id}/hours", {
            "datetime_from": t0.isoformat(),
            "datetime_to": t1.isoformat(),
            "limit": PAGE_LIMIT,
        })
        for r in data["results"]:
            rows.append({
                "sensor_id": sensor_id,
                "time_utc": r["period"]["datetimeFrom"]["utc"],   # начало часа
                "value": r["value"],
                "coverage_pct": (r.get("coverage") or {}).get("percentComplete"),
            })
        time.sleep(PAUSE_S)
        t0 = t1

    df = pd.DataFrame(rows, columns=["sensor_id", "time_utc", "value", "coverage_pct"])
    df["time_utc"] = pd.to_datetime(df["time_utc"], utc=True)
    # на стыке кусков один и тот же час может прийти дважды — убираем дубли
    return df.drop_duplicates(["sensor_id", "time_utc"]).sort_values("time_utc").reset_index(drop=True)

def build_jobs(locs):
    # список заданий (sensor_id, начало, конец, метка периода)
    calib_start = config.CALIBRATION_START
    calib_end = pd.Timestamp(config.CALIBRATION_END) + pd.Timedelta(days=1)   # включаем последний день
    today = pd.Timestamp.now(tz="UTC").floor("h")
    jobs = []

    # эталон: только PM2.5, период калибровки
    ref = locs[locs["location_id"] == config.OPENAQ_REFERENCE_LOCATION_ID].iloc[0]
    jobs.append((int(ref["pm25_sensor_id"]), calib_start, calib_end, "calib"))

    # станции рядом с эталоном: все четыре параметра, период калибровки
    near = locs[locs["location_id"].isin(config.CALIBRATION_LOCATION_IDS)]
    for _, row in near.iterrows():
        for col in PARAMS.values():
            if pd.notna(row[col]):
                jobs.append((int(row[col]), calib_start, calib_end, "calib"))

    # вся сеть AirGradient: PM2.5 с начала периода сети по сегодня
    ag = locs[locs["provider"] == "AirGradient"]
    for sid in ag["pm25_sensor_id"].dropna():
        jobs.append((int(sid), config.NETWORK_START, today, "network"))
    return jobs


def download_all():
    HOURS_DIR.mkdir(parents=True, exist_ok=True)
    locs = pd.read_parquet(config.PROCESSED_DIR / "locations.parquet")
    jobs = build_jobs(locs)
    print(f"Sensor downloads planned: {len(jobs)}")
    failed = []

    for i, (sid, start, end, period) in enumerate(jobs, 1):
        path = HOURS_DIR / f"{sid}_{period}.parquet"
        if path.exists():
            continue
        try:
            df = fetch_hours(sid, start, end)
        except Exception as e:
            # один проблемный сенсор не должен останавливать всё скачивание
            print(f"[{i}/{len(jobs)}] sensor {sid} ({period}): FAILED ({type(e).__name__}: {e})")
            failed.append(sid)
            continue
        # пишем во временный файл и только потом переименовываем,
        # чтобы при обрыве на диске не остался недописанный файл
        tmp = path.with_name(path.name + ".tmp")
        df.to_parquet(tmp, index=False)
        tmp.replace(path)
        print(f"[{i}/{len(jobs)}] sensor {sid} ({period}): {len(df)} hours")

    print(f"Done. Files in {HOURS_DIR}: {len(list(HOURS_DIR.glob('*.parquet')))}")
    if failed:
        print(f"Failed sensors ({len(failed)}): {failed}. Run the same command again to retry them.")



# ---------- часть 3: сборка таблиц ----------
COL_NAMES = {"pm25_sensor_id": "pm25", "pm10_sensor_id": "pm10",
             "temp_sensor_id": "temp", "rh_sensor_id": "rh"}
VALID_RANGE = {"pm25": (0, 1000), "pm10": (0, 1000), "temp": (-50, 60), "rh": (0, 100)}
MIN_COVERAGE = 50     # час оставляем, если в нём хотя бы 50% от обычного для этого сенсора числа измерений
MAX_GAP_H = 2         # дыры до 2 часов подряд заполняем, длинные оставляем пустыми
MIN_SHARE = 0.30      # станции, у которых данные меньше чем за 30% часов периода, выкидываем
REF_SHIFT_H = 1       # на сколько часов сдвигаем эталон, чтобы его время совпало с датчиками


def sensor_map(locs):
    # таблица соответствия: sensor_id -> location_id и параметр (pm25, pm10, temp, rh)
    m = locs.melt(id_vars="location_id", value_vars=list(COL_NAMES),
                  var_name="col", value_name="sensor_id").dropna(subset=["sensor_id"])
    m["param"] = m["col"].map(COL_NAMES)
    m["sensor_id"] = m["sensor_id"].astype(int)
    return m[["sensor_id", "location_id", "param"]]

def load_raw():
    # читаем все скачанные файлы; метку периода (calib / network) берём из имени файла
    frames = []
    for path in sorted(HOURS_DIR.glob("*.parquet")):
        df = pd.read_parquet(path)
        if df.empty:
            continue
        df["period"] = path.stem.split("_")[1]
        frames.append(df)
    raw = pd.concat(frames, ignore_index=True)
    raw["sensor_id"] = raw["sensor_id"].astype(int)
    return raw

def clean_long(raw, smap):
    df = raw.merge(smap, on="sensor_id", how="inner")
    n0 = len(df)

    # полноту часа сравниваем с обычной для этого же сенсора: у Clarity OpenAQ ожидает больше
    # измерений, чем датчик присылает, поэтому абсолютные 50% у него не набираются никогда
    # Эталон уже после выравнивания должен оставаться в обучающей части.
    cutoff = df["period"].map({"calib": to_utc(config.CALIBRATION_TEST),
                               "network": to_utc(config.VALIDATION_START)})
    shift = df.location_id.eq(config.OPENAQ_REFERENCE_LOCATION_ID).astype(int) * REF_SHIFT_H
    train = df.time_utc + pd.to_timedelta(shift, unit="h") < cutoff
    typical = df.coverage_pct.where(train).groupby([df.sensor_id, df.period]).transform("median")
    rel = df["coverage_pct"] / typical
    df = df[rel.isna() | (rel >= MIN_COVERAGE / 100)]

    n1 = len(df)
    # невозможные значения: границы свои для каждого параметра
    lo = df["param"].map(lambda p: VALID_RANGE[p][0])
    hi = df["param"].map(lambda p: VALID_RANGE[p][1])
    df = df[df["value"].between(lo, hi)]
    print(f"Raw rows: {n0}; low coverage removed: {n0 - n1}; out of range removed: {n1 - len(df)}")
    return df

def fill_short_gaps(s, max_gap=MAX_GAP_H):
    # заполняем только короткие дыры (до max_gap часов подряд) внутри ряда
    isna = s.isna()
    run_id = (isna != isna.shift()).cumsum()            # номер «отрезка» одинаковых значений isna
    run_len = isna.groupby(run_id).transform("size")    # длина отрезка, в котором стоит каждая точка
    filled = s.interpolate(limit_area="inside")         # линейная интерполяция только между значениями
    return s.where(~isna | (run_len > max_gap), filled)

def to_wide(df, interpolate=False):
    wide = df.pivot_table(index=["location_id", "period", "time_utc"], columns="param",
                          values="value", aggfunc="mean")
    for p in VALID_RANGE:              # колонки нужны всегда, даже если параметр есть не у всех
        if p not in wide.columns:
            wide[p] = float("nan")
    wide = wide[list(VALID_RANGE)]
    wide.columns.name = None

    out = []
    for (loc, period), g in wide.groupby(level=["location_id", "period"]):
        g = g.droplevel(["location_id", "period"])
        full = pd.date_range(g.index.min(), g.index.max(), freq="h")   # все часы подряд, без пропусков
        g = g.reindex(full)
        if interpolate and period == "calib" and loc != config.OPENAQ_REFERENCE_LOCATION_ID:
            g = g.apply(fill_short_gaps)
        g["pm25_missing"] = g.pm25.isna()
        g.index.name = "time_utc"
        g = g.reset_index()
        g.insert(0, "location_id", loc)
        g.insert(1, "period", period)
        out.append(g)
    return pd.concat(out, ignore_index=True)

def drop_sparse(wide, locs):
    # Не используем будущие месяцы при отборе. Новые станции оставляем для инференса.
    ends = {"calib": to_utc(config.CALIBRATION_TEST), "network": to_utc(config.VALIDATION_START)}
    valid = wide.dropna(subset=["pm25"])
    train = valid[valid.time_utc < valid.period.map(ends)]
    share = train.groupby(["location_id", "period"]).time_utc.agg(hours="size", first="min").reset_index()
    share["share"] = share.hours / ((share.period.map(ends) - share["first"]) / pd.Timedelta(hours=1))
    dropped = share[share["share"] < MIN_SHARE].merge(locs[["location_id", "name"]], on="location_id")
    for _, r in dropped.iterrows():
        print(f"Dropped (only {r['share']:.0%} of hours): {r['location_id']} {r['name']} ({r['period']})")
    keys = ["location_id", "period"]
    return wide.merge(dropped[keys], on=keys, how="left_anti")

def build_tables(observed=False):
    locs = pd.read_parquet(config.PROCESSED_DIR / "locations.parquet")
    df = clean_long(load_raw(), sensor_map(locs))
    wide = drop_sparse(to_wide(df, interpolate=not observed), locs)

    is_ref = wide["location_id"] == config.OPENAQ_REFERENCE_LOCATION_ID
    reference = wide.loc[is_ref, ["time_utc", "pm25"]].rename(columns={"pm25": "pm25_ref"})

    # проверка сдвигов показала: эталон AirNow подписывает тот же час на 1 час раньше,
    # чем Clarity и AirGradient (максимум корреляции при сдвиге -1) - выравниваем по датчикам
    reference["time_utc"] = reference["time_utc"] + pd.Timedelta(hours=REF_SHIFT_H)

    sensors = wide.loc[~is_ref].reset_index(drop=True)

    directory = config.PROCESSED_DIR / "observed" if observed else config.PROCESSED_DIR
    directory.mkdir(exist_ok=True)
    reference.to_parquet(directory / "reference_hourly.parquet", index=False)
    sensors.to_parquet(directory / "sensor_hourly.parquet", index=False)

    print(f"reference_hourly: {len(reference)} rows, {reference['time_utc'].min()} .. {reference['time_utc'].max()}")
    print(f"sensor_hourly: {len(sensors)} rows")
    print(sensors.groupby("period").agg(locations=("location_id", "nunique"), rows=("time_utc", "size"), start=("time_utc", "min"), end=("time_utc", "max")))
    print(sensors[["pm25", "pm10", "temp", "rh"]].describe().round(1))


if __name__ == "__main__":
    import sys
    step = sys.argv[1] if len(sys.argv) > 1 else "locations"
    if step == "locations":
        main()
    elif step == "hours":
        download_all()
    elif step in ("tables", "observed"):
        build_tables(observed=step == "observed")
    else:
        print(f"Unknown step: {step}. Use 'locations', 'hours', 'tables' or 'observed'.")
