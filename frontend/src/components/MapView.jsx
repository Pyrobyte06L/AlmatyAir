import { useEffect } from "react";
import L from "leaflet";
import { GeoJSON, MapContainer, Marker, Pane, TileLayer, ZoomControl, useMap, useMapEvents } from "react-leaflet";

// На широком экране слева лежит панель (~380 px): отступаем, чтобы город не прятался под ней
const padding = () => (window.innerWidth >= 768 ? [392, 16] : [16, 16]);

// Значки точек A и B маршрута и выбранного места на вкладке Place (стиль .route-pin в index.css)
const PIN_ICONS = {
  ...Object.fromEntries(
    ["a", "b"].map((key) => [
      key,
      L.divIcon({ className: `route-pin route-pin-${key} text-sm`, html: key.toUpperCase(), iconSize: [30, 30], iconAnchor: [15, 15] }),
    ]),
  ),
  p: L.divIcon({ className: "route-pin route-pin-a", html: "", iconSize: [22, 22], iconAnchor: [11, 11] }),
};
const PIN_TITLES = { a: "Point A", b: "Point B", p: "Selected place" };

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
    if (bounds.isValid()) map.fitBounds(bounds, { paddingTopLeft: padding(), paddingBottomRight: [32, 32], maxZoom: 16 });
  }, [routes, map]);
  return null;
}

// cells — сетка 500 м: { key, data (GeoJSON), style (функция стиля ячейки) }
export default function MapView({ bounds, cells, points = {}, routes = [], picking, onMapClick }) {
  return (
    <div role="region" aria-label="PM2.5 map of Almaty" className={`absolute inset-0 z-0 ${picking ? "picking" : ""}`}>
      <MapContainer bounds={bounds} boundsOptions={{ paddingTopLeft: padding() }} zoomControl={false} className="h-full w-full">
        <TileLayer url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" attribution="© OpenStreetMap contributors · OpenAQ" />
        <ZoomControl position="topright" />
        {cells && <GeoJSON key={cells.key} data={cells.data} style={cells.style} />}

        {/* Свой слой над сеткой: при смене часа сетка перерисовывается, а маршрут остаётся сверху */}
        <Pane name="routes" style={{ zIndex: 450 }}>
          {routes.map((r) => (
            <GeoJSON key={`${r.id}-casing-${r.version}`} data={r.feature} interactive={false}
              style={{ color: "#ffffff", weight: r.style.weight + 4, opacity: 0.9 }} />
          ))}
          {routes.map((r) => (
            <GeoJSON key={`${r.id}-${r.version}`} data={r.feature} interactive={false} style={r.style} />
          ))}
        </Pane>

        {["a", "b", "p"].map((key) =>
          points[key] ? (
            <Marker key={key} position={[points[key].lat, points[key].lon]} icon={PIN_ICONS[key]} title={PIN_TITLES[key]} />
          ) : null,
        )}
        <ClickHandler onClick={onMapClick} />
        <FitToRoutes routes={routes} />
      </MapContainer>
    </div>
  );
}