import { useEffect, useMemo, useState } from "react";
import { buildGrid, rasterize } from "@/lib/field";
import { pmRgb } from "@/lib/colors";

// Город как плавное поле PM2.5 — то же, что на карте сервиса (src/lib/field.js), только без подложки.
// layer — GeoJSON сетки из /map. crop — какую часть города показать, доли [запад, север, восток, юг].
// При смене часа новая картинка проявляется поверх старой, поэтому смог «перетекает», а не мигает

const ALPHA = {
  light: { reliable: 0.95, weak: 0.75 },
  dark: { reliable: 0.9, weak: 0.7 },
};

export default function CityField({ layer, theme = "light", crop = [0, 0, 1, 1], label, className = "" }) {
  const grid = useMemo(() => buildGrid(layer), [layer]);
  const field = useMemo(() => {
    if (!grid) return null;
    const a = ALPHA[theme];
    // Чётче, чем на карте: картинка крупная и висит без подложки, поэтому больше пикселей,
    // слабее размытие и ровный край города
    return rasterize(grid, { value: (f) => f.properties.pm25, alpha: (f) => a[f.properties.coverage] ?? 0, color: pmRgb },
      { pxPerCell: 14, blurCells: 0.22, crispEdge: true });
  }, [grid, theme]);

  // Две последние картинки: старая лежит снизу, пока новая проявляется
  const [frames, setFrames] = useState([]);
  useEffect(() => {
    if (field) setFrames((list) => [...list.slice(-1), field.url]);
  }, [field]);

  if (!field) return null;
  const [x0, y0, x1, y1] = crop;
  const cw = x1 - x0;
  const ch = y1 - y0;
  const style = {
    position: "absolute",
    width: `${100 / cw}%`,
    height: `${100 / ch}%`,
    left: `${(-x0 / cw) * 100}%`,
    top: `${(-y0 / ch) * 100}%`,
  };
  return (
    <div role="img" aria-label={label} className={`la-field ${className}`} style={{ aspectRatio: `${cw * field.width} / ${ch * field.height}` }}>
      {frames.map((url, i) => (
        <img key={url} src={url} alt="" style={style} className={i === frames.length - 1 && frames.length > 1 ? "la-field-new" : ""} />
      ))}
    </div>
  );
}
