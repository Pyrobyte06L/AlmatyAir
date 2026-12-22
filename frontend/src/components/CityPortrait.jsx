import { useMemo } from "react";
import { pmColor } from "@/lib/colors";

// «Портрет» города для лицевой страницы: каждая ячейка 500 м — квадрат цвета текущего прогноза PM2.5.
// Вход: GeoJSON сетки из /map. Проекция простая (долготу сжимаем на cos широты), для одного города этого хватает
const SCALE = 10000;
const GAP = 0.12; // доля стороны квадрата под промежуток между ячейками
const OPACITY = { missing: 0.2, weak: 0.55, reliable: 0.95 };

function layout(layer) {
  const boxes = layer.features.map((f) => {
    const ring = f.geometry.coordinates[0];
    const lons = ring.map((p) => p[0]);
    const lats = ring.map((p) => p[1]);
    return {
      id: f.properties.cell_id,
      pm25: f.properties.pm25,
      coverage: f.properties.coverage,
      west: Math.min(...lons),
      east: Math.max(...lons),
      south: Math.min(...lats),
      north: Math.max(...lats),
    };
  });
  const west = Math.min(...boxes.map((b) => b.west));
  const east = Math.max(...boxes.map((b) => b.east));
  const south = Math.min(...boxes.map((b) => b.south));
  const north = Math.max(...boxes.map((b) => b.north));
  const k = Math.cos((((south + north) / 2) * Math.PI) / 180);
  return {
    width: (east - west) * k * SCALE,
    height: (north - south) * SCALE,
    cells: boxes.map((b) => {
      const w = (b.east - b.west) * k * SCALE;
      const h = (b.north - b.south) * SCALE;
      return { ...b, x: (b.west - west) * k * SCALE + (w * GAP) / 2, y: (north - b.north) * SCALE + (h * GAP) / 2, w: w * (1 - GAP), h: h * (1 - GAP) };
    }),
  };
}

export default function CityPortrait({ layer }) {
  const { width, height, cells } = useMemo(() => layout(layer), [layer]);
  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={`Map of Almaty made of ${cells.length} squares of 500 m, coloured by the current PM2.5 forecast.`}
      className="h-auto w-full motion-safe:animate-in motion-safe:fade-in motion-safe:duration-700"
    >
      {cells.map((c) => (
        <rect
          key={c.id}
          x={c.x}
          y={c.y}
          width={c.w}
          height={c.h}
          rx={c.w * 0.2}
          fill={c.pm25 === null ? "#334155" : pmColor(c.pm25)}
          fillOpacity={OPACITY[c.coverage] ?? 0.6}
        />
      ))}
    </svg>
  );
}