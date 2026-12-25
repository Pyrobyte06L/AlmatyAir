import { useEffect, useRef, useState } from "react";
import { LoaderCircle, RotateCcw, Bike, Footprints, PersonStanding, ArrowUpDown, ArrowLeft, ArrowRight, SlidersHorizontal, ChevronRight, Check } from "lucide-react";
import { Button } from "@/components/ui/button";
import Departure from "@/components/Departure";
import { Segmented } from "@/components/Pickers";
import { api } from "@/lib/api";
import { availableTimes, formatHour, formatTime } from "@/lib/time";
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

const icons = { walk: Footprints, run: PersonStanding, bike: Bike };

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
  if (data.cleaner) {
    const extra = Math.round(data.cleaner.properties.duration_s / 60) - Math.round(data.shortest.properties.duration_s / 60);
    return {
      title: `${data.reduction_pct.toFixed(1)}% less exposure`,
      text: extra ? `${extra} min longer than the shortest route` : "Same travel time as the shortest route",
    };
  }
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
  if (data.cleaner) cards.push({ title: "Lower exposure", tone: "recommended", properties: data.cleaner.properties });
  cards.push({ title: "Shortest route", tone: data.cleaner ? "shortest" : "recommended", properties: data.shortest.properties });
  return cards;
}

// Значок линии в карточке такой же, как на карте: сплошная, пунктир или точки
const LINE_MARK = {
  recommended: "border-solid border-primary",
  shortest: "border-dashed border-foreground/70",
  outside: "border-dotted border-muted-foreground",
};

function RouteCard({ title, tone, properties, active, onSelect }) {
  return (
    <button className="route-result" aria-pressed={active} onClick={onSelect}>
      <span className="flex items-center gap-2 font-semibold">
        <span aria-hidden="true" className={`w-7 shrink-0 border-t-4 ${LINE_MARK[tone]}`} />
        {title}
        {active && <Check size={18} className="ml-auto shrink-0 text-primary" />}
      </span>
      <span className="flex items-center justify-between">
        <strong className="text-2xl">{formatDuration(properties.duration_s)}</strong>
        {formatKm(properties.distance_m)}
      </span>
      <span className="flex justify-start gap-3 text-muted-foreground text-sm">
        {properties.mean_pm25 == null ? "PM2.5 estimate incomplete" :
          <>Avg. PM2.5 <span>{properties.mean_pm25.toFixed(1)} µg/m³</span></>}
      </span>
    </button>
  );
}

function RouteDetails({ title, properties }) {
  const { exposure, reliable_pct, hours } = properties;
  return (
    <article className="space-y-1 text-sm">
      <strong>{title}</strong>
      <p>{exposure == null ? "PM2.5 estimate incomplete" : `Exposure: ${Math.round(exposure)} µg·min/m³`}</p>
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

export default function RoutePanel({ health, mode, onModeChange, points, picking, onPick, onPoints, activeRoute, onSelect, onReset, onRoutes, onHourChange, onReleaseChanged }) {
  const [profile, setProfile] = useState("walk");
  const [speed, setSpeed] = useState(PROFILES[0].speed);
  const [schedule, setSchedule] = useState({ mode: "now", day: "today", overnight: false });
  const [builtAt, setBuiltAt] = useState(null);
  const [, setNow] = useState(Date.now);
  const panel = useRef(null);
  const request = useRef(null);
  const ProfileIcon = icons[profile];
  const [rule, setRule] = useState("auto");
  const [limitKm, setLimitKm] = useState(5);
  const [loopKm, setLoopKm] = useState(5);
  const [maxLaps, setMaxLaps] = useState(3);
  const [loading, setLoading] = useState(false);
  const [cards, setCards] = useState([]);
  const [options, setOptions] = useState([]); // варианты лучшего времени
  const [selected, setSelected] = useState(0);
  const [message, setMessage] = useState(null);

  const loop = mode === "loop";
  const best = schedule.mode === "best";
  const { first, valid } = availableTimes(health);
  const departure = schedule.mode === "time" ? schedule.at : first;
  const mapTime = options[selected]?.departure_utc ?? (cards.length ? builtAt : departure);
  const mapHour = health.hours.find(h => Date.parse(h) === Math.floor(new Date(mapTime).getTime() / 3600000) * 3600000);

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 15000);
    return () => clearInterval(timer);
  }, []);
  useEffect(() => {
    if (mapHour) onHourChange(mapHour);
  }, [mapHour, onHourChange]);

  useEffect(() => {
    setCards([]);
    setOptions([]);
    setMessage(null);
    setLoading(false);
    // Ответ предыдущего запроса не должен заменять маршрут после смены точек.
    const context = { active: true };
    request.current = context;
    return () => { context.active = false; };
  }, [points.a, points.b, mode]);

  const results = cards.length > 0;
  useEffect(() => {
    const scroll = panel.current?.closest(".app-scroll");
    if (scroll) {
      scroll.scrollTop = 0;
      scroll.closest(".map-card")?.scrollTo(0, 0);
    }
    if (results) panel.current.focus({ preventScroll: true });
  }, [results]);

  useEffect(() => {
    if (message?.error && !results) panel.current.querySelector('[role="alert"]')?.scrollIntoView({ block: "nearest" });
  }, [message, results]);

  const lengthValid = loop ? loopKm >= 0.3 && loopKm <= 50 : rule === "auto" || (limitKm > 0 && limitKm <= 50);
  const canBuild = Boolean(points.a && (loop || points.b) && (best || valid(departure)) && speed >= 1 && speed <= 50 && lengthValid && !loading);

  function clearResult() {
    setCards([]);
    setOptions([]);
    setMessage(null);
    onRoutes([]);
  }

  function finish(kind, data, layers, summary) {
    setCards(cardsFor(kind, data).map(card => ({
      ...card, id: layers.find(r => r.feature.properties === card.properties).id,
    })));
    onRoutes(layers);
    setMessage(summary);
  }

  // Показать вариант лучшего времени: маршрут на карте и карта на час выхода
  function showOption(list, index) {
    const option = list[index];
    setSelected(index);
    setCards([{ id: "best", title: loop ? "Loop" : "Route", tone: "recommended", properties: option.route.properties }]);
    onRoutes([line("best", option.route, ROUTE_STYLES.recommended)]);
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
    const context = request.current;
    const times = availableTimes(health);
    const at = schedule.mode === "now" ? times.first : departure;
    if (!best && !times.valid(at)) {
      setNow(Date.now());
      return;
    }
    setBuiltAt(at);
    onPick(null);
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
        const data = await api.bestTime({ day: schedule.day, include_overnight: schedule.overnight, run_id: health.run_id, route: scheduled });
        if (context.active) handleBest(data);
        return;
      }
      const timed = { ...route, departure_utc: new Date(at).toISOString(), run_id: health.run_id };
      if (loop) {
        const data = await api.loop({ ...timed, distance_km: loopKm, max_laps: maxLaps });
        if (context.active) finish("loop", data, [line("loop", data.route, ROUTE_STYLES.recommended)], loopSummary(data));
      } else if (rule === "auto") {
        const data = await api.compare({ ...timed, end: points.b });
        if (context.active) finish("compare", data, compareLayers(data), compareSummary(data));
      } else {
        const data = await api.compare({ ...timed, end: points.b, ...distance });
        if (context.active) finish("limited", data, limitedLayers(data), limitedSummary(data));
      }
    } catch (e) {
      if (!context.active) return;
      if (e.status === 409) {
        onReleaseChanged();
        setMessage({ text: "The forecast was updated. Choose the departure time again.", error: true });
      } else {
        setMessage({ text: e.message, error: true });
      }
    } finally {
      if (context.active) setLoading(false);
    }
  }

  const buttonLabel = loading
    ? (best ? "Searching…" : loop ? "Finding…" : "Comparing…")
    : best ? "Find best times" : loop ? "Find loop" : "Compare routes";

  return (
    <div key={results ? "results" : "form"} ref={panel} tabIndex={-1} className="planner outline-none">
      {!results && <fieldset disabled={loading} className="min-w-0 space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-xl font-semibold">Route planner</h2>
          <Button size="icon" variant="ghost" aria-label="Reset route" onClick={() => { clearResult(); onReset(); }}><RotateCcw /></Button>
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
          <div className="grid grid-cols-3 gap-2">
            {PROFILES.filter(p => health.profiles.includes(p.id)).map(p => {
              const Icon = icons[p.id];
              return <button key={p.id} aria-pressed={profile === p.id} className="travel-mode"
                onClick={() => { setProfile(p.id); setSpeed(p.speed); clearResult(); }}>
                <Icon size={23} />{p.label}
              </button>;
            })}
          </div>
        </section>
        <section aria-label="Route points" className="flex items-center gap-2">
          <div className="min-w-0 flex-1 space-y-2">
            {(loop ? ["a"] : ["a", "b"]).map(key => (
              <button key={key} className="planner-row" aria-pressed={picking === key} onClick={() => onPick(key)}>
                <span className={`route-pin route-pin-${key} size-6 shrink-0 text-xs`}>{key.toUpperCase()}</span>
                <span>{key === "a" ? "Starting point" : "Destination"}
                  <span className="block text-xs font-normal text-muted-foreground">
                    {picking === key ? "Select on map" : points[key] ? `${points[key].lat.toFixed(5)}, ${points[key].lon.toFixed(5)}` : "Choose a point"}
                  </span>
                </span>
              </button>
            ))}
          </div>
          {!loop && <Button variant="outline" size="icon" aria-label="Swap points" disabled={!points.a && !points.b}
            onClick={() => onPoints({ a: points.b, b: points.a })}><ArrowUpDown /></Button>}
        </section>
        {loop && (
          <section className="grid grid-cols-2 items-end gap-2">
            <label className="flex flex-col gap-1.5 text-sm font-medium">
              Total distance, km
              <input type="number" className={fieldClass} min={0.3} max={50} step={0.5} value={loopKm}
                onChange={(e) => { setLoopKm(Number(e.target.value)); clearResult(); }} />
            </label>
            <Segmented label="Laps, at most" value={maxLaps} onChange={(v) => { setMaxLaps(v); clearResult(); }}
              options={[{ id: 1, label: "1" }, { id: 2, label: "2" }, { id: 3, label: "3" }]} />
          </section>
        )}
        <Departure health={health} value={schedule} onChange={v => { setSchedule(v); clearResult(); }} />
        {!best && !valid(departure) && <p role="alert" className="text-sm">Choose a new departure time within the forecast.</p>}
        <details>
          <summary className="planner-row"><SlidersHorizontal size={18} />Route options<ChevronRight size={16} className="ml-auto" /></summary>
          {!loop && <section className="mt-3 space-y-2">
            <Segmented label="Route length" options={DISTANCE_RULES} value={rule} onChange={(v) => { setRule(v); clearResult(); }} />
            {rule !== "auto" && (
              <label className="flex items-center gap-2 text-sm font-medium">
                <input type="number" className={`${fieldClass} w-24`} min={0.5} max={50} step={0.5} value={limitKm}
                  onChange={(e) => { setLimitKm(Number(e.target.value)); clearResult(); }} />
                km
              </label>
            )}
            {rule !== "auto" && (
              <p className="text-xs text-muted-foreground">
                {rule === "around" ? `Allowed: ${km(limitKm * 900)}–${km(limitKm * 1100)} km` : `Maximum: ${km(limitKm * 1000)} km`}
              </p>
            )}
          </section>}
          <label className="flex flex-col gap-1 text-sm font-medium">
            Speed, km/h
            <input type="number" className={fieldClass} min={1} max={50} step={0.5} value={speed}
              onChange={(e) => { setSpeed(Number(e.target.value)); clearResult(); }} />
          </label>
        </details>
        {(!lengthValid || speed < 1 || speed > 50) && <p className="text-sm text-destructive">
          {!lengthValid ? "Check the distance in route settings." : "Choose a speed between 1 and 50 km/h."}
        </p>}
        <Button className="h-11 w-full text-base font-semibold" disabled={!canBuild} onClick={build}>
          {loading && <LoaderCircle aria-hidden="true" className="motion-safe:animate-spin" />}
          {buttonLabel}
        </Button>
      </fieldset>}
      {results && <>
        <button className="flex items-center gap-2 font-medium" onClick={clearResult}><ArrowLeft size={18} />Edit route</button>
        <p className="flex items-center gap-2 text-sm">
          <ProfileIcon size={20} className="text-primary" />{PROFILES.find(p => p.id === profile).label} · {formatHour(mapTime)}
        </p>
        <h2 className="text-2xl font-semibold text-primary">{best ? "Best departure times" : message.title ?? (loop ? "Loop" : "Route summary")}</h2>
      </>}
      {message && (
        <div className="space-y-1">
          <p role={message.error ? "alert" : "status"} className={`text-sm ${message.error ? "text-destructive" : "text-muted-foreground"}`}>
            {message.text}
          </p>
          {message.suggest && (
            <Button variant="link" className="h-auto cursor-pointer p-0"
              onClick={() => { setSchedule({ ...schedule, day: message.suggest }); setMessage(null); }}>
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

      {results && <>
        {cards.map(c => <RouteCard key={c.id} {...c} active={activeRoute === c.id} onSelect={() => onSelect(c.id)} />)}
        {cards.some(c => c.properties.reliable_pct < 99.999) &&
          <p className="text-sm">Some segments lack reliable PM2.5 coverage.</p>}
        <details className="space-y-2">
          <summary className="planner-row">Detailed comparison<ChevronRight size={16} className="ml-auto" /></summary>
          {cards.map(c => <RouteDetails key={c.id} {...c} />)}
        </details>
        {!best && <Button className="h-11 w-full text-base font-semibold" onClick={() => {
          setSchedule({ ...schedule, mode: "best" });
          clearResult();
        }}>Find a better time <ArrowRight /></Button>}
      </>}
    </div>
  );
}
