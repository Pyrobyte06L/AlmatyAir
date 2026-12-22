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