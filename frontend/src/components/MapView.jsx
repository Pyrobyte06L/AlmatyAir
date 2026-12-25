import { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import { GeoJSON, MapContainer, Marker, Pane, Polygon, TileLayer, ZoomControl, useMap, useMapEvents } from "react-leaflet";
import { formatDuration } from "@/lib/routing";
import { buildGrid, cellRing, rasterize } from "@/lib/field";

// Значки точек. Буква A или B стоит над ножкой, а сама точка — кружок у основания ножки:
// так буква не закрывает место, которое человек выбрал. Стили — .pin в index.css
const pinIcon = (key) =>
  L.divIcon({
    className: "",
    html: `<div class="pin pin-${key}"><span class="pin-label">${key.toUpperCase()}</span><span class="pin-stem"></span><span class="pin-foot"></span></div>`,
    iconSize: [28, 43],
    iconAnchor: [14, 39],
  });
const PIN_ICONS = {
  a: pinIcon("a"),
  b: pinIcon("b"),
  // Выбранное место на вкладке Place: «щуп» в центре, вокруг — контур ячейки 500 м, к которой относится прогноз
  p: L.divIcon({ className: "", html: '<div class="probe"><span></span></div>', iconSize: [18, 18], iconAnchor: [9, 9] }),
};
const PIN_TITLES = { a: "Point A", b: "Point B", p: "Selected place" };

// На тёмной карте используем светлые варианты тех же линий.
const DARK_ROUTE = { "#6350b6": "#b8a8ff", "#334155": "#fff1d9", "#94a3b8": "#8991a6" };
const routeStyle = (style, theme) => theme === "dark"
  ? { ...style, color: DARK_ROUTE[style.color] ?? style.color }
  : style;

// Клик по карте: координаты уходят наверх, в App
function ClickHandler({ onClick }) {
  useMapEvents({ click: (e) => onClick?.({ lat: e.latlng.lat, lon: e.latlng.lng }) });
  return null;
}

// Учитываем реальную ширину панели и высоту карты после изменения размера окна.
function FitToRoutes({ routes, bounds, collapsed }) {
  const map = useMap();
  const initialized = useRef(false);
  useEffect(() => {
    const container = map.getContainer();
    const panel = container.closest(".map-shell").querySelector(".map-card");
    const target = routes.length ? L.geoJSON(routes.map(r => r.feature)).getBounds() : bounds;
    function fit() {
      map.invalidateSize();
      if (!routes.length && initialized.current) return;
      initialized.current = true;
      const desktop = window.matchMedia("(min-width: 768px)").matches;
      const left = desktop ? panel.getBoundingClientRect().right + 28 : 20;
      const bottom = routes.length && container.clientWidth >= 1024 ? 120 : 32;
      map.fitBounds(target, {
        paddingTopLeft: [left, routes.length ? Math.min(108, container.clientHeight / 3) : 28],
        paddingBottomRight: [routes.length ? 68 : 30, bottom],
        maxZoom: 16, animate: false,
      });
    }
    const observer = new ResizeObserver(fit);
    observer.observe(container);
    return () => observer.disconnect();
  }, [routes, bounds, map, collapsed]);
  return null;
}

// У двух похожих путей смещаем плашки к разным участкам линии.
function RouteLabel({ route, fraction, onSelect }) {
  const coords = route.feature.geometry.coordinates;
  const pos = (coords.length - 1) * fraction;
  const start = coords[Math.floor(pos)];
  const end = coords[Math.ceil(pos)];
  const [lon, lat] = start.map((v, i) => v + (end[i] - v) * (pos % 1));
  const duration = formatDuration(route.feature.properties.duration_s);
  const icon = L.divIcon({
    className: "route-time" + (route.style.dashArray ? " alternate" : ""),
    html: duration,
    iconSize: null, iconAnchor: [0, 39],
  });
  return <Marker position={[lat, lon]} icon={icon} title={duration} eventHandlers={{ click: () => onSelect(route.id) }} />;
}

// Плавное поле — одна картинка поверх подложки. При смене часа меняем только картинку, без мигания
function FieldOverlay({ field }) {
  const map = useMap();
  const overlay = useRef(null);
  useEffect(() => {
    if (!field) {
      overlay.current?.remove();
      overlay.current = null;
    } else if (!overlay.current) {
      // Своя панель под линиями и значками: поле никогда не закроет контур ячейки или маршрут
      if (!map.getPane("pm-field")) {
        const pane = map.createPane("pm-field");
        pane.style.zIndex = 350;
        pane.style.pointerEvents = "none";
      }
      overlay.current = L.imageOverlay(field.url, field.bounds, { pane: "pm-field", interactive: false, className: "pm-field" }).addTo(map);
    } else {
      overlay.current.setUrl(field.url);
      overlay.current.setBounds(L.latLngBounds(field.bounds));
    }
  }, [field, map]);
  useEffect(
    () => () => {
      overlay.current?.remove();
      overlay.current = null;
    },
    [],
  );
  return null;
}

// Значение под курсором: в плавном поле нет границ ячеек, поэтому точное число показываем рядом с мышью
function ProbeEvents({ field, onProbe }) {
  const frame = useRef(0);
  useMapEvents({
    mousemove(e) {
      if (!field) return;
      cancelAnimationFrame(frame.current);
      frame.current = requestAnimationFrame(() => {
        const s = field.sample(e.latlng.lat, e.latlng.lng);
        onProbe(s ? { x: e.containerPoint.x, y: e.containerPoint.y, ...field.label(s) } : null);
      });
    },
    mouseout() {
      cancelAnimationFrame(frame.current);
      onProbe(null);
    },
    movestart: () => onProbe(null),
  });
  return null;
}

// layer — слой поля из src/lib/layers.js: { key, data, value, alpha, color, label, categorical }
export default function MapView({ preview = false, bounds, layer, theme, opacity, activeRoute, onSelect, collapsed, points = {}, routes = [], picking, onMapClick }) {
  const [probe, setProbe] = useState(null);
  const grid = useMemo(() => (layer ? buildGrid(layer.data) : null), [layer?.data]); // eslint-disable-line react-hooks/exhaustive-deps
  const field = useMemo(() => {
    if (!grid || !layer) return null;
    return { ...rasterize(grid, layer), label: layer.label };
  }, [grid, layer?.key]); // eslint-disable-line react-hooks/exhaustive-deps
  const placeRing = points.p && grid ? cellRing(grid, points.p.lat, points.p.lon) : null;

  return (
    <div style={{ "--field-opacity": opacity }} role="region" aria-label="PM2.5 map of Almaty" className={`relative h-full w-full ${picking ? "picking" : ""}`}>
      <MapContainer scrollWheelZoom={!preview} dragging={!preview} bounds={bounds} zoomSnap={0.25} boundsOptions={{ padding: [24, 24] }} zoomControl={false} className="h-full w-full">
        {/* Плитки OSM идут через наш сервер: он хранит уже открытые (src/map_routing/tiles.py) */}
        <TileLayer url="/tiles/{z}/{x}/{y}.png" maxZoom={19} attribution="© OpenStreetMap contributors · OpenAQ" />
        <ZoomControl position="topright" />
        <FieldOverlay field={field} />

        {placeRing && (
          <Polygon positions={placeRing.map(([lon, lat]) => [lat, lon])} interactive={false}
            pathOptions={{ className: "place-cell", weight: 1.5, fill: false, dashArray: "5 4" }} />
        )}

        {/* Свой слой над полем: при смене часа поле перерисовывается, а маршрут остаётся сверху */}
        <Pane name="routes" style={{ zIndex: 450 }}>
          {routes.map((r) => (
            <GeoJSON key={`${r.id}-casing-${r.version}-${theme}`} data={r.feature} interactive={false}
              style={{ color: theme === "dark" ? "#0d0f0e" : "#ffffff", weight: r.style.weight + 4, opacity: 0.9 }} />
          ))}
          {routes.map((r) => (
            <GeoJSON key={`${r.id}-${r.version}-${theme}`} data={r.feature}
              eventHandlers={{ click: () => onSelect(r.id) }}
              style={routeStyle({ ...r.style, weight: r.style.weight + (activeRoute === r.id ? 1 : -1) }, theme)} />
          ))}
        </Pane>
        {routes.map((r, i) => <RouteLabel key={r.id} route={r} onSelect={onSelect}
          fraction={routes.length === 1 ? 0.5 : i ? 0.35 : 0.65} />)}

        {["a", "b", "p"].map((key) =>
          points[key] ? (
            <Marker key={key} position={[points[key].lat, points[key].lon]} icon={PIN_ICONS[key]} title={PIN_TITLES[key]} keyboard={false} />
          ) : null,
        )}
        <ClickHandler onClick={onMapClick} />
        <ProbeEvents field={field} onProbe={setProbe} />
        {!preview && <FitToRoutes routes={routes} bounds={bounds} collapsed={collapsed} />}
      </MapContainer>

      {probe && (
        <div className="map-probe" style={{ transform: `translate(${probe.x + 14}px, ${probe.y + 14}px)` }} aria-hidden="true">
          <span className="font-data">{probe.value}</span>
          {probe.note && <span className="map-probe-note">{probe.note}</span>}
        </div>
      )}
    </div>
  );
}
