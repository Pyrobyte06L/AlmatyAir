import { useCallback, useEffect, useState } from "react";
import { BarChart3, Map as MapIcon, MapPin, Route } from "lucide-react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { districtCellStyle, evaluationCellStyle, forecastCellStyle } from "@/lib/colors";
import MapView from "@/components/MapView";
import ComingSoon from "@/components/ComingSoon";
import MapPanel from "@/panels/MapPanel";
import RoutePanel from "@/panels/RoutePanel";
import QualityPanel from "@/panels/QualityPanel";
import PlacePanel from "@/panels/PlacePanel";

// Вкладки из плана (раздел 7). Готовые наполняем, остальные пока с заглушкой
const TABS = [
  { id: "map", title: "Map", icon: MapIcon },
  { id: "route", title: "Route", icon: Route },
  { id: "place", title: "Place", icon: MapPin },
  { id: "quality", title: "Quality", icon: BarChart3 },
];

// Один и тот же пустой список, чтобы карта не пересчитывала маршруты на каждой отрисовке
const NO_ROUTES = [];

// tab и onTabChange приходят из Root: вкладка хранится в адресе страницы (#/map, #/route…),
// поэтому кнопка «назад» в браузере и ссылки с лицевой страницы открывают нужную вкладку
export default function App({ tab, onTabChange }) {
  const [health, setHealth] = useState(null);
  const [hour, setHour] = useState(null);
  const [layer, setLayer] = useState(null);
  const [error, setError] = useState(null);
  // Слой вкладки Map: прогноз или типы районов. districts: undefined — ещё не грузили, null — нет на сервере
  const [mapView, setMapView] = useState("forecast");
  const [districts, setDistricts] = useState(undefined);
  // Маршрут: точки A и B, какую точку сейчас выбираем на карте, линии маршрутов
  const [points, setPoints] = useState({});
  const [picking, setPicking] = useState(null);
  const [routes, setRoutes] = useState([]);
  const [routeMode, setRouteMode] = useState("ab"); // "ab" — из A в B, "loop" — круг
  // Place: выбранная точка для прогноза
  const [placePoint, setPlacePoint] = useState(null);
  // Проверка качества: результат повтора прогноза и что из него показываем на карте
  const [evaluation, setEvaluation] = useState(null);
  const [evaluationView, setEvaluationView] = useState("observed");

  // Метаданные активного выпуска прогноза. Вызываем снова, если вышел новый выпуск
  const loadHealth = useCallback(() => {
    api
      .health()
      .then((h) => {
        setHealth(h);
        setHour((current) => (current && h.hours.includes(current) ? current : h.hours[0]));
      })
      .catch((e) => setError(e.message));
  }, []);

  useEffect(() => {
    loadHealth();
  }, [loadHealth]);

  // Сетка PM2.5 на выбранный час. Карта общая для всех вкладок, поэтому состояние здесь
  useEffect(() => {
    if (!hour) return;
    api.map(hour).then(setLayer).catch((e) => setError(e.message));
  }, [hour]);

  // Типы районов не меняются между выпусками, поэтому грузим один раз, когда их впервые открыли
  useEffect(() => {
    if (mapView !== "districts" || districts !== undefined) return;
    api.clusters().then(setDistricts).catch(() => setDistricts(null));
  }, [mapView, districts]);

  // Сервис занимает весь экран: если на лицевой странице прокрутили вниз, начинаем сверху
  useEffect(() => {
    window.scrollTo(0, 0);
  }, []);

  // На вкладке маршрута сразу предлагаем выбрать точку A
  useEffect(() => {
    setPicking(tab === "route" && !points.a ? "a" : null);
  }, [tab]); // eslint-disable-line react-hooks/exhaustive-deps

  // Клик по карте ставит точку A или B, если открыта вкладка маршрута и идёт выбор точки
  function handleMapClick(point) {
    // На вкладке Place каждый клик выбирает новое место
    if (tab === "place") {
      setPlacePoint(point);
      return;
    }
    if (tab !== "route" || !picking) return;
    const next = { ...points, [picking]: point };
    setPoints(next);
    setRoutes([]);
    // В режиме круга нужна только точка A
    setPicking(!next.a ? "a" : routeMode === "ab" && !next.b ? "b" : null);
  }

  function resetRoute() {
    setPoints({});
    setRoutes([]);
    setPicking("a");
  }

  function changeRouteMode(mode) {
    setRouteMode(mode);
    setRoutes([]);
    setPicking(!points.a ? "a" : mode === "ab" && !points.b ? "b" : null);
  }

  // На вкладке Quality карта показывает повтор прогноза, на остальных — текущий прогноз
  const quality = tab === "quality";
  const showDistricts = tab === "map" && mapView === "districts" && districts;
  const cells = quality && evaluation
    ? { key: `eval-${evaluation.issue}-${evaluation.target}-${evaluationView}`, data: evaluation, style: evaluationCellStyle(evaluationView) }
    : showDistricts
      ? { key: "districts", data: districts, style: districtCellStyle }
      : layer
      ? { key: `${layer.run_id}-${layer.time_utc}`, data: layer, style: forecastCellStyle }
      : null;

  return (
    <div className="relative h-dvh w-full overflow-hidden bg-background text-foreground">
      {health && (
        <MapView bounds={health.map_bounds} cells={cells}
          points={tab === "place" ? { p: placePoint } : quality ? {} : routeMode === "loop" ? { a: points.a } : points}
          routes={quality || tab === "place" ? NO_ROUTES : routes}
          picking={tab === "route" ? picking : tab === "place" ? "p" : null} onMapClick={handleMapClick} />
      )}

      <aside className="absolute z-[1000] flex flex-col gap-4 overflow-hidden rounded-2xl border border-white/60 bg-white/85 p-4 shadow-xl backdrop-blur-xl max-md:inset-x-2 max-md:bottom-2 max-md:max-h-[60dvh] md:top-4 md:left-4 md:w-[360px] md:max-h-[calc(100dvh-2rem)]">
        <header className="flex items-center justify-between">
          <h1 className="text-xl font-semibold tracking-tight">
            <a href="#/" className="rounded-sm focus-visible:outline-2 focus-visible:outline-ring" title="Back to the home page">
              Almaty<span className="text-primary">Air</span>
            </a>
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
          <Tabs value={tab} onValueChange={onTabChange} className="flex min-h-0 flex-1 flex-col">
            <TabsList className="grid w-full grid-cols-4">
              {TABS.map(({ id, title, icon: Icon }) => (
                <TabsTrigger key={id} value={id} className="cursor-pointer gap-1.5">
                  <Icon aria-hidden="true" className="size-4" />
                  {title}
                </TabsTrigger>
              ))}
            </TabsList>
            <TabsContent value="map" className="min-h-0 flex-1 overflow-y-auto pt-2">
              <MapPanel health={health} hour={hour} onHourChange={setHour} layer={layer}
                view={mapView} onViewChange={setMapView} districts={districts} />
            </TabsContent>
            <TabsContent value="route" className="min-h-0 flex-1 overflow-y-auto pt-2">
              <RoutePanel health={health} mode={routeMode} onModeChange={changeRouteMode}
                points={points} picking={picking} onPick={setPicking} onReset={resetRoute}
                onRoutes={setRoutes} onHourChange={setHour} onReleaseChanged={loadHealth} />
            </TabsContent>
            <TabsContent value="place" className="min-h-0 flex-1 overflow-y-auto pt-2">
              <PlacePanel health={health} point={placePoint} onHourChange={setHour} onReleaseChanged={loadHealth} />
            </TabsContent>
            <TabsContent value="quality" className="min-h-0 flex-1 overflow-y-auto pt-2">
              <QualityPanel result={evaluation} view={evaluationView}
                onViewChange={setEvaluationView} onResult={setEvaluation} />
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