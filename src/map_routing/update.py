"""Почасовой сбор, публикация и настройка локального таймера."""

import argparse
import fcntl
import logging
import os
from pathlib import Path
import subprocess
import sys
import time

import pandas as pd
import requests

from src import config
from src.features.forecast import WEATHER, load_runs
from src.map_routing.forecast import ISSUE_DELAY, capture_weather, publish
from src.map_routing.observations import backfill, collect_recent, default_archive
from src.map_routing.release import DIRECTORY, HOUR

LOG = logging.getLogger(__name__)
UNIT = "almatyair-forecast"
LIVE_HOURS = 12


def utc_now():
    return pd.Timestamp.now(tz="UTC")


def latest_weather(issue):
    # ECMWF IFS: циклы 00/06/12/18 UTC становятся доступны с задержкой.
    expected = pd.MultiIndex.from_product(
        [config.WEATHER_POINTS, pd.date_range(issue, periods=49, freq="h")],
        names=["point_id", "time_utc"],
    )
    for init in pd.date_range(end=issue.floor("6h"), periods=4, freq="6h")[::-1]:
        try:
            path = capture_weather(init, attempts=1, timeout=15)
            runs = load_runs(path=path)
            cutoff = min(utc_now(), issue + ISSUE_DELAY)
            known = runs[runs.available_at.between(issue - 12 * HOUR, cutoff)]
            usable = known.dropna(subset=WEATHER[:-1])
            if expected.isin(usable.set_index(["point_id", "time_utc"]).index).all():
                return path
            LOG.info("ECMWF IFS %s has incomplete or late inputs for %s", init, issue)
        except (requests.RequestException, RuntimeError, ValueError) as exc:
            LOG.info("ECMWF IFS %s unavailable: %s", init, exc)
    return None


def update():
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    with (DIRECTORY / "update.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            LOG.info("A forecast update is already running")
            return

        issue = utc_now().floor("h")
        archive = default_archive()
        locations = config.PROCESSED_DIR / "locations.parquet"
        LOG.info("Updating forecast for %s", issue)
        try:
            collect_recent(archive, locations, issue, hours=LIVE_HOURS)
        except (requests.RequestException, RuntimeError) as exc:
            LOG.warning("AirGradient refresh failed: %s. Checking cached observations.", exc)
            refreshed = False
        else:
            refreshed = True
        try:
            weather = latest_weather(issue)
            LOG.info("Weather file: %s", weather.name if weather else "none, using E3")
            if utc_now().floor("h") != issue:
                raise RuntimeError("Update exceeded its hour. The active release was retained.")
            publish(archive, live_issue=issue, weather_path=weather, archive=DIRECTORY / "releases")
        finally:
            if refreshed:
                try:
                    backfill(archive, locations, issue, LIVE_HOURS)
                except (requests.RequestException, RuntimeError) as exc:
                    LOG.warning("AirGradient backfill failed and will be retried: %s", exc)


def systemd_path(path):
    # Проценты подставляет systemd, а знак доллара разворачивается в ExecStart.
    value = str(path).replace("%", "%%").replace("$", "$$")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def install_timer():
    units = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user"
    units.mkdir(parents=True, exist_ok=True)
    workspace = str(config.ROOT).replace("%", "%%")
    (units / f"{UNIT}.service").write_text(
        "[Unit]\nDescription=Publish an AlmatyAir PM2.5 forecast\n\n"
        "[Service]\nType=oneshot\nTimeoutStartSec=20min\n"
        f"WorkingDirectory={workspace}\n"
        f"ExecStart={systemd_path(Path(sys.executable))} -u -m src.map_routing.update\n",
        encoding="utf-8",
    )
    (units / f"{UNIT}.timer").write_text(
        "[Unit]\nDescription=Hourly AlmatyAir forecast update\n\n"
        "[Timer]\nOnCalendar=*-*-* *:00:00 UTC\nAccuracySec=1s\nPersistent=true\n\n"
        "[Install]\nWantedBy=timers.target\n",
        encoding="utf-8",
    )
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "--user", "enable", "--now", f"{UNIT}.timer"], check=True)

def run_forever():
    # Режим для Docker вместо таймера systemd: обновление в начале каждого часа.
    # Обновляем только в первые 10 минут часа, иначе свежие измерения не пройдут
    # проверку на утечку будущего (они «доступны» только до начала часа + 10 минут).
    # Ошибка одного обновления не останавливает цикл: остаётся активным прошлый выпуск.
    while True:
        now = utc_now()
        if now - now.floor("h") <= ISSUE_DELAY:
            try:
                update()
            except Exception:
                LOG.exception("Forecast update failed. The previous release stays active.")
        else:
            LOG.info("Started mid-hour, waiting for the next hour")
        now = utc_now()
        wake = now.floor("h") + HOUR + pd.Timedelta(minutes=2)
        LOG.info("Next update at %s", wake)
        time.sleep(max(1.0, (wake - now).total_seconds()))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--install-timer", action="store_true", help="Enable the hourly user systemd timer.")
    parser.add_argument("--loop", action="store_true", help="Update at the start of every hour (Docker).")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.install_timer:
        install_timer()
    elif args.loop:
        run_forever()
    else:
        update()


if __name__ == "__main__":
    main()
