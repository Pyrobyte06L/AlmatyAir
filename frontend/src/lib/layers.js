// Слои плавного поля для карты: что брать из ячейки, каким цветом рисовать и что писать под курсором.
// Ячейки приходят с сервера GeoJSON-квадратами; рисует их src/lib/field.js

import { DISTRICT_COLORS, errorRgb, pmRgb } from "@/lib/colors";

// Насыщенность поля по надёжности (сколько датчиков рядом). На тёмной подложке поле плотнее,
// иначе полупрозрачные цвета тонут в чёрном
const COVERAGE = {
  light: { reliable: 0.62, weak: 0.3 },
  dark: { reliable: 0.74, weak: 0.4 },
};

const hexRgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const DISTRICT_RGB = DISTRICT_COLORS.map(hexRgb);

const signed = (v) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(0)}`;

// Подпись под курсором: значение и, если датчиков мало, предупреждение
function pmLabel(reliable) {
  return (s) => ({
    value: `${Math.round(s.value)} µg/m³`,
    note: s.alpha < reliable * 0.8 ? "Few sensors nearby" : null,
  });
}

export function forecastLayer(layer, theme) {
  const a = { reliable: 1, weak: COVERAGE[theme].weak / COVERAGE[theme].reliable };
  return {
    key: `${layer.run_id}-${layer.time_utc}-${theme}`,
    data: layer,
    value: (f) => f.properties.pm25,
    alpha: (f) => a[f.properties.coverage] ?? 0,
    color: pmRgb,
    label: pmLabel(a.reliable),
  };
}

// Повтор прогноза на вкладке Quality: view — observed, forecast или error
export function evaluationLayer(result, view, theme) {
  const a = COVERAGE[theme].reliable;
  return {
    key: `eval-${result.issue}-${result.target}-${view}-${theme}`,
    data: result,
    value: (f) => f.properties[view],
    alpha: () => a,
    color: view === "error" ? errorRgb : pmRgb,
    label: view === "error"
      ? (s) => ({ value: `${signed(s.value)} µg/m³`, note: s.value > 0 ? "Forecast too high" : s.value < 0 ? "Forecast too low" : null })
      : (s) => ({ value: `${Math.round(s.value)} µg/m³`, note: null }),
  };
}

// Типы районов KMeans: значения не смешиваем, берём ближайшую ячейку, края только смягчаем
export function districtLayer(districts, theme) {
  return {
    key: `districts-${theme}`,
    data: districts,
    categorical: true,
    value: (f) => f.properties.cluster,
    alpha: () => (theme === "dark" ? 0.62 : 0.55),
    color: (k) => DISTRICT_RGB[k] ?? [200, 200, 200],
    label: (s) => ({ value: s.feature?.properties.name?.split(":")[0] ?? "District", note: null }),
  };
}
