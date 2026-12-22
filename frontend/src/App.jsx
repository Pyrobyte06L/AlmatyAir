import { useEffect, useState } from "react";
import { BarChart3, Map as MapIcon, MapPin, Route } from "lucide-react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import MapView from "@/components/MapView";
import ComingSoon from "@/components/ComingSoon";
import MapPanel from "@/panels/MapPanel";

// Вкладки из плана (раздел 7). Готовые наполняем, остальные пока с заглушкой
const TABS = [
  { id: "map", title: "Map", icon: MapIcon },
  { id: "route", title: "Route", icon: Route, soon: "Clean routes from A to B and loops." },
  { id: "place", title: "Place", icon: MapPin, soon: "48-hour forecast for any point in the city." },
  { id: "quality", title: "Quality", icon: BarChart3, soon: "How accurate the forecast models are." },
];

export default function App() {
  const [health, setHealth] = useState(null);
  const [hour, setHour] = useState(null);
  const [layer, setLayer] = useState(null);
  const [error, setError] = useState(null);

  // Метаданные активного выпуска прогноза: часы, модель, границы карты
  useEffect(() => {
    api
      .health()
      .then((h) => {
        setHealth(h);
        setHour(h.hours[0]);
      })
      .catch((e) => setError(e.message));
  }, []);

  // Сетка PM2.5 на выбранный час. Карта общая для всех вкладок, поэтому состояние здесь
  useEffect(() => {
    if (!hour) return;
    api.map(hour).then(setLayer).catch((e) => setError(e.message));
  }, [hour]);

  return (
    <div className="relative h-dvh w-full overflow-hidden bg-background text-foreground">
      {health && <MapView bounds={health.map_bounds} layer={layer} />}

      <aside className="absolute z-[1000] flex flex-col gap-4 overflow-hidden rounded-2xl border border-white/60 bg-white/85 p-4 shadow-xl backdrop-blur-xl max-md:inset-x-2 max-md:bottom-2 max-md:max-h-[60dvh] md:top-4 md:left-4 md:w-[360px] md:max-h-[calc(100dvh-2rem)]">
        <header className="flex items-center justify-between">
          <h1 className="text-xl font-semibold tracking-tight">
            Almaty<span className="text-primary">Air</span>
          </h1>
        </header>

        {error && (
          <p role="alert" className="text-sm text-destructive">
            Backend unavailable: {error}
          </p>
        )}
        {!health && !error && (
          <div className="space-y-3">
            <Skeleton className="h-9 w-full" />
            <Skeleton className="h-24 w-full" />
          </div>
        )}

        {health && (
          <Tabs defaultValue="map" className="flex min-h-0 flex-1 flex-col">
            <TabsList className="grid w-full grid-cols-4">
              {TABS.map(({ id, title, icon: Icon }) => (
                <TabsTrigger key={id} value={id} className="cursor-pointer gap-1.5">
                  <Icon aria-hidden="true" className="size-4" />
                  {title}
                </TabsTrigger>
              ))}
            </TabsList>
            <TabsContent value="map" className="min-h-0 flex-1 overflow-y-auto pt-2">
              <MapPanel health={health} hour={hour} onHourChange={setHour} layer={layer} />
            </TabsContent>
            {TABS.filter((t) => t.soon).map((t) => (
              <TabsContent key={t.id} value={t.id} className="pt-2">
                <ComingSoon title={t.title} text={t.soon} />
              </TabsContent>
            ))}
          </Tabs>
        )}
      </aside>
    </div>
  );
}