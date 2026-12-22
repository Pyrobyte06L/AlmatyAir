import { useEffect, useState } from "react";
import { LoaderCircle, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { formatHour, formatTime } from "@/lib/time";
import { PROFILES, ROUTE_STYLES, formatDuration, formatKm } from "@/lib/routing";

const MODES = [
  { id: "ab", label: "A to B" },
  { id: "loop", label: "Loop" },
];

// Правило длины для A → B: без ограничения, «не больше» или «около» (±10%, как на бэкенде)
const DISTANCE_RULES = [
  { id: "auto", label: "Any length" },
  { id: "max", label: "At most" },
  { id: "around", label: "About" },
];

// Когда выходить: в выбранное время или найти лучшее время по прогнозу
const SCHEDULES = [
  { id: "time", label: "Choose a time" },
  { id: "best", label: "Find the best time" },
];

const km = (metres) => (metres / 1000).toFixed(2);

// Линия для карты; новый version — react-leaflet перерисует её
const line = (id, feature, style) => ({ id, feature, style, version: Date.now() });

function compareLayers(data) {
  if (!data.cleaner) return [line("shortest", data.shortest, ROUTE_STYLES.recommended)];
  return [line("shortest", data.shortest, ROUTE_STYLES.shortest), line("cleaner", data.cleaner, ROUTE_STYLES.recommended)];
}

function limitedLayers(data) {
  const layers = [];
  if (!data.selected_is_shortest) {
    layers.push(line("shortest", data.shortest, data.shortest_in_range ? ROUTE_STYLES.shortest : ROUTE_STYLES.outside));
  }
  if (data.selected) layers.push(line("selected", data.selected, ROUTE_STYLES.recommended));
  return layers;
}

function compareSummary(data) {
  if (data.cleaner) return { text: `${data.reduction_pct.toFixed(1)}% lower estimated exposure than the shortest route.` };
  if (data.status === "insufficient_coverage") return { text: "Reliable PM2.5 coverage is incomplete along the shortest route." };
  return { text: `No clear exposure reduction found within a ${data.max_detour_pct}% detour.` };
}

function limitedSummary(data) {
  const { distance } = data;
  const range = distance.mode === "around" ? `${km(distance.lower_m)}–${km(distance.upper_m)} km` : `up to ${km(distance.upper_m)} km`;
  const shortest = km(Math.ceil(data.minimum_distance_m - 1e-6));
  if (data.status === "distance_unreachable") {
    return { text: `The shortest route is ${shortest} km, above the ${km(distance.upper_m)} km limit.`, error: true };
  }
  if (data.status === "distance_not_found") {
    return { text: `No route found within ${range}. The shortest route is ${shortest} km.`, error: true };
  }
  if (data.status === "insufficient_coverage") return { text: `Route found within ${range}. Reliable PM2.5 coverage is incomplete.` };
  if (data.reduction_pct !== null) return { text: `${data.reduction_pct.toFixed(1)}% lower estimated exposure than the shortest route.` };
  return { text: `Lowest estimated exposure among the routes found within ${range}.` };
}

function loopSummary(data) {
  return {
    text: data.status === "optimized"
      ? "Fewer turns among loops with similar estimated exposure."
      : "Loop found with incomplete reliable PM2.5 coverage.",
  };
}

// Карточки результата по типу запроса
function cardsFor(kind, data) {
  if (kind === "loop") return [{ title: "Loop", tone: "recommended", properties: data.route.properties }];
  const cards = [];
  if (kind === "limited") {
    if (data.selected) {
      const title = data.status === "optimized"
        ? (data.selected_is_shortest ? "Shortest route · lowest exposure" : "Lowest estimated exposure")
        : "Route within distance";
      cards.push({ title, tone: "recommended", properties: data.selected.properties });
    }
    if (!data.selected_is_shortest) {
      cards.push({
        title: data.shortest_in_range ? "Shortest route" : "Shortest route · outside the range",
        tone: data.shortest_in_range ? "shortest" : "outside",
        properties: data.shortest.properties,
      });
    }
    return cards;
  }
  if (data.cleaner) cards.push({ title: "Lower-exposure route", tone: "recommended", properties: data.cleaner.properties });
  cards.push({ title: "Shortest route", tone: data.cleaner ? "shortest" : "recommended", properties: data.shortest.properties });
  return cards;
}

// Значок линии в карточке такой же, как на карте: сплошная, пунктир или точки
const LINE_MARK = {
  recommended: "border-solid border-primary",
  shortest: "border-dashed border-slate-600",
  outside: "border-dotted border-slate-400",
};

function RouteCard({ title, tone, properties }) {
  const { distance_m, duration_s, mean_pm25, exposure, reliable_pct, hours } = properties;
  return (
    <article className="space-y-1 rounded-lg border bg-card p-3">
      <h3 className="flex items-center gap-2 text-sm font-semibold">
        <span aria-hidden="true" className={`inline-block w-6 border-t-4 ${LINE_MARK[tone]}`} />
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
      {properties.laps && (
        <p className="text-xs text-muted-foreground">
          {properties.laps} × {formatKm(properties.lap_distance_m)} · {properties.deviation_pct > 0 ? "+" : ""}
          {properties.deviation_pct.toFixed(1)}% vs target
          {Number.isInteger(properties.turns) ? ` · ${properties.turns} turns` : ""}
        </p>
      )}
      <p className="text-xs text-muted-foreground">
        {reliable_pct.toFixed(0)}% reliable coverage{hours.length > 1 ? ` · crosses ${hours.length} forecast hours` : ""}
      </p>
    </article>
  );
}

const fieldClass =
  "h-9 w-full rounded-md border border-input bg-background px-2 text-sm font-normal focus-visible:outline-2 focus-visible:outline-ring";

export default function RoutePanel({ health, mode, onModeChange, points, picking, onPick, onReset, onRoutes, onHourChange, onReleaseChanged }) {
  // Часы выхода, которые ещё не закончились: страница могла быть открыта давно
  const openHours = health.departure_hours.filter((h) => Date.parse(h) + 3600000 > Date.now());

  const [profile, setProfile] = useState("walk");
  const [speed, setSpeed] = useState(PROFILES[0].speed);
  const [schedule, setSchedule] = useState("time");
  const [departureHour, setDepartureHour] = useState(openHours[0] ?? "");
  const [minute, setMinute] = useState(0);
  const [day, setDay] = useState("today");
  const [overnight, setOvernight] = useState(false);
  const [rule, setRule] = useState("auto");
  const [limitKm, setLimitKm] = useState(5);
  const [loopKm, setLoopKm] = useState(5);
  const [maxLaps, setMaxLaps] = useState(3);
  const [loading, setLoading] = useState(false);
  const [cards, setCards] = useState([]);
  const [options, setOptions] = useState([]); // варианты лучшего времени
  const [selected, setSelected] = useState(0);
  const [message, setMessage] = useState(null);

  // Вышел новый выпуск прогноза — старый час выхода может в нём отсутствовать
  useEffect(() => {
    if (!openHours.includes(departureHour)) setDepartureHour(openHours[0] ?? "");
  }, [health.run_id]); // eslint-disable-line react-hooks/exhaustive-deps

  // Точки или режим сменились — старый результат к ним больше не относится
  useEffect(() => {
    setCards([]);
    setOptions([]);
    setMessage(null);
  }, [points.a, points.b, mode]);

  // Выйти можно не раньше начала прогноза и не раньше, чем сейчас
  const earliest = Math.max(health.earliest_start ? Date.parse(health.earliest_start) : 0, Date.now());
  const minMinute = departureHour ? Math.max(0, Math.ceil((earliest - Date.parse(departureHour)) / 60000)) : 0;
  const safeMinute = Math.min(59, Math.max(minute, minMinute));
  const departure = departureHour ? new Date(Date.parse(departureHour) + safeMinute * 60000) : null;

  const loop = mode === "loop";
  const best = schedule === "best";
  const lengthValid = loop ? loopKm >= 0.3 && loopKm <= 50 : rule === "auto" || (limitKm > 0 && limitKm <= 50);
  const canBuild = Boolean(points.a && (loop || points.b) && (best || departure) && lengthValid && !loading);

  function clearResult() {
    setCards([]);
    setOptions([]);
    setMessage(null);
    onRoutes([]);
  }

  function finish(kind, data, layers, summary) {
    setCards(cardsFor(kind, data));
    onRoutes(layers);
    setMessage(summary);
  }

  // Показать вариант лучшего времени: маршрут на карте и карта на час выхода
  function showOption(list, index) {
    const option = list[index];
    setSelected(index);
    setCards([{ title: loop ? "Loop" : "Route", tone: "recommended", properties: option.route.properties }]);
    onRoutes([line("best", option.route, ROUTE_STYLES.recommended)]);
    const hourStart = Math.floor(Date.parse(option.departure_utc) / 3600000) * 3600000;
    const mapHour = health.hours.find((h) => Date.parse(h) === hourStart);
    if (mapHour) onHourChange(mapHour);
  }

  function handleBest(data) {
    if (data.status === "too_late") {
      setMessage({
        text: data.day === "today"
          ? "There is not enough time left today to finish this route."
          : "There is not enough forecast left to finish this route tomorrow.",
        error: true,
        suggest: data.suggested_day,
      });
      return;
    }
    if (!data.options.length) {
      setMessage({
        text: data.status === "insufficient_forecast"
          ? "The current forecast ends too early for this trip."
          : "No route with reliable PM2.5 coverage throughout the trip was found.",
        error: true,
      });
      return;
    }
    setOptions(data.options);
    showOption(data.options, 0);
    const notes = ["Ranked by estimated exposure"];
    if (data.methods.includes("E3")) notes.push("E3 fallback");
    if (data.partial_forecast) notes.push(`forecast through ${formatHour(data.forecast_end_utc)}`);
    setMessage({ text: notes.join(" · ") });
  }

  async function build() {
    setLoading(true);
    setCards([]);
    setOptions([]);
    setMessage({ text: best ? "Comparing routes and departure times…" : loop ? "Finding a loop…" : "Comparing routes…" });
    onRoutes([]);
    const route = { start: points.a, profile, speed_kmh: speed };
    const distance = rule !== "auto" ? { distance: { mode: rule, km: limitKm } } : {};
    try {
      if (best) {
        const scheduled = loop
          ? { type: "loop", ...route, distance_km: loopKm, max_laps: maxLaps }
          : { type: "point-to-point", ...route, end: points.b, ...distance };
        handleBest(await api.bestTime({ day, include_overnight: overnight, run_id: health.run_id, route: scheduled }));
        return;
      }
      const timed = { ...route, departure_utc: departure.toISOString(), run_id: health.run_id };
      if (loop) {
        const data = await api.loop({ ...timed, distance_km: loopKm, max_laps: maxLaps });
        finish("loop", data, [line("loop", data.route, ROUTE_STYLES.recommended)], loopSummary(data));
      } else if (rule === "auto") {
        const data = await api.compare({ ...timed, end: points.b });
        finish("compare", data, compareLayers(data), compareSummary(data));
      } else {
        const data = await api.compare({ ...timed, end: points.b, ...distance });
        finish("limited", data, limitedLayers(data), limitedSummary(data));
      }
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

  const buttonLabel = loading
    ? (best ? "Searching…" : loop ? "Finding…" : "Comparing…")
    : best ? "Find best times" : loop ? "Find loop" : "Compare routes";

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-lg font-semibold">Clean route</h2>
        <p className="text-sm text-muted-foreground">
          {loop
            ? "A loop of the chosen length with low estimated PM2.5 exposure."
            : "Compare the shortest route with one that has lower estimated PM2.5 exposure."}
        </p>
      </div>

      <div className="grid grid-cols-2 gap-2" role="group" aria-label="Route type">
        {MODES.map((m) => (
          <Button key={m.id} variant={mode === m.id ? "default" : "outline"} aria-pressed={mode === m.id}
            className="cursor-pointer" onClick={() => onModeChange(m.id)}>
            {m.label}
          </Button>
        ))}
      </div>

      <section aria-label="Travel mode" className="space-y-2">
        <p className="text-sm font-medium">Travel mode</p>
        <div className="grid grid-cols-3 gap-2">
          {PROFILES.filter((p) => health.profiles.includes(p.id)).map((p) => (
            <Button key={p.id} variant={profile === p.id ? "secondary" : "outline"} aria-pressed={profile === p.id}
              className="cursor-pointer" onClick={() => { setProfile(p.id); setSpeed(p.speed); clearResult(); }}>
              {p.label}
            </Button>
          ))}
        </div>
      </section>

      <section aria-label="Route points" className="space-y-2">
        {(loop ? ["a"] : ["a", "b"]).map((key) => (
          <Button key={key} variant={picking === key ? "secondary" : "outline"} aria-pressed={picking === key}
            className="h-auto w-full cursor-pointer justify-start gap-3 py-2" onClick={() => onPick(key)}>
            <span className={`route-pin route-pin-${key} size-6 shrink-0 text-xs`}>{key.toUpperCase()}</span>
            {points[key] ? (
              <span className="font-data truncate text-sm">
                {points[key].lat.toFixed(5)}, {points[key].lon.toFixed(5)}
              </span>
            ) : (
              <span className="text-sm">
                {picking === key ? "Click the map…" : key === "a" ? (loop ? "Choose the start of the loop" : "Choose start") : "Choose destination"}
              </span>
            )}
          </Button>
        ))}
      </section>

      {loop ? (
        <section className="grid grid-cols-2 gap-2">
          <label className="flex flex-col gap-1 text-sm font-medium">
            Total distance, km
            <input type="number" className={fieldClass} min={0.3} max={50} step={0.5} value={loopKm}
              onChange={(e) => { setLoopKm(Number(e.target.value)); clearResult(); }} />
          </label>
          <label className="flex flex-col gap-1 text-sm font-medium">
            Laps
            <select className={fieldClass} value={maxLaps} onChange={(e) => { setMaxLaps(Number(e.target.value)); clearResult(); }}>
              <option value={1}>1 lap only</option>
              <option value={2}>Up to 2 laps</option>
              <option value={3}>Up to 3 laps</option>
            </select>
          </label>
        </section>
      ) : (
        <section className="space-y-1">
          <div className="grid grid-cols-[1fr_6rem] gap-2">
            <label className="flex flex-col gap-1 text-sm font-medium">
              Route length
              <select className={fieldClass} value={rule} onChange={(e) => { setRule(e.target.value); clearResult(); }}>
                {DISTANCE_RULES.map((r) => (
                  <option key={r.id} value={r.id}>{r.label}</option>
                ))}
              </select>
            </label>
            {rule !== "auto" && (
              <label className="flex flex-col gap-1 text-sm font-medium">
                km
                <input type="number" className={fieldClass} min={0.5} max={50} step={0.5} value={limitKm}
                  onChange={(e) => { setLimitKm(Number(e.target.value)); clearResult(); }} />
              </label>
            )}
          </div>
          {rule !== "auto" && (
            <p className="text-xs text-muted-foreground">
              {rule === "around" ? `Allowed: ${km(limitKm * 900)}–${km(limitKm * 1100)} km` : `Maximum: ${km(limitKm * 1000)} km`}
            </p>
          )}
        </section>
      )}

      <section aria-label="Departure" className="space-y-2">
        <p className="text-sm font-medium">Departure</p>
        <div className="grid grid-cols-2 gap-2" role="group" aria-label="Departure mode">
          {SCHEDULES.map((s) => (
            <Button key={s.id} variant={schedule === s.id ? "secondary" : "outline"} aria-pressed={schedule === s.id}
              className="cursor-pointer" onClick={() => { setSchedule(s.id); clearResult(); }}>
              {s.label}
            </Button>
          ))}
        </div>
        {best ? (
          <div className="grid grid-cols-2 items-end gap-2">
            <label className="flex flex-col gap-1 text-sm font-medium">
              Day
              <select className={fieldClass} value={day} onChange={(e) => { setDay(e.target.value); clearResult(); }}>
                <option value="today">Today</option>
                <option value="tomorrow">Tomorrow</option>
              </select>
            </label>
            <label className="flex h-9 cursor-pointer items-center gap-2 text-sm">
              <input type="checkbox" className="size-4 cursor-pointer accent-primary" checked={overnight}
                onChange={(e) => { setOvernight(e.target.checked); clearResult(); }} />
              Include overnight
            </label>
          </div>
        ) : (
          <div className="grid grid-cols-[1fr_5rem] gap-2">
            <label className="flex flex-col gap-1 text-sm font-medium">
              Hour, Almaty time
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
          </div>
        )}
      </section>

      <label className="flex flex-col gap-1 text-sm font-medium">
        Speed, km/h
        <input type="number" className={fieldClass} min={1} max={50} step={0.5} value={speed}
          onChange={(e) => { setSpeed(Number(e.target.value)); clearResult(); }} />
      </label>

      <div className="flex gap-2">
        <Button className="flex-1 cursor-pointer" disabled={!canBuild} onClick={build}>
          {loading && <LoaderCircle aria-hidden="true" className="motion-safe:animate-spin" />}
          {buttonLabel}
        </Button>
        <Button variant="outline" className="cursor-pointer" aria-label="Reset route" onClick={() => { clearResult(); onReset(); }}>
          <RotateCcw aria-hidden="true" />
        </Button>
      </div>

      {message && (
        <div className="space-y-1">
          <p role={message.error ? "alert" : "status"} className={`text-sm ${message.error ? "text-destructive" : "text-muted-foreground"}`}>
            {message.text}
          </p>
          {message.suggest && (
            <Button variant="link" className="h-auto cursor-pointer p-0"
              onClick={() => { setDay(message.suggest); setMessage(null); }}>
              Search {message.suggest} instead
            </Button>
          )}
        </div>
      )}

      {options.length > 0 && (
        <section aria-label="Best departure times" className="space-y-2">
          {options.map((o, i) => (
            <button key={o.departure_utc} type="button" aria-pressed={selected === i} onClick={() => showOption(options, i)}
              className={`w-full cursor-pointer rounded-lg border p-3 text-left transition-colors duration-200 hover:bg-accent ${selected === i ? "border-primary bg-accent" : "bg-card"}`}>
              <span className="font-data block text-sm font-medium">
                {formatHour(o.departure_utc)} → {formatTime(o.arrival_utc)}
              </span>
              <span className="block text-xs text-muted-foreground">
                {formatKm(o.route.properties.distance_m)}
                {o.route.properties.exposure !== null && ` · exposure ${Math.round(o.route.properties.exposure)} µg·min/m³`}
              </span>
            </button>
          ))}
        </section>
      )}

      {cards.length > 0 && (
        <div className="space-y-2">
          {cards.map((c) => (
            <RouteCard key={c.title} {...c} />
          ))}
        </div>
      )}
    </div>
  );
}