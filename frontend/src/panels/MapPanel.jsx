import { ChevronLeft, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import Legend from "@/components/Legend";
import { formatHour } from "@/lib/time";
import { DISTRICT_COLORS } from "@/lib/colors";

// Что рисуем на карте: прогноз на час или типы районов из KMeans
const VIEWS = [
  { id: "forecast", label: "PM2.5 forecast" },
  { id: "districts", label: "District types" },
];

// Легенда типов районов: имена приходят с бэкенда вместе с ячейками (/clusters)
function districtLegend(districts) {
  const names = new Map();
  for (const f of districts.features) names.set(f.properties.cluster, f.properties.name);
  return [...names].sort(([a], [b]) => a - b);
}

function Districts({ districts }) {
  if (districts === undefined) return <p role="status" className="text-sm text-muted-foreground">Loading district types…</p>;
  if (districts === null) return <p className="text-sm text-muted-foreground">District types are not available on this server yet.</p>;
  return (
    <section aria-label="District types" className="space-y-3">
      <ul className="space-y-2">
        {districtLegend(districts).map(([id, name]) => (
          <li key={id} className="flex gap-2 text-sm">
            <span aria-hidden="true" className="mt-1 size-3 shrink-0 rounded-sm" style={{ background: DISTRICT_COLORS[id] }} />
            <span>{name}</span>
          </li>
        ))}
      </ul>
      <p className="text-xs text-muted-foreground">
        KMeans groups places by how their air behaves over a day and a year, using sensor history.
        Colours show the type of district, not today&apos;s PM<sub>2.5</sub>.
      </p>
    </section>
  );
}

// Сводка по городу на выбранный час — текстовая альтернатива карте (5%, медиана, 95% ячеек)
function summarize(layer) {
  const values = layer.features
    .map((f) => f.properties.pm25)
    .filter((v) => v !== null)
    .sort((a, b) => a - b);
  if (!values.length) return null;
  const at = (q) => values[Math.floor(q * (values.length - 1))];
  return { low: at(0.05), median: at(0.5), high: at(0.95), cells: values.length };
}

export default function MapPanel({ health, hour, onHourChange, layer, view = "forecast", onViewChange, districts }) {
  const index = health.hours.indexOf(hour);
  const last = health.hours.length - 1;
  const go = (i) => onHourChange(health.hours[Math.min(Math.max(i, 0), last)]);
  const stats = layer ? summarize(layer) : null;

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-lg font-semibold">
          PM<sub>2.5</sub> forecast
        </h2>
        <p className="text-sm text-muted-foreground">
          Model {health.model} · issued {formatHour(health.issue)}
        </p>
      </div>

      <div className="grid grid-cols-2 gap-2" role="group" aria-label="Map layer">
        {VIEWS.map((v) => (
          <Button key={v.id} variant={view === v.id ? "default" : "outline"} aria-pressed={view === v.id}
            className="cursor-pointer" onClick={() => onViewChange(v.id)}>
            {v.label}
          </Button>
        ))}
      </div>

      {view === "districts" ? <Districts districts={districts} /> : (
      <>
      <section aria-labelledby="hour-label" className="space-y-2">
        <div className="flex items-center justify-between">
          <span id="hour-label" className="text-sm font-medium">Hour, Almaty time</span>
          <Badge variant="secondary" className="font-data">+{index} h</Badge>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="icon" aria-label="Previous hour" disabled={index <= 0} onClick={() => go(index - 1)}>
            <ChevronLeft />
          </Button>
          <p className="font-data flex-1 text-center text-sm" aria-live="polite">{formatHour(hour)}</p>
          <Button variant="outline" size="icon" aria-label="Next hour" disabled={index >= last} onClick={() => go(index + 1)}>
            <ChevronRight />
          </Button>
        </div>
        <input
          type="range"
          min={0}
          max={last}
          value={index}
          onChange={(e) => go(Number(e.target.value))}
          aria-labelledby="hour-label"
          aria-valuetext={formatHour(hour)}
          className="w-full cursor-pointer accent-primary"
        />
      </section>

      {stats && (
        <section aria-label="City summary for this hour" className="space-y-1.5">
          <div className="grid grid-cols-3 gap-2 text-center">
            {[["Cleanest 5%", stats.low], ["Median", stats.median], ["Dirtiest 5%", stats.high]].map(([label, value]) => (
              <div key={label} className="rounded-lg bg-muted p-2">
                <p className="text-xs text-muted-foreground">{label}</p>
                <p className="font-data text-lg">{Math.round(value)}</p>
              </div>
            ))}
          </div>
          <p className="text-xs text-muted-foreground">Across {stats.cells} cells of 500 m, µg/m³.</p>
        </section>
      )}

      <Legend />
      </>
      )}
    </div>
  );
}