import { useCallback, useEffect, useState } from "react";
import { Tabs as TabsPrimitive } from "@base-ui/react/tabs";
import { PanelLeftClose, PanelLeftOpen, History, House, Layers, MapPin, Moon, Route, Sun } from "lucide-react";
import "@fontsource-variable/unbounded";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { districtLayer, evaluationLayer, forecastLayer } from "@/lib/layers";
import { useTheme } from "@/lib/theme";
import RouteMapControls from "@/components/RouteMapControls";
import MapView from "@/components/MapView";
import HourStrip from "@/components/HourStrip";
import MapPanel from "@/panels/MapPanel";
import RoutePanel from "@/panels/RoutePanel";
import QualityPanel from "@/panels/QualityPanel";
import PlacePanel from "@/panels/PlacePanel";

// Вкладки сервиса. Quality — повтор прошлых прогнозов, поэтому значок «история»
const TABS = [
  { id: "map", title: "Map", icon: Layers },
  { id: "route", title: "Route", icon: Route },
  { id: "place", title: "Place", icon: MapPin },
  { id: "quality", title: "Quality", icon: History },
];

// Один и тот же пустой список, чтобы карта не пересчитывала маршруты на каждой отрисовке
const NO_ROUTES = [];

// На компьютере карта занимает весь экран, слева над ней плавают навигация и панель.
// На телефоне сверху карта, под ней панель, внизу полоса вкладок — порядок задают классы order-*
// tab и onTabChange приходят из Root: вкладка хранится в адресе страницы (#/map, #/route…)
export default function App({ tab, onTabChange }) {
  const [theme, toggleTheme] = useTheme();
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
  const [routes, setRoutes] = useState(NO_ROUTES);
  const [activeRoute, setActiveRoute] = useState(null);
  const [collapsed, setCollapsed] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [opacity, setOpacity] = useState(() => {
    try { return Number(localStorage.getItem("route-opacity") ?? 24); }
    catch { return 24; }
  });
  const routing = tab === "route";
  function updateRoutes(next) {
    setRoutes(next.length ? next : NO_ROUTES);
    setActiveRoute(next.at(-1)?.id);
    if (next.length) {
      setPicking(null);
      setCollapsed(false);
      setExpanded(false);
    }
  }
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
        setHour((current) => (current && h.hours.includes(current) ? current : h.departure_hours[0] ?? h.hours[0]));
      })
      .catch((e) => setError(e.message));
  }, []);

  useEffect(() => {
    loadHealth();
  }, [loadHealth]);

  // Сетка PM2.5 на выбранный час. Карта общая для всех вкладок, поэтому состояние здесь
  useEffect(() => {
    if (!hour) return;
    let current = true;
    api.map(hour).then((data) => {
      if (current) { setError(null); setLayer(data); }
    }).catch((e) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [hour, health?.run_id]);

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
    setCollapsed(false);
    setExpanded(false);
    setRoutes(NO_ROUTES);
    setPicking(routing ? (!points.a ? "a" : routeMode === "ab" && !points.b ? "b" : null) : null);
  }, [tab]); // eslint-disable-line react-hooks/exhaustive-deps

  // Клик по карте ставит точку A или B, если открыта вкладка маршрута и идёт выбор точки
  function handleMapClick(point) {
    // На вкладке Place каждый клик выбирает новое место
    if (tab === "place") {
      setPlacePoint(point);
      return;
    }
    if (tab !== "route" || !picking) return;
    changePoints({ ...points, [picking]: point });
  }

  function changePoints(next) {
    setExpanded(false);
    setPoints(next);
    setRoutes(NO_ROUTES);
    // В режиме круга нужна только точка A
    const pending = !next.a ? "a" : routeMode === "ab" && !next.b ? "b" : null;
    setPicking(pending);
    if (!pending) setCollapsed(false);
  }

  function resetRoute() {
    setPoints({});
    setRoutes(NO_ROUTES);
    setPicking("a");
  }

  function changeRouteMode(mode) {
    setRouteMode(mode);
    setRoutes(NO_ROUTES);
    setPicking(!points.a ? "a" : mode === "ab" && !points.b ? "b" : null);
  }

  // На вкладке Quality карта показывает повтор прогноза, на остальных — текущий прогноз
  const quality = tab === "quality";
  const showDistricts = tab === "map" && mapView === "districts" && districts;
  const fieldOpacity = routing ? opacity / 100 : tab === "place" ? 0.33
    : tab === "map" && !showDistricts ? 0.42 : 1;
  const fieldLayer = quality && evaluation
    ? evaluationLayer(evaluation, evaluationView, theme)
    : showDistricts
      ? districtLayer(districts, theme)
      : layer
        ? forecastLayer(layer, theme)
        : null;
  // Шкала часов нужна там, где карта показывает текущий прогноз
  const showHours = Boolean(health && hour && !routing && !quality && !showDistricts);

  return (
    <div className="map-shell relative flex h-dvh w-full flex-col overflow-hidden bg-background text-foreground md:flex-row">
      <TabsPrimitive.Root value={tab} onValueChange={onTabChange} className="contents">
        <TabsPrimitive.List
          aria-label="Service sections"
          className="map-nav order-3 flex shrink-0 bg-[var(--rail)] px-1 py-1 md:order-1 md:w-[76px] md:flex-col md:gap-1 md:px-2 md:py-3"
        >
          {TABS.map(({ id, title, icon: Icon }) => (
            <TabsPrimitive.Tab
              key={id}
              value={id}
              className="flex flex-1 cursor-pointer flex-col items-center gap-1 rounded-md py-2 text-[11px] font-medium text-[var(--rail-foreground)] transition-colors duration-150 outline-none hover:bg-[var(--rail-hover)] hover:text-white focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-[var(--primary)] aria-selected:bg-primary aria-selected:text-primary-foreground aria-selected:hover:bg-primary aria-selected:hover:text-primary-foreground md:flex-none md:py-2.5"
            >
              <Icon aria-hidden="true" className="size-5" strokeWidth={1.75} />
              {title}
            </TabsPrimitive.Tab>
          ))}
          <a
            href="#/"
            className="mt-auto hidden flex-col items-center gap-1 rounded-md py-2.5 text-[11px] font-medium text-[var(--rail-foreground)] transition-colors duration-150 hover:bg-[var(--rail-hover)] hover:text-white focus-visible:outline-2 focus-visible:outline-[var(--primary)] md:flex"
          >
            <House aria-hidden="true" className="size-5" strokeWidth={1.75} />
            Home
          </a>
        </TabsPrimitive.List>

        <aside data-collapsed={collapsed} data-expanded={expanded} className="map-card order-2 flex max-h-[55dvh] min-h-0 shrink-0 flex-col border-t bg-[var(--panel)] md:max-h-none md:w-[360px] md:border-t-0 md:border-r">
          <header className="flex items-center justify-between gap-2 border-b px-5 py-3">
            <a href="#/" className="wordmark rounded-sm focus-visible:outline-2 focus-visible:outline-ring" title="Back to the home page">
              AlmatyAir
            </a>
            <div className="ml-auto flex">
              <Button className="md:hidden" variant="ghost" size="sm" onClick={() => { setExpanded(!expanded); setCollapsed(false); }}>
                {expanded ? "Less" : "Expand"}
              </Button>
              <Button variant="ghost" size="icon" className="theme-toggle cursor-pointer" onClick={toggleTheme}
                aria-label={theme === "dark" ? "Switch to light map" : "Switch to dark map"}
                title={theme === "dark" ? "Light map" : "Dark map"}>
                {theme === "dark" ? <Sun /> : <Moon />}
              </Button>
              <Button variant="ghost" size="icon" aria-label={collapsed ? "Open panel" : "Collapse panel"}
                onClick={() => { setExpanded(false); setCollapsed(!collapsed); }}>
                {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
              </Button>
            </div>
          </header>

          <div hidden={collapsed} className="app-scroll min-h-0 overflow-y-auto px-5 py-4">
            {error && (
              <p role="alert" className="text-sm text-destructive">
                Cannot reach the AlmatyAir server: {error}. Check that Docker is running and reload the page.
              </p>
            )}
            {!health && !error && (
              <div className="space-y-3">
                <Skeleton className="h-6 w-2/3" />
                <Skeleton className="h-24 w-full" />
                <Skeleton className="h-9 w-full" />
              </div>
            )}

            {health && (
              <>
                {/* На телефоне шкала часов в панели: под картой ей нет места */}
                {showHours && (
                  <div className="mb-5 border-b pb-4 md:hidden">
                    <HourStrip compact hours={health.hours} hour={hour} onHourChange={setHour} />
                  </div>
                )}
                <TabsPrimitive.Panel value="map" className="outline-none">
                  <MapPanel health={health} layer={layer} view={mapView} onViewChange={setMapView} districts={districts} />
                </TabsPrimitive.Panel>
                <TabsPrimitive.Panel value="route" className="outline-none">
                  <RoutePanel health={health} mode={routeMode} onModeChange={changeRouteMode}
                    points={points} picking={picking} onPick={(key) => { setPicking(key); setExpanded(false); }} onPoints={changePoints} onReset={resetRoute}
                    activeRoute={activeRoute} onSelect={setActiveRoute} onRoutes={updateRoutes} onHourChange={setHour} onReleaseChanged={loadHealth} />
                </TabsPrimitive.Panel>
                <TabsPrimitive.Panel value="place" className="outline-none">
                  <PlacePanel health={health} point={placePoint} onHourChange={setHour} onReleaseChanged={loadHealth} />
                </TabsPrimitive.Panel>
                <TabsPrimitive.Panel value="quality" className="outline-none">
                  <QualityPanel result={evaluation} view={evaluationView}
                    onViewChange={setEvaluationView} onResult={setEvaluation} />
                </TabsPrimitive.Panel>
              </>
            )}
          </div>
        </aside>
      </TabsPrimitive.Root>

      <main className="relative isolate order-1 min-h-0 flex-1 md:order-3">
        {health && (
          <MapView bounds={health.map_bounds} collapsed={collapsed} activeRoute={activeRoute} onSelect={setActiveRoute}
            opacity={fieldOpacity}
            layer={routing && (!opacity || Date.parse(layer?.time_utc) !== Date.parse(hour)) ? null : fieldLayer} theme={theme}
            points={tab === "place" ? { p: placePoint } : !routing ? {} : routeMode === "loop" ? { a: points.a } : points}
            routes={routing ? routes : NO_ROUTES}
            picking={tab === "route" ? picking : tab === "place" ? "p" : null} onMapClick={handleMapClick} />
        )}
        {routing && hour && <RouteMapControls hour={hour} opacity={opacity} onOpacity={setOpacity} />}
        {showHours && (
          <div className="hour-dock pointer-events-none absolute inset-x-4 bottom-6 z-[600] hidden md:block">
            <div className="pointer-events-auto mx-auto max-w-[920px]">
              <HourStrip hours={health.hours} hour={hour} onHourChange={setHour} />
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
