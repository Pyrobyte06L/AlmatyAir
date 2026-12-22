import { useEffect, useState } from "react";
import { LoaderCircle, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { formatHour } from "@/lib/time";
import { PROFILES, ROUTE_STYLES, formatDuration, formatKm } from "@/lib/routing";

// Линии для карты: снизу кратчайший, сверху маршрут с меньшим воздействием
function layersFor(data) {
  const version = Date.now(); // новый ключ — react-leaflet перерисует линию
  if (!data.cleaner) return [{ id: "shortest", feature: data.shortest, style: ROUTE_STYLES.recommended, version }];
  return [
    { id: "shortest", feature: data.shortest, style: ROUTE_STYLES.shortest, version },
    { id: "cleaner", feature: data.cleaner, style: ROUTE_STYLES.recommended, version },
  ];
}

function summary(data) {
  if (data.cleaner) return `${data.reduction_pct.toFixed(1)}% lower estimated exposure than the shortest route.`;
  if (data.status === "insufficient_coverage") return "Reliable PM2.5 coverage is incomplete along the shortest route.";
  return `No clear exposure reduction found within a ${data.max_detour_pct}% detour.`;
}

// Карточка маршрута: значок линии такой же, как на карте (сплошная или пунктир), чтобы не различать только цветом
function RouteCard({ title, tone, properties }) {
  const { distance_m, duration_s, mean_pm25, exposure, reliable_pct, hours } = properties;
  const line = tone === "recommended" ? "border-solid border-primary" : "border-dashed border-slate-600";
  return (
    <article className="space-y-1 rounded-lg border bg-card p-3">
      <h3 className="flex items-center gap-2 text-sm font-semibold">
        <span aria-hidden="true" className={`inline-block w-6 border-t-4 ${line}`} />
        {title}
      </h3>
      <p className="font-data text-sm">{formatKm(distance_m)} · {formatDuration(duration_s)}</p>
      <p className="text-sm text-muted-foreground">
        {exposure === null ? (
          "PM2.5 estimate incomplete for this route."
        ) : (
          <>
            Mean <span className="font-data text-foreground">{mean_pm25.toFixed(1)}</span> µg/m³ · exposure{" "}
            <span className="font-data text-foreground">{Math.round(exposure)}</span> µg·min/m³
          </>
        )}
      </p>
      <p className="text-xs text-muted-foreground">
        {reliable_pct.toFixed(0)}% reliable coverage{hours.length > 1 ? ` · crosses ${hours.length} forecast hours` : ""}
      </p>
    </article>
  );
}

const fieldClass =
  "h-9 w-full rounded-md border border-input bg-background px-2 text-sm font-normal focus-visible:outline-2 focus-visible:outline-ring";

export default function RoutePanel({ health, points, picking, onPick, onReset, onRoutes, onHourChange, onReleaseChanged }) {
    // Часы выхода, которые ещё не закончились: страница могла быть открыта давно
  const openHours = health.departure_hours.filter((h) => Date.parse(h) + 3600000 > Date.now());
  const [profile, setProfile] = useState("walk");
  const [speed, setSpeed] = useState(PROFILES[0].speed);
  const [departureHour, setDepartureHour] = useState(openHours[0] ?? "");
  const [minute, setMinute] = useState(0);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null);
  const [message, setMessage] = useState(null);

  // Вышел новый выпуск прогноза — старый час выхода может в нём отсутствовать
  useEffect(() => {
    if (!openHours.includes(departureHour)) setDepartureHour(openHours[0] ?? "");
  }, [health.run_id]); // eslint-disable-line react-hooks/exhaustive-deps

  // Точки сменились — старый результат больше не относится к ним
  useEffect(() => {
    setResult(null);
    setMessage(null);
  }, [points.a, points.b]);

  // Выйти можно не раньше начала прогноза и не раньше, чем сейчас
  const earliest = Math.max(health.earliest_start ? Date.parse(health.earliest_start) : 0, Date.now());
  const minMinute = departureHour ? Math.max(0, Math.ceil((earliest - Date.parse(departureHour)) / 60000)) : 0;
  const safeMinute = Math.min(59, Math.max(minute, minMinute));
  const departure = departureHour ? new Date(Date.parse(departureHour) + safeMinute * 60000) : null;
  const canCompare = Boolean(points.a && points.b && departure && !loading);

  function clearResult() {
    setResult(null);
    setMessage(null);
    onRoutes([]);
  }

  async function compare() {
    setLoading(true);
    setResult(null);
    setMessage({ text: "Comparing routes…" });
    onRoutes([]);
    try {
      const data = await api.compare({
        start: points.a, end: points.b, profile, speed_kmh: speed,
        departure_utc: departure.toISOString(), run_id: health.run_id,
      });
      setResult(data);
      onRoutes(layersFor(data));
      setMessage({ text: summary(data) });
    } catch (e) {
      if (e.status === 409) {
        onReleaseChanged();
        setMessage({ text: "The forecast was updated. Choose the departure time again.", error: true });
      } else {
        setMessage({ text: e.message, error: true });
      }
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-lg font-semibold">Clean route</h2>
        <p className="text-sm text-muted-foreground">
          Compare the shortest route with one that has lower estimated PM<sub>2.5</sub> exposure.
        </p>
      </div>

      <section aria-label="Travel mode" className="space-y-2">
        <p className="text-sm font-medium">Travel mode</p>
        <div className="grid grid-cols-3 gap-2">
          {PROFILES.filter((p) => health.profiles.includes(p.id)).map((p) => (
            <Button key={p.id} variant={profile === p.id ? "default" : "outline"} aria-pressed={profile === p.id}
              className="cursor-pointer" onClick={() => { setProfile(p.id); setSpeed(p.speed); clearResult(); }}>
              {p.label}
            </Button>
          ))}
        </div>
      </section>

      <section aria-label="Route points" className="space-y-2">
        {["a", "b"].map((key) => (
          <Button key={key} variant={picking === key ? "secondary" : "outline"} aria-pressed={picking === key}
            className="h-auto w-full cursor-pointer justify-start gap-3 py-2" onClick={() => onPick(key)}>
            <span className={`route-pin route-pin-${key} size-6 shrink-0 text-xs`}>{key.toUpperCase()}</span>
            {points[key] ? (
              <span className="font-data truncate text-sm">
                {points[key].lat.toFixed(5)}, {points[key].lon.toFixed(5)}
              </span>
            ) : (
              <span className="text-sm">{picking === key ? "Click the map…" : key === "a" ? "Choose start" : "Choose destination"}</span>
            )}
          </Button>
        ))}
      </section>

      <section className="grid grid-cols-[1fr_5rem] gap-2">
        <label className="flex flex-col gap-1 text-sm font-medium">
          Departure, Almaty time
          <select className={fieldClass} value={departureHour} disabled={!openHours.length}
            onChange={(e) => { setDepartureHour(e.target.value); onHourChange(e.target.value); clearResult(); }}>
            {openHours.map((h) => (
              <option key={h} value={h}>{formatHour(h)}</option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm font-medium">
          Minute
          <input type="number" className={fieldClass} min={minMinute} max={59} value={safeMinute}
            onChange={(e) => { setMinute(Number(e.target.value)); clearResult(); }} />
        </label>
      </section>

      <label className="flex flex-col gap-1 text-sm font-medium">
        Speed, km/h
        <input type="number" className={fieldClass} min={1} max={50} step={0.5} value={speed}
          onChange={(e) => { setSpeed(Number(e.target.value)); clearResult(); }} />
      </label>

      <div className="flex gap-2">
        <Button className="flex-1 cursor-pointer" disabled={!canCompare} onClick={compare}>
          {loading && <LoaderCircle aria-hidden="true" className="motion-safe:animate-spin" />}
          {loading ? "Comparing…" : "Compare routes"}
        </Button>
        <Button variant="outline" className="cursor-pointer" aria-label="Reset route" onClick={() => { clearResult(); onReset(); }}>
          <RotateCcw aria-hidden="true" />
        </Button>
      </div>

      {message && (
        <p role={message.error ? "alert" : "status"} className={`text-sm ${message.error ? "text-destructive" : "text-muted-foreground"}`}>
          {message.text}
        </p>
      )}

      {result && (
        <div className="space-y-2">
          {result.cleaner && <RouteCard title="Lower-exposure route" tone="recommended" properties={result.cleaner.properties} />}
          <RouteCard title="Shortest route" tone={result.cleaner ? "shortest" : "recommended"} properties={result.shortest.properties} />
        </div>
      )}
    </div>
  );
}