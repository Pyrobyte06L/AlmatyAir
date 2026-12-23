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

// Шкала PM2.5 (та же, что на старом сайте)
export const colorStops = [
  [0, [26, 152, 80]],
  [10, [145, 207, 96]],
  [25, [254, 224, 90]],
  [50, [253, 141, 60]],
  [75, [227, 26, 28]],
  [100, [150, 20, 100]],
  [150, [73, 0, 106]],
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
export const errorColor = (value) => interpolate(errorStops, value);

// Полоска легенды: опорные точки через равные промежутки
export const gradient = (stops) =>
  `linear-gradient(90deg, ${stops.map(([, c], i) => `${rgb(c)} ${(i / (stops.length - 1)) * 100}%`).join(", ")})`;
export const gradientCss = gradient(colorStops);

// Прозрачность ячейки по надёжности оценки (сколько датчиков рядом)
export const OPACITY = { missing: 0.08, weak: 0.25, reliable: 0.6 };
const MISSING = "#c7ced1";

// Ячейка текущего прогноза: цвет по PM2.5, прозрачность по надёжности
export function forecastCellStyle(feature) {
  const { pm25, coverage } = feature.properties;
  return { stroke: false, fillColor: pm25 === null ? MISSING : pmColor(pm25), fillOpacity: OPACITY[coverage] ?? 0.5 };
}

// Ячейка проверки: view — что показываем (observed, forecast или error)
export function evaluationCellStyle(view) {
  return (feature) => {
    const value = feature.properties[view];
    if (value === null) return { stroke: false, fillColor: MISSING, fillOpacity: OPACITY.missing };
    return { stroke: false, fillColor: view === "error" ? errorColor(value) : pmColor(value), fillOpacity: 0.6 };
  };
}
// Типы районов из KMeans: 0 — чище, 1 — обычные, 2 — самые грязные. Это не PM2.5, поэтому
// своя шкала (оттенки «смога», haze), чтобы её нельзя было спутать с цветами прогноза
export const DISTRICT_COLORS = ["#e6d9bf", "#b59766", "#6e5431"];

export function districtCellStyle(feature) {
  return { stroke: false, fillColor: DISTRICT_COLORS[feature.properties.cluster] ?? MISSING, fillOpacity: 0.55 };
}
