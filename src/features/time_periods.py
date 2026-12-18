import numpy as np
import pandas as pd

from src.config import TZ_LOCAL

PERIODS = {
    "morning": "07:00–10:00",
    "day": "10:00–17:00",
    "evening": "17:00–21:00",
    "night": "21:00–07:00",
}


def period_at(targets):
    """Classify timezone-aware target times in Almaty, not forecast origins."""
    times = pd.DatetimeIndex(targets)
    if times.tz is None or times.hasnans:
        raise ValueError("Expected timezone-aware, non-missing target timestamps")
    hour = times.tz_convert(TZ_LOCAL).hour
    return np.select([hour < 7, hour < 10, hour < 17, hour < 21],
                     ["night", "morning", "day", "evening"], default="night")
