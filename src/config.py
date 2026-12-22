# нужно чтобы данные из openaq приходили и читались в наших ноутбуках
import os
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
ARTIFACTS_DIR = ROOT / "artifacts"
FIGURES_DIR = ROOT / "reports" / "figures"

# В экспериментальных контейнерах входные данные доступны только для чтения.
for d in ((FIGURES_DIR,) if os.getenv("ALMATYAIR_MODELS") == "1"
          else (RAW_DIR, PROCESSED_DIR, ARTIFACTS_DIR, FIGURES_DIR)):
    d.mkdir(parents=True, exist_ok=True)

load_dotenv(ROOT / ".env")
OPENAQ_API_KEY = os.getenv("OPENAQ_API_KEY")

ALMATY_CENTER = (43.2389, 76.8897)            # (широта, долгота)
ALMATY_BBOX = (43.15, 76.70, 43.40, 77.15)    # (юг, запад, север, восток)

TZ_LOCAL = "Asia/Almaty"
CALIBRATION_START = "2024-04-24"
CALIBRATION_END = "2025-11-14"
NETWORK_START = "2025-12-01"
CALIBRATION_TEST = "2025-07-01"
VALIDATION_START = "2026-09-01"
TEST_START = "2026-10-01"

SENSOR_COMMUNITY_API = "https://data.sensor.community"
SENSOR_COMMUNITY_ARCHIVE = "https://archive.sensor.community"

OPENAQ_BASE = "https://api.openaq.org/v3"
OPENAQ_REFERENCE_LOCATION_ID = 8876

OPEN_METEO_ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
OPEN_METEO_FORECAST = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_AIR_QUALITY = "https://air-quality-api.open-meteo.com/v1/air-quality"
OPEN_METEO_ELEVATION = "https://api.open-meteo.com/v1/elevation"
OPEN_METEO_RUNS = "https://single-runs-api.open-meteo.com/v1/forecast"
WEATHER_POINTS = {"center": ALMATY_CENTER, "south": (43.17, 76.93), "north": (43.34, 76.95)}


# станции рядом с эталоном: на них учим калибровку (Clarity KBTU, Clarity Respublika 4, AirGradient Qapparov)
CALIBRATION_LOCATION_IDS = [2812687, 2812784, 3243331]   # KBTU (Clarity), Respublika 4 (Clarity), Qapparov (AirGradient)

# известные поломки датчиков: location_id -> (начало, конец) периода, который не используем
# KBTU (Clarity): с апреля по сентябрь 2025 корреляция с эталоном около нуля
KNOWN_FAULTS = {2812687: ("2025-04-01", "2025-09-30")}

# Какая модель прогноза работает в сервисе (файл artifacts/<имя>.joblib).
# hourly — обучена до 31.08.2026, hourly_final — до 12.12.2026.
# Проверка на 13–19.12.2026 (src/models/forecast_backtest.py): hourly точнее на всех горизонтах,
# поэтому в сервисе hourly. Сменить модель — поменять имя здесь.
SERVICE_FORECAST = "hourly"
