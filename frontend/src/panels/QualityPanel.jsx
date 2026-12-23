import { useEffect, useState } from "react";
import { LoaderCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import Legend from "@/components/Legend";
import CamsComparison from "@/components/CamsComparison";
import { api } from "@/lib/api";
import { errorStops } from "@/lib/colors";
import { formatHour } from "@/lib/time";

const HOUR_MS = 3600000;
const HORIZONS = [1, 3, 6, 12, 24, 48];
const VIEWS = [
  { id: "observed", label: "Observed" },
  { id: "forecast", label: "Forecast" },
  { id: "error", label: "Error" },
];

const fieldClass =
  "h-9 w-full rounded-md border border-input bg-background px-2 text-sm font-normal focus-visible:outline-2 focus-visible:outline-ring";

// Отрезки часов с бэкенда → пары миллисекунд
const toSpans = (spans) => spans.map((s) => [Date.parse(s.start), Date.parse(s.end)]);
const inSpans = (spans, ms) => spans.some(([a, b]) => ms >= a && ms <= b);

// В Алматы круглый год UTC+5, поэтому смещение можно писать прямо
const targetMs = (date, hour) => Date.parse(`${date}T${String(hour).padStart(2, "0")}:00:00+05:00`);
function almaty(ms) {
  const shifted = new Date(ms + 5 * HOUR_MS);
  return { date: shifted.toISOString().slice(0, 10), hour: shifted.getUTCHours() };
}

// Почему этот час с этим горизонтом проверить нельзя; null — можно
function blocker(windows, target, horizon) {
  if (Number.isNaN(target)) return "Choose a date.";
  if (target + HOUR_MS > Date.now()) return "Choose a completed hour.";
  if (!inSpans(windows.targets, target)) return "No sensor measurements for this hour.";
  if (!inSpans(windows.issues, target - horizon * HOUR_MS)) {
    return `The data for a forecast issued ${horizon} h earlier was not collected in time.`;
  }
  return null;
}

// Метка прогона погоды "2026122012" → "20 Dec, 12:00 UTC"
function weatherRuns(labels) {
  return labels.split(", ").map((label) => {
    const time = Date.UTC(+label.slice(0, 4), +label.slice(4, 6) - 1, +label.slice(6, 8), +label.slice(8, 10));
    return new Date(time).toLocaleString("en-GB", { timeZone: "UTC", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) + " UTC";
  }).join(", ");
}

const signed = (value) => (value > 0 ? `+${value}` : value < 0 ? `−${-value}` : "0");

function Metric({ label, value, unit }) {
  return (
    <div className="rounded-lg border bg-card p-2.5">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="font-data text-lg font-medium">
        {value ?? "—"}
        {value !== null && <span className="text-xs font-normal text-muted-foreground"> {unit}</span>}
      </p>
    </div>
  );
}

export default function QualityPanel({ result, view, onViewChange, onResult }) {
  const [windows, setWindows] = useState(null);
  const [date, setDate] = useState("");
  const [hour, setHour] = useState(10);
  const [horizon, setHorizon] = useState(6);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState(null);

  // Какие часы можно проверить. Если проверка уже была, форма показывает её параметры
  useEffect(() => {
    api.evaluationRange()
      .then((range) => {
        if (!range) return setMessage({ text: "Forecast checks are not available on this server.", error: true });
        setWindows({ first: range.first, last: range.last, targets: toSpans(range.targets), issues: toSpans(range.issues) });
        if (result) {
          const target = Date.parse(result.target);
          const local = almaty(target);
          setDate(local.date);
          setHour(local.hour);
          setHorizon(Math.round((target - Date.parse(result.issue)) / HOUR_MS));
        } else {
          setDate(range.date);
          setHour(range.hour);
        }
      })
      .catch((e) => setMessage({ text: e.message, error: true }));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const target = targetMs(date, hour);
  const problem = windows ? blocker(windows, target, horizon) : null;

  async function compare() {
    setLoading(true);
    setMessage({ text: "Recreating the forecast from the data available at that time…" });
    try {
      const data = await api.evaluationCells(new Date(target).toISOString(), horizon);
      onResult(data);
      setMessage(null);
    } catch (e) {
      setMessage({ text: e.message, error: true });
    } finally {
      setLoading(false);
    }
  }

  const m = result?.metrics;

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-lg font-semibold">Forecast check</h2>
        <p className="text-sm text-muted-foreground">
          Replay a past forecast with only the data available at that time and compare it with what sensors measured.
        </p>
      </div>

      {!windows && !message && (
        <div className="space-y-2">
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
        </div>
      )}

      {windows && (
        <section aria-label="Hour to check" className="space-y-2">
          <div className="grid grid-cols-[1fr_6rem] gap-2">
            <label className="flex flex-col gap-1 text-sm font-medium">
              Date
              <input type="date" className={fieldClass} min={windows.first} max={windows.last} value={date}
                onChange={(e) => setDate(e.target.value)} />
            </label>
            <label className="flex flex-col gap-1 text-sm font-medium">
              Hour
              <select className={fieldClass} value={hour} onChange={(e) => setHour(Number(e.target.value))}>
                {Array.from({ length: 24 }, (_, h) => {
                  const ok = !blocker(windows, targetMs(date, h), horizon);
                  return (
                    <option key={h} value={h} disabled={!ok}>
                      {String(h).padStart(2, "0")}:00{ok ? "" : " · no data"}
                    </option>
                  );
                })}
              </select>
            </label>
          </div>
          <label className="flex flex-col gap-1 text-sm font-medium">
            Forecast made
            <select className={fieldClass} value={horizon} onChange={(e) => setHorizon(Number(e.target.value))}>
              {HORIZONS.map((h) => (
                <option key={h} value={h}>{h} h before</option>
              ))}
            </select>
          </label>
          <p className="text-xs text-muted-foreground">Almaty time. Hours with gaps in the sensor data are disabled.</p>
          {problem && <p role="status" className="text-sm text-destructive">{problem}</p>}
          <Button className="w-full cursor-pointer" disabled={Boolean(problem) || loading} onClick={compare}>
            {loading && <LoaderCircle aria-hidden="true" className="motion-safe:animate-spin" />}
            {loading ? "Comparing…" : "Compare with measurements"}
          </Button>
        </section>
      )}

      {message && (
        <p role={message.error ? "alert" : "status"} className={`text-sm ${message.error ? "text-destructive" : "text-muted-foreground"}`}>
          {message.text}
        </p>
      )}

      {result && (
        <section aria-label="Comparison result" className="space-y-3">
          <p className="text-sm">
            Forecast issued <span className="font-data">{formatHour(result.issue)}</span> for{" "}
            <span className="font-data">{formatHour(result.target)}</span>
          </p>

          <div className="grid grid-cols-3 gap-2" role="group" aria-label="Map layer">
            {VIEWS.map((v) => (
              <Button key={v.id} variant={view === v.id ? "secondary" : "outline"} aria-pressed={view === v.id}
                className="cursor-pointer" onClick={() => onViewChange(v.id)}>
                {v.label}
              </Button>
            ))}
          </div>

          {view === "error" ? (
            <Legend title="Forecast − observed, µg/m³" stops={errorStops} format={signed}
              note="Blue: forecast too low. Red: forecast too high." />
          ) : (
            <Legend note={view === "observed" ? "Interpolated from sensor measurements." : "Model estimate for the same hour."} />
          )}

          <div className="grid grid-cols-2 gap-2">
            <Metric label="Mean absolute error" value={m.mae} unit="µg/m³" />
            <Metric label="Bias" value={m.bias === null ? null : signed(m.bias)} unit="µg/m³" />
            <Metric label="Observed peak" value={m.observed_peak} unit="µg/m³" />
            <Metric label="Forecast peak" value={m.forecast_peak} unit="µg/m³" />
          </div>

          <p className="text-xs text-muted-foreground">
            {m.cells} comparable cells · model {result.methods || "—"}
            {m.bias !== null && Math.abs(m.bias) >= 1 && ` · on average the forecast was too ${m.bias > 0 ? "high" : "low"}`}
          </p>
          <p className="text-xs text-muted-foreground">
            {result.weather ? `Weather: ECMWF IFS run ${weatherRuns(result.weather)}` : "No weather forecast for this replay, fallback model only."}
          </p>
        </section>
      )}

      <CamsComparison />
    </div>
  );
}