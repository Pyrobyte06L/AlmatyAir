import { useMemo } from "react";
import { pmColor } from "@/lib/colors";

// Город из ячеек 500 м: каждая ячейка — плитка цвета прогноза PM2.5, как смальта в мозаике.
// Вход: GeoJSON сетки из /map. crop — какую часть города показать, доли [запад, север, восток, юг].
// Проекция простая (долготу сжимаем на cos широты), для одного города этого хватает
const SCALE = 10000;
const GAP = 0.14; // доля стороны плитки под шов между плитками
const OPACITY = { missing: 0.35, weak: 0.5, reliable: 1 };
const MISSING = "#c9d3d7";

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

export default function CityPortrait({ layer, crop = [0, 0, 1, 1], label, className }) {
  const { width, height, cells } = useMemo(() => layout(layer), [layer]);
  const [x0, y0, x1, y1] = crop;
  const viewBox = `${x0 * width} ${y0 * height} ${(x1 - x0) * width} ${(y1 - y0) * height}`;
  return (
    <svg viewBox={viewBox} role="img" aria-label={label} className={className}>
      {cells.map((c) => (
        <rect
          key={c.id}
          className="la-tile"
          x={c.x}
          y={c.y}
          width={c.w}
          height={c.h}
          rx={c.w * 0.12}
          fill={c.pm25 === null ? MISSING : pmColor(c.pm25)}
          fillOpacity={OPACITY[c.coverage] ?? 0.6}
        />
      ))}
    </svg>
  );
}
