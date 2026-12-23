import { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import { GeoJSON, MapContainer, Marker, Pane, Polygon, TileLayer, ZoomControl, useMap, useMapEvents } from "react-leaflet";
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

// Цвета маршрутов на тёмной подложке: тёмно-серая линия там не видна, бирюза светлее
const DARK_ROUTE = { "#0e7c8c": "#3fb6c5", "#334155": "#d5dcda", "#94a3b8": "#7f8a87" };
const routeStyle = (style, theme) => (theme === "dark" ? { ...style, color: DARK_ROUTE[style.color] ?? style.color } : style);

// Клик по карте: координаты уходят наверх, в App
function ClickHandler({ onClick }) {
  useMapEvents({ click: (e) => onClick?.({ lat: e.latlng.lat, lon: e.latlng.lng }) });
  return null;
}

// Когда появился маршрут, показываем его целиком
function FitToRoutes({ routes }) {
  const map = useMap();
  useEffect(() => {
    if (!routes.length) return;
    const bounds = L.geoJSON(routes.map((r) => r.feature)).getBounds();
    if (bounds.isValid()) map.fitBounds(bounds, { padding: [48, 48], maxZoom: 16 });
  }, [routes, map]);
  return null;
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
export default function MapView({ bounds, layer, theme, points = {}, routes = [], picking, onMapClick }) {
  const [probe, setProbe] = useState(null);
  const grid = useMemo(() => (layer ? buildGrid(layer.data) : null), [layer?.data]); // eslint-disable-line react-hooks/exhaustive-deps
  const field = useMemo(() => {
    if (!grid || !layer) return null;
    return { ...rasterize(grid, layer), label: layer.label };
  }, [grid, layer?.key]); // eslint-disable-line react-hooks/exhaustive-deps
  const placeRing = points.p && grid ? cellRing(grid, points.p.lat, points.p.lon) : null;

  return (
    <div role="region" aria-label="PM2.5 map of Almaty" className={`relative h-full w-full ${picking ? "picking" : ""}`}>
      <MapContainer bounds={bounds} boundsOptions={{ padding: [24, 24] }} zoomControl={false} className="h-full w-full">
        <TileLayer url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" attribution="© OpenStreetMap contributors · OpenAQ" />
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
            <GeoJSON key={`${r.id}-${r.version}-${theme}`} data={r.feature} interactive={false} style={routeStyle(r.style, theme)} />
          ))}
        </Pane>

        {["a", "b", "p"].map((key) =>
          points[key] ? (
            <Marker key={key} position={[points[key].lat, points[key].lon]} icon={PIN_ICONS[key]} title={PIN_TITLES[key]} keyboard={false} />
          ) : null,
        )}
        <ClickHandler onClick={onMapClick} />
        <ProbeEvents field={field} onProbe={setProbe} />
        <FitToRoutes routes={routes} />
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
