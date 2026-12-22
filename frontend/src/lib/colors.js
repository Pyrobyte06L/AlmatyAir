// Шкала PM2.5 (та же, что на старом сайте): опорные точки (мкг/м³, RGB), между ними цвет смешивается линейно
export const colorStops = [
  [0, [26, 152, 80]],
  [10, [145, 207, 96]],
  [25, [254, 224, 90]],
  [50, [253, 141, 60]],
  [75, [227, 26, 28]],
  [100, [150, 20, 100]],
  [150, [73, 0, 106]],
];

const rgb = (c) => `rgb(${c.map(Math.round).join(",")})`;

export function pmColor(pm25) {
  if (pm25 <= colorStops[0][0]) return rgb(colorStops[0][1]);
  for (let i = 1; i < colorStops.length; i++) {
    const [hi, cHi] = colorStops[i];
    if (pm25 <= hi) {
      const [lo, cLo] = colorStops[i - 1];
      const t = (pm25 - lo) / (hi - lo);
      return rgb(cLo.map((c, k) => c + t * (cHi[k] - c)));
    }
  }
  return rgb(colorStops[colorStops.length - 1][1]);
}

// Полоска легенды: те же опорные точки через равные промежутки
export const gradientCss = `linear-gradient(90deg, ${colorStops
  .map(([, c], i) => `${rgb(c)} ${(i / (colorStops.length - 1)) * 100}%`)
  .join(", ")})`;

// Прозрачность ячейки по надёжности оценки (сколько датчиков рядом)
export const OPACITY = { missing: 0.08, weak: 0.25, reliable: 0.6 };