// В данных время в UTC, показываем по Алматы
export function formatHour(iso) {
  return new Date(iso).toLocaleString("en-GB", {
    timeZone: "Asia/Almaty", weekday: "short", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit",
  });
}

// Только время (для «прибытия» в вариантах лучшего времени)
export function formatTime(iso) {
  return new Date(iso).toLocaleTimeString("en-GB", { timeZone: "Asia/Almaty", hour: "2-digit", minute: "2-digit" });
}

// Непрошедшие минуты внутри доступных часов выпуска.
export function availableTimes(health) {
  const minute = 60000;
  const hour = 60 * minute;
  const earliest = Math.ceil(Math.max(Date.now(), Date.parse(health.earliest_start) || 0) / minute) * minute;
  const hours = health.departure_hours.map(Date.parse).filter(t => t + hour > earliest);
  const first = Math.max(earliest, hours[0]);
  return { hours, first, valid: t => t >= first && hours.includes(Math.floor(t / hour) * hour) };
}
