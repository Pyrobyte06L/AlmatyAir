import { GeoJSON, MapContainer, TileLayer, ZoomControl } from "react-leaflet";
import { OPACITY, pmColor } from "@/lib/colors";

// Ячейка сетки 500 м: цвет по PM2.5, прозрачность по надёжности оценки
function cellStyle(feature) {
  const { pm25, coverage } = feature.properties;
  return {
    stroke: false,
    fillColor: pm25 === null ? "#c7ced1" : pmColor(pm25),
    fillOpacity: OPACITY[coverage] ?? 0.5,
  };
}

// На широком экране слева лежит панель (~380 px): отступаем, чтобы город не прятался под ней
const padding = () => (window.innerWidth >= 768 ? [392, 16] : [16, 16]);

export default function MapView({ bounds, layer }) {
  return (
    <div role="region" aria-label="PM2.5 forecast map of Almaty" className="absolute inset-0 z-0">
      <MapContainer
        bounds={bounds}
        boundsOptions={{ paddingTopLeft: padding() }}
        zoomControl={false}
        className="h-full w-full"
      >
        <TileLayer
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          attribution="© OpenStreetMap contributors · OpenAQ"
        />
        <ZoomControl position="topright" />
        {layer && <GeoJSON key={`${layer.run_id}-${layer.time_utc}`} data={layer} style={cellStyle} />}
      </MapContainer>
    </div>
  );
}