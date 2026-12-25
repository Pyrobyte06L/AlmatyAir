import { useMemo } from "react";
import { nightSpans } from "@/lib/sun";

// Выбор без выпадающих списков: варианты видны сразу и нажимаются одним касанием.
// Segmented — несколько вариантов в ряд; HourGrid — сетка часов; HourPicker — день и час выхода;
// MinutePicker — минуты шагом 15 и «сейчас». Ночные часы затенены, как на шкале под картой

const TZ = "Asia/Almaty";
const HOUR = 3600000;
const dayKey = (ms) => new Date(ms).toLocaleDateString("en-CA", { timeZone: TZ });
const hourLabel = (ms) => new Date(ms).toLocaleTimeString("en-GB", { timeZone: TZ, hour: "2-digit", minute: "2-digit" });
const dayLabel = (ms) => new Date(ms).toLocaleDateString("en-GB", { timeZone: TZ, weekday: "short", day: "numeric" });

const cell =
  "flex cursor-pointer items-center justify-center rounded-md border text-sm transition-colors duration-150 " +
  "focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring " +
  "disabled:cursor-not-allowed disabled:opacity-35 disabled:line-through";
const idle = "border-border bg-card text-foreground hover:border-primary/60";
const chosen = "border-primary bg-primary text-primary-foreground";

// Стрелки двигают выбор внутри группы, как у радиокнопок
function arrowNav(e, values, value, onChange, columns = values.length) {
  const step = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: columns, ArrowUp: -columns }[e.key];
  if (!step) return;
  e.preventDefault();
  let i = values.findIndex((v) => v.id === value);
  for (let k = 0; k < values.length; k++) {
    i = Math.min(values.length - 1, Math.max(0, i + step));
    if (!values[i].disabled) break;
  }
  if (values[i] && !values[i].disabled) {
    onChange(values[i].id);
    e.currentTarget.querySelector(`[data-id="${CSS.escape(String(values[i].id))}"]`)?.focus();
  }
}

export function Segmented({ label, options, value, onChange, columns }) {
  const cols = columns ?? options.length;
  return (
    <div className="space-y-1.5">
      {label && <p className="text-sm font-medium">{label}</p>}
      <div role="radiogroup" aria-label={label} className="grid gap-1 rounded-md border bg-muted p-1"
        style={{ gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` }}
        onKeyDown={(e) => arrowNav(e, options, value, onChange, cols)}>
        {options.map((o) => {
          const on = o.id === value;
          return (
            <button key={o.id} type="button" role="radio" aria-checked={on} data-id={o.id} disabled={o.disabled}
              tabIndex={on ? 0 : -1} title={o.title} onClick={() => onChange(o.id)}
              className={`h-8 cursor-pointer rounded-[5px] px-2 text-sm transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-40 ${
                on ? "bg-card font-medium text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground"}`}>
              {o.label}
            </button>
          );
        })}
      </div>
    </div>
  );
}

// items: [{ id, label, disabled, night, title }]
export function HourGrid({ label, items, value, onChange, columns = 6 }) {
  return (
    <div role="radiogroup" aria-label={label} className="grid gap-1"
      style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}
      onKeyDown={(e) => arrowNav(e, items, value, onChange, columns)}>
      {items.map((it) => {
        const on = it.id === value;
        return (
          <button key={it.id} type="button" role="radio" aria-checked={on} data-id={it.id} disabled={it.disabled}
            tabIndex={on ? 0 : -1} title={it.title} onClick={() => onChange(it.id)}
            className={`${cell} font-data h-8 ${on ? chosen : idle}`}
            style={!on && it.night ? { background: "var(--night)" } : undefined}>
            {it.label}
          </button>
        );
      })}
    </div>
  );
}

// Час выхода: сначала день, потом час этого дня. hours — ISO-строки начала часа (UTC)
export function HourPicker({ hours, value, onChange }) {
  const times = useMemo(() => hours.map((h) => Date.parse(h)), [hours]);
  const nights = useMemo(() => (times.length ? nightSpans(times[0], times[times.length - 1] + HOUR) : []), [times]);
  const isNight = (t) => nights.some(([a, b]) => t + HOUR / 2 >= a && t + HOUR / 2 < b);

  const today = dayKey(Date.now());
  const tomorrow = dayKey(Date.now() + 24 * HOUR);
  const days = [...new Set(times.map(dayKey))];
  const current = value ? dayKey(Date.parse(value)) : days[0];
  const named = (key, ms) => (key === today ? "Today" : key === tomorrow ? "Tomorrow" : dayLabel(ms));

  const dayOptions = days.map((key) => ({ id: key, label: named(key, times.find((t) => dayKey(t) === key)) }));
  const items = hours
    .map((h, i) => ({ id: h, t: times[i] }))
    .filter((h) => dayKey(h.t) === current)
    .map((h) => ({ id: h.id, label: hourLabel(h.t), night: isNight(h.t), title: isNight(h.t) ? "Night: smog usually builds up" : undefined }));

  // Новый день — первый доступный час этого дня
  const pickDay = (key) => onChange(hours[times.findIndex((t) => dayKey(t) === key)]);

  return (
    <div className="space-y-2">
      {days.length > 1 && <Segmented label="Day" options={dayOptions} value={current} onChange={pickDay} />}
      <div className="space-y-1.5">
        <p className="flex items-center justify-between text-sm font-medium">
          Hour, Almaty time
          <span className="flex items-center gap-1.5 text-xs font-normal text-muted-foreground">
            <span aria-hidden="true" className="inline-block h-3 w-4 rounded-[3px] border" style={{ background: "var(--night)" }} />
            Night
          </span>
        </p>
        <HourGrid label="Hour, Almaty time" items={items} value={value} onChange={onChange} />
      </div>
    </div>
  );
}

// Минуты: 00, 15, 30, 45; в текущем часе прошедшие минуты недоступны, зато есть «Now»
export function MinutePicker({ value, min = 0, onChange }) {
  const options = [0, 15, 30, 45].map((m) => ({ id: m, label: `:${String(m).padStart(2, "0")}`, disabled: m < min }));
  if (min > 0 && min % 15 !== 0) options.unshift({ id: min, label: "Now", title: `In ${min} minutes from the start of the hour` });
  return <Segmented label="Minute" options={options} value={value} onChange={onChange} />;
}
