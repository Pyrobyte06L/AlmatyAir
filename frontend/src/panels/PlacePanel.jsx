import { useEffect, useState } from "react";
import { LoaderCircle } from "lucide-react";
import { api } from "@/lib/api";
import { pmColor } from "@/lib/colors";
import { formatHour, formatTime } from "@/lib/time";

// Вкладка Place: прогноз для выбранной точки. Клик по карте → ячейка 500 м → PM2.5 сейчас, график на 48 ч,
// самый чистый и самый грязный час, причины для выбранного часа, дни 3–7 и оценка района.
//
// Формат бэкенда (src/map_routing/api.py):
//   /forecast       → { run_id, issue, cell_id, hours: [{ time_utc, pm25, coverage, support, reasons: [{ text, effect }] }],
//                       days: [{ date, pm25 }] }
//   /address-score  → { year_mean, winter_mean, cleaner_than_pct, cluster: { id, name } }
// Причины — SHAP модели прогноза по трём ближайшим станциям, сгруппированные в понятные факторы (place.py).

// Суточные пороги EPA для PM2.5, как в src/models/forecast.py. Для часовых значений это ориентир
const BANDS = [
  { upTo: 9.0, label: "Good" },
  { upTo: 35.4, label: "Moderate" },
  { upTo: 55.4, label: "Unhealthy for sensitive groups" },
  { upTo: 125.4, label: "Unhealthy" },
  { upTo: 225.4, label: "Very unhealthy" },
  { upTo: Infinity, label: "Hazardous" },
];
const band = (value) => BANDS.find((b) => value <= b.upTo).label;
// Для узкого списка дней — короче, чтобы строка помещалась в панель
const shortBand = (value) => band(value).replace("Unhealthy for sensitive groups", "Unhealthy (sensitive)");

// Самый чистый и самый грязный час в ближайшие сутки, только по надёжным оценкам
function extremes(hours) {
  const next = hours.slice(1, 25).filter((h) => h.pm25 !== null && h.coverage === "reliable");
  if (!next.length) return null;
  const sorted = [...next].sort((a, b) => a.pm25 - b.pm25);
  return { cleanest: sorted[0], dirtiest: sorted[sorted.length - 1] };
}

// Столбики по часам. Клик или стрелки ← → выбирают час, карта переключается на него же
function HourChart({ hours, selected, onSelect }) {
  const width = 328;
  const height = 136;
  const top = 8;
  const bottom = 22;
  const values = hours.map((h) => h.pm25).filter((v) => v !== null);
  const max = Math.max(35, ...values);
  const step = width / hours.length;
  const y = (v) => top + (height - top - bottom) * (1 - v / max);

  function onKeyDown(e) {
    if (e.key === "ArrowRight") onSelect(Math.min(hours.length - 1, selected + 1));
    else if (e.key === "ArrowLeft") onSelect(Math.max(0, selected - 1));
    else return;
    e.preventDefault();
  }

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      className="w-full cursor-pointer rounded-md focus-visible:outline-2 focus-visible:outline-ring"
      role="slider"
      tabIndex={0}
      aria-label="Forecast hour"
      aria-valuemin={0}
      aria-valuemax={hours.length - 1}
      aria-valuenow={selected}
      aria-valuetext={`${formatHour(hours[selected].time_utc)}, ${hours[selected].pm25 ?? "no estimate"} µg/m³`}
      onKeyDown={onKeyDown}
    >
      <rect x={selected * step} y={0} width={step} height={height - bottom + 2} fill="currentColor" className="text-accent" />
      {hours.map((h, i) =>
        h.pm25 === null ? null : (
          <rect
            key={h.time_utc}
            x={i * step + 0.6}
            y={y(h.pm25)}
            width={step - 1.2}
            height={height - bottom - y(h.pm25)}
            rx="1"
            fill={pmColor(h.pm25)}
            fillOpacity={h.coverage === "reliable" ? 1 : 0.4}
          />
        ),
      )}
      {/* Прозрачные полосы на всю высоту, чтобы было легко попасть мышью */}
      {hours.map((h, i) => (
        <rect key={`hit-${h.time_utc}`} x={i * step} y={0} width={step} height={height} fill="transparent" onClick={() => onSelect(i)} />
      ))}
      <line x1="0" x2={width} y1={height - bottom} y2={height - bottom} stroke="currentColor" className="text-border" />
      {hours.map((h, i) =>
        i % 12 === 0 && i < hours.length - 6 ? (
          <text key={`t-${h.time_utc}`} x={i * step + 1} y={height - 6} className="fill-muted-foreground font-data text-[10px]">
            {formatTime(h.time_utc)}
          </text>
        ) : null,
      )}
    </svg>
  );
}

// Дата дня 3–7 приходит как местная дата YYYY-MM-DD. Полдень — чтобы часовой пояс браузера не сдвинул день
const formatDay = (date) =>
  new Date(`${date}T12:00:00`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });

// Почему прогноз на выбранный час такой. Текущий час измерен, а не предсказан, поэтому для него причин нет:
// пока выбран он, показываем причины для следующего часа
function Reasons({ hours, selected }) {
  const current = hours[selected === 0 && hours.length > 1 ? 1 : selected];
  const any = hours.some((h) => h.reasons?.length);
  let body;
  if (!any) body = <p className="text-sm text-muted-foreground">Reasons are worked out with each hourly update and will show up after the next one.</p>;
  else if (!current.reasons?.length) body = <p className="text-sm text-muted-foreground">No single factor moves this hour by more than 0.5 µg/m³.</p>;
  else
    body = (
      <ul className="space-y-1.5 text-sm">
        {current.reasons.map((r) => (
          <li key={r.text} className="flex items-baseline justify-between gap-3">
            <span>{r.text}</span>
            <span className={`font-data shrink-0 ${r.effect > 0 ? "text-destructive" : "text-primary"}`}>
              {r.effect > 0 ? "+" : "−"}{Math.abs(r.effect).toFixed(1)}
            </span>
          </li>
        ))}
      </ul>
    );
  return (
    <section aria-label="Why this forecast" className="space-y-2">
      <h3 className="text-sm font-semibold">
        Why, at <span className="font-data">{formatHour(current.time_utc)}</span>
      </h3>
      {body}
      {any && (
        <p className="text-xs text-muted-foreground">
          How many µg/m³ each factor adds or takes away, by the model&apos;s own SHAP breakdown at the three nearest stations.
          It explains the model, not the physics.
        </p>
      )}
    </section>
  );
}

// Блок, для которого бэкенд ещё не отдаёт данных
function Pending({ title, text }) {
  return (
    <section className="space-y-1 rounded-lg border border-dashed p-3">
      <h3 className="text-sm font-semibold">{title}</h3>
      <p className="text-sm text-muted-foreground">{text}</p>
    </section>
  );
}

export default function PlacePanel({ health, point, onHourChange, onReleaseChanged }) {
  const [forecast, setForecast] = useState(null);
  const [area, setArea] = useState(null);
  const [selected, setSelected] = useState(0);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState(null);

  useEffect(() => {
    if (!point) return;
    let alive = true;
    setLoading(true);
    setMessage(null);
    Promise.all([
      api.forecast(point.lat, point.lon, health.run_id),
      api.addressScore(point.lat, point.lon).catch(() => null), // оценка района необязательна
    ])
      .then(([data, score]) => {
        if (!alive) return;
        if (!data) setMessage({ text: "Point forecasts are not available on this server yet.", error: true });
        setForecast(data);
        setArea(score);
        setSelected(0);
      })
      .catch((e) => {
        if (!alive) return;
        setForecast(null);
        if (e.status === 409) {
          // Вышел новый выпуск: обновляем health, эффект перезапросит прогноз с новым run_id
          setMessage({ text: "The forecast was updated. Loading the new one…" });
          onReleaseChanged();
        } else {
          setMessage({ text: e.message, error: true });
        }
      })
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [point?.lat, point?.lon, health.run_id]); // eslint-disable-line react-hooks/exhaustive-deps

  function selectHour(index) {
    setSelected(index);
    const time = Date.parse(forecast.hours[index].time_utc);
    const mapHour = health.hours.find((h) => Date.parse(h) === time);
    if (mapHour) onHourChange(mapHour);
  }

  const hours = forecast?.hours ?? [];
  const now = hours[0];
  const current = hours[selected];
  const range = hours.length ? extremes(hours) : null;

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-lg font-semibold">Forecast for a place</h2>
        <p className="text-sm text-muted-foreground">
          {point ? (
            <span className="font-data">{point.lat.toFixed(5)}, {point.lon.toFixed(5)}</span>
          ) : (
            "Click the map to choose a place."
          )}
        </p>
      </div>

      {loading && (
        <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
          <LoaderCircle aria-hidden="true" className="size-4 motion-safe:animate-spin" /> Loading the forecast…
        </p>
      )}
      {message && (
        <p role={message.error ? "alert" : "status"} className={`text-sm ${message.error ? "text-destructive" : "text-muted-foreground"}`}>
          {message.text}
        </p>
      )}

      {now && !loading && (
        <>
          <section aria-label="Now" className="space-y-1">
            <p className="text-sm text-muted-foreground">Now, in this 500 m cell</p>
            {now.pm25 === null ? (
              <p className="text-sm">No estimate for this hour: there are no sensors close enough.</p>
            ) : (
              <p className="flex items-baseline gap-2">
                <span aria-hidden="true" className="size-3 self-center rounded-full" style={{ background: pmColor(now.pm25) }} />
                <span className="font-data text-3xl">{now.pm25}</span>
                <span className="text-sm text-muted-foreground">µg/m³, {band(now.pm25).toLowerCase()}</span>
              </p>
            )}
            {now.coverage !== "reliable" && (
              <p className="text-xs text-muted-foreground">Few sensors near this place, so the estimate is less certain.</p>
            )}
          </section>

          <section aria-label="Next 48 hours" className="space-y-2">
            <p className="text-sm font-medium">Next 48 hours</p>
            <HourChart hours={hours} selected={selected} onSelect={selectHour} />
            <p className="text-sm">
              <span className="font-data">{formatHour(current.time_utc)}</span>
              {current.pm25 === null ? ": no estimate" : `: ${current.pm25} µg/m³, ${band(current.pm25).toLowerCase()}`}
            </p>
            <p className="text-xs text-muted-foreground">
              Click a bar or use ← → to pick an hour; the map switches to it. Faded bars have few sensors nearby.
              Bands follow the EPA daily scale as a guide.
            </p>
          </section>

          <Reasons hours={hours} selected={selected} />

          {range && (
            <dl aria-label="Next 24 hours" className="grid grid-cols-2 gap-2">
              <div className="rounded-lg border bg-card p-3">
                <dt className="text-xs text-muted-foreground">Cleanest hour, 24 h</dt>
                <dd className="font-data text-sm">{formatHour(range.cleanest.time_utc)}</dd>
                <dd className="text-sm">{range.cleanest.pm25} µg/m³</dd>
              </div>
              <div className="rounded-lg border bg-card p-3">
                <dt className="text-xs text-muted-foreground">Dirtiest hour, 24 h</dt>
                <dd className="font-data text-sm">{formatHour(range.dirtiest.time_utc)}</dd>
                <dd className="text-sm">{range.dirtiest.pm25} µg/m³</dd>
              </div>
            </dl>
          )}

          {forecast.days?.length ? (
            <section className="space-y-2">
              <h3 className="text-sm font-semibold">Days 3–7, daily average, µg/m³</h3>
              <ul className="space-y-1 text-sm">
                {forecast.days.map((d) => (
                  <li key={d.date} className="flex items-center justify-between gap-3">
                    <span className="font-data whitespace-nowrap">{formatDay(d.date)}</span>
                    {d.pm25 === null ? (
                      <span className="text-muted-foreground">no estimate</span>
                    ) : (
                      <span className="flex items-center gap-2">
                        <span aria-hidden="true" className="size-2.5 rounded-full" style={{ background: pmColor(d.pm25) }} />
                        <span className="font-data">{d.pm25}</span>
                        <span className="w-36 text-muted-foreground">{shortBand(d.pm25).toLowerCase()}</span>
                      </span>
                    )}
                  </li>
                ))}
              </ul>
              <p className="text-xs text-muted-foreground">Further ahead the forecast is rougher: read it as a trend.</p>
            </section>
          ) : (
            <Pending title="Days 3–7" text="The daily outlook is built with each hourly update and will show up after the next one." />
          )}

          {area ? (
            <section className="space-y-1 rounded-lg border bg-card p-3">
              <h3 className="text-sm font-semibold">This area</h3>
              {/* В имени кластера среднее по всему типу районов. Тут показываем только тип: ниже свои числа ячейки */}
              {area.cluster && <p className="text-sm">District type: {area.cluster.name.split(":")[0].toLowerCase()}</p>}
              {area.year_mean === null ? (
                <p className="text-sm text-muted-foreground">Not enough sensor history near this place for yearly averages.</p>
              ) : (
                <p className="text-sm text-muted-foreground">
                  Over the last year: <span className="font-data text-foreground">{area.year_mean}</span> µg/m³ on average,{" "}
                  <span className="font-data text-foreground">{area.winter_mean ?? "n/a"}</span> in winter.
                  Cleaner than {area.cleaner_than_pct}% of the city.
                </p>
              )}
            </section>
          ) : (
            <Pending title="This area" text="Yearly averages and the district type are not available on this server yet." />
          )}
        </>
      )}
    </div>
  );
}
