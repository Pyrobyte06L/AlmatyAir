// Все запросы к бэкенду в одном месте: компоненты не знают адресов эндпоинтов.
// Эндпоинт, которого ещё нет на бэкенде, отвечает 404 «Not Found» — тогда возвращаем null,
// и компонент показывает заглушку. Когда эндпоинт появится, фронт начнёт показывать данные без правок.
async function request(path, options = {}) {
  const response = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  const body = await response.json().catch(() => ({}));
  if (response.status === 404 && body.detail === "Not Found") return null;
  if (!response.ok) {
    // У ошибок проверки FastAPI detail — список, у остальных — строка
    const text = typeof body.detail === "string" ? body.detail : "Invalid request. Check the route settings.";
    const error = new Error(text);
    error.status = response.status; // 409 — пока считали, вышел новый выпуск прогноза
    throw error;
  }
  return body;
}

const post = (path, payload) => request(path, { method: "POST", body: JSON.stringify(payload) });

export const api = {
  health: () => request("/health"),
  map: (timeUtc) => request(`/map?time_utc=${encodeURIComponent(timeUtc)}`),
  route: (payload) => post("/route", payload),
  compare: (payload) => post("/route/compare", payload),
  loop: (payload) => post("/route/loop", payload),
  bestTime: (payload) => post("/route/best-time", payload),
  evaluationRange: () => request("/evaluation/range"),
  evaluationCells: (target, horizon) => 
    request(`/evaluation/cells?target=${encodeURIComponent(target)}&horizon=${horizon}`),
};