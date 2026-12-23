// Сравнение с официальным прогнозом CAMS (эксперимент E7, Денис, PR #7).
// Числа взяты из reports/figures/e7/scores.csv, подробности — docs/forecast-e7.md.
// MAE в µg/m³ по станциям на горизонтах 1–48 ч. Час 0 не показываем: на сайте он берётся из замера (E0).
// Данные статичные: эксперимент разовый, updater их не пересчитывает.

export const CAMS_HORIZONS = [1, 3, 6, 12, 24, 48];

// Порядок серий фиксирован: цвет закреплён за моделью, а не за местом в списке
export const CAMS_SERIES = [
  { id: "E6", label: "AlmatyAir (E6)", color: "#008b9e" },
  { id: "CAMS", label: "CAMS", color: "#e76624" },
  { id: "E7", label: "E6 with CAMS (E7)", color: "#6a4ce2" },
  // Базовый уровень «как сейчас» — фон для сравнения, поэтому серый пунктир
  { id: "E0", label: "Last value", color: "#9aa5ab", dashed: true },
];

export const CAMS_PERIODS = [
  {
    id: "history",
    label: "1 Oct – 12 Dec",
    note: "1,695 forecast starts, about 234,000 station forecasts per horizon. The period was used for testing before; nothing was tuned on these results.",
    mae: {
      E6: [13.4, 17.2, 19.9, 22.0, 22.4, 23.7],
      CAMS: [28.8, 28.8, 28.8, 28.9, 29.3, 30.0],
      E7: [20.1, 23.3, 25.9, 26.9, 27.1, 28.0],
      E0: [14.8, 22.7, 30.4, 35.6, 28.7, 32.4],
    },
  },
  {
    id: "fresh",
    label: "13–22 Dec",
    note: "128 forecast starts over six days, about 17,700 station forecasts per horizon. A short window, so read it as a check, not a verdict.",
    mae: {
      E6: [19.5, 25.4, 29.9, 30.7, 33.6, 23.1],
      CAMS: [41.6, 41.5, 42.0, 43.9, 42.8, 28.9],
      E7: [30.2, 33.7, 36.4, 38.2, 40.5, 29.6],
      E0: [19.6, 29.3, 38.5, 42.6, 50.8, 47.8],
    },
  },
];
