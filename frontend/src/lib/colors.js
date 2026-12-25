// Линейная шкала: опорные точки [значение, RGB], между ними цвет смешивается линейно
function interpolate(stops, value) {
  if (value <= stops[0][0]) return rgb(stops[0][1]);
  for (let i = 1; i < stops.length; i++) {
    const [hi, cHi] = stops[i];
    if (value <= hi) {
      const [lo, cLo] = stops[i - 1];
      const t = (value - lo) / (hi - lo);
      return rgb(cLo.map((c, k) => c + t * (cHi[k] - c)));
    }
  }
  return rgb(stops[stops.length - 1][1]);
}

const rgb = (c) => `rgb(${c.map(Math.round).join(",")})`;

// То же смешение, но массивом [r, g, b] — для картинки плавного поля (src/lib/field.js)
function mixRgb(stops, value) {
  if (value <= stops[0][0]) return stops[0][1];
  for (let i = 1; i < stops.length; i++) {
    const [hi, cHi] = stops[i];
    if (value <= hi) {
      const [lo, cLo] = stops[i - 1];
      const t = (value - lo) / (hi - lo);
      return cLo.map((c, k) => Math.round(c + t * (cHi[k] - c)));
    }
  }
  return stops[stops.length - 1][1];
}

// Шкала PM2.5
export const colorStops = [
  [0, [116, 204, 148]],
  [10, [180, 219, 137]],
  [25, [247, 217, 129]],
  [50, [253, 169, 108]],
  [75, [234, 115, 109]],
  [100, [192, 95, 138]],
  [150, [138, 75, 156]],
];

// Ошибка прогноза (прогноз − факт): синий — занизил, белый — точно, красный — завысил
export const errorStops = [
  [-30, [33, 102, 172]],
  [-10, [146, 197, 222]],
  [0, [247, 247, 247]],
  [10, [244, 165, 130]],
  [30, [178, 24, 43]],
];

export const pmColor = (value) => interpolate(colorStops, value);
export const pmRgb = (value) => mixRgb(colorStops, value);
export const errorRgb = (value) => mixRgb(errorStops, value);
export const errorColor = (value) => interpolate(errorStops, value);

// Полоска легенды: опорные точки через равные промежутки
export const gradient = (stops) =>
  `linear-gradient(90deg, ${stops.map(([, c], i) => `${rgb(c)} ${(i / (stops.length - 1)) * 100}%`).join(", ")})`;
export const gradientCss = gradient(colorStops);

// Типы районов из KMeans: 0 — чище, 1 — обычные, 2 — самые грязные. Это не PM2.5, поэтому
// своя шкала (оттенки «смога», haze), чтобы её нельзя было спутать с цветами прогноза
export const DISTRICT_COLORS = ["#e6d9bf", "#b59766", "#6e5431"];

