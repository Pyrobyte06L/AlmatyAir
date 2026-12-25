// Управление видимостью поля на вкладке маршрутов. Получает час и прозрачность,
// возвращает новое значение через onOpacity. Открыть в приложении на #/route.
import { CalendarDays, Layers, X } from "lucide-react";
import Legend from "./Legend";
import { formatHour } from "@/lib/time";

export default function RouteMapControls({ hour, opacity, onOpacity }) {
  function change(value) {
    onOpacity(value);
    try { localStorage.setItem("route-opacity", String(value)); }
    catch { /* В приватном режиме настройка останется до перезагрузки */ }
  }
  return (
    <>
      <div className="route-tools absolute right-3 top-3 z-[1010] flex gap-2 text-sm font-medium">
        {opacity > 0 && <span className="map-chip"><CalendarDays size={16} />
          <span className="hidden lg:inline">Forecast · </span>{formatHour(hour)}
        </span>}
        <button className="map-chip" popoverTarget="route-layers"><Layers size={17} />Layers</button>
      </div>
      <div popover="auto" id="route-layers" className="fixed inset-auto right-3 top-16 w-64 rounded-xl border bg-card p-4 text-sm text-foreground shadow-xl">
        <div className="flex items-center justify-between">
          <label className="flex items-center gap-2 font-medium">
            <input type="checkbox" checked={opacity > 0} onChange={() => change(opacity ? 0 : 24)} />PM2.5 forecast
          </label>
          <button aria-label="Close layers" popoverTarget="route-layers" popoverTargetAction="hide"><X size={16} /></button>
        </div>
        <label className="mt-4 block">Opacity <span className="float-right">{opacity}%</span>
          <input className="my-2 w-full" type="range" min="0" max="100" value={opacity} onChange={e => change(Number(e.target.value))} />
        </label>
        <Legend />
      </div>
      {opacity > 0 && <div className="map-chip absolute bottom-6 right-4 z-[500] hidden w-64 lg:block"><Legend note={null} /></div>}
    </>
  );
}
