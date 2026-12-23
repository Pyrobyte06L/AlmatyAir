import { Button } from "@/components/ui/button";
import Legend from "@/components/Legend";
import { formatHour } from "@/lib/time";
import { DISTRICT_COLORS } from "@/lib/colors";

// Что рисуем на карте: прогноз на час или типы районов из KMeans
const VIEWS = [
  { id: "forecast", label: "Forecast" },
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

// Час выбирают на шкале под картой (HourStrip), здесь — что показывает карта и сводка по городу
export default function MapPanel({ health, layer, view = "forecast", onViewChange, districts }) {
  const stats = layer ? summarize(layer) : null;

  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h2 className="text-lg font-semibold">Air across the city</h2>
        <p className="text-sm text-muted-foreground">
          Model {health.model}, issued {formatHour(health.issue)}.
          <span className="hidden md:inline"> Hover the map to read the value at any point.</span>
        </p>
      </div>

      <div className="grid grid-cols-2 gap-1 rounded-md border bg-muted p-1" role="group" aria-label="Map layer">
        {VIEWS.map((v) => (
          <Button key={v.id} variant="ghost" aria-pressed={view === v.id} onClick={() => onViewChange(v.id)}
            className="cursor-pointer aria-pressed:bg-card aria-pressed:text-foreground aria-pressed:shadow-sm text-muted-foreground">
            {v.label}
          </Button>
        ))}
      </div>

      {view === "districts" ? <Districts districts={districts} /> : (
        <>
          {stats && (
            <section aria-labelledby="city-hour" className="space-y-3">
              <h3 id="city-hour" className="text-sm font-medium">
                City at <span className="font-data">{formatHour(layer.time_utc)}</span>
              </h3>
              <dl className="grid grid-cols-3 gap-4">
                {[["Cleanest 5%", stats.low], ["Median", stats.median], ["Dirtiest 5%", stats.high]].map(([label, value]) => (
                  <div key={label} className="readout">
                    <dt className="text-xs text-muted-foreground">{label}</dt>
                    <dd className="font-data text-xl leading-tight">{Math.round(value)}</dd>
                  </div>
                ))}
              </dl>
              <p className="text-xs text-muted-foreground">µg/m³, across {stats.cells} map cells of 500 m.</p>
            </section>
          )}
          <Legend />
        </>
      )}
    </div>
  );
}
