import matplotlib.pyplot as plt
import pandas as pd

from src import config as c
from src.processing.dataset import cutoff, network, pairs, read, sensors


def main():
    weather = read("weather_hourly").query("point_id == 'center'").set_index("time_utc")
    net = network()
    city = net.loc[net.index < cutoff(c.VALIDATION_START)].mean(axis=1).rename("pm25")
    joint = weather.join(city, how="inner")
    local = joint.index.tz_convert(c.TZ_LOCAL)
    d = pairs()
    d = d[d.time_utc < cutoff(c.CALIBRATION_TEST)]
    fig, axes = plt.subplots(2, 3, figsize=(15, 8), layout="constrained")
    joint.pm25.groupby(local.month).mean().plot.bar(ax=axes[0, 0], title="Monthly PM2.5", xlabel="Month")
    joint.pm25.groupby(local.hour).mean().plot(ax=axes[0, 1], title="Daily cycle", xlabel="Local hour")
    for ax, x in zip(axes[1, :2], ["wind_speed", "blh"]):
        joint.plot.hexbin(x=x, y="pm25", gridsize=32, ax=ax, mincnt=1, title=f"PM2.5 vs {x}")
    diff = d.pm25 - d.pm25_ref
    diff.groupby(pd.cut(d.rh, bins=5)).mean().plot.bar(ax=axes[0, 2], title="Sensor minus reference", xlabel="Humidity (%)")
    temp = sensors("calib").dropna(subset=["temp"]).set_index("time_utc").temp
    temp = temp[temp.index < cutoff(c.CALIBRATION_TEST)]
    corr = pd.Series({lag: temp.corr(weather.temp.shift(lag)) for lag in range(-6, 7)})
    corr.plot(ax=axes[1, 2], title="Temperature correlation", xlabel="Weather shift (hours)")
    print("Temperature alignment:", corr.round(4).to_dict())
    fig.savefig(c.FIGURES_DIR / "training_eda.png")
    plt.close(fig)


if __name__ == "__main__":
    main()
