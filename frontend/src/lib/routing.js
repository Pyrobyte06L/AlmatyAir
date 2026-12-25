// Профили движения и скорость по умолчанию, км/ч (как SPEED_KMH в src/map_routing/routing.py)
export const PROFILES = [
  { id: "walk", label: "Walk", speed: 4.5 },
  { id: "run", label: "Run", speed: 10 },
  { id: "bike", label: "Bike", speed: 15 },
];

export const formatKm = (metres) => `${(metres / 1000).toFixed(2)} km`;

export function formatDuration(seconds) {
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.round(seconds / 60);
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

// Линии маршрутов: лавандовый цвет интерфейса и тёмно-серый — их нет на шкале PM2.5, поэтому не теряются на сетке
export const ROUTE_STYLES = {
  recommended: { color: "#6350b6", weight: 6, opacity: 0.95 },
  shortest: { color: "#334155", weight: 5, opacity: 0.9, dashArray: "8 8" },
  // кратчайший маршрут, который не попал в заданную длину: только для сравнения
  outside: { color: "#94a3b8", weight: 5, opacity: 0.9, dashArray: "2 8" },
};