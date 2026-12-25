import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { nightSpans } from "@/lib/sun";

// Шкала 48 часов под картой: какой час показывает карта. Ночь (от заката до восхода в Алматы) затенена —
// смог копится вечером и ночью, по полосам это видно сразу. Перетаскивание, клик или стрелки ← → меняют час

const HOUR = 3600000;
const TZ = "Asia/Almaty";
const dayLabel = (ms) => new Date(ms).toLocaleDateString("en-GB", { timeZone: TZ, weekday: "short", day: "numeric", month: "short" });
const timeLabel = (ms) => new Date(ms).toLocaleTimeString("en-GB", { timeZone: TZ, hour: "2-digit", minute: "2-digit" });
const shortDay = (ms) => new Date(ms).toLocaleDateString("en-GB", { timeZone: TZ, weekday: "short", day: "numeric" });

// Местная полночь и полдень внутри окна: в Алматы круглый год UTC+5
function marks(from, to) {
  const out = [];
  const first = Math.ceil((from + 5 * HOUR) / (12 * HOUR)) * 12 * HOUR - 5 * HOUR;
  for (let t = first; t <= to; t += 12 * HOUR) {
    out.push({ t, midnight: new Date(t + 5 * HOUR).getUTCHours() === 0 });
  }
  return out;
}

export default function HourStrip({ hours, hour, onHourChange, compact = false }) {
  const track = useRef(null);
  const times = useMemo(() => hours.map((h) => Date.parse(h)), [hours]);
  const from = times[0];
  const to = times[times.length - 1];
  const span = Math.max(to - from, HOUR);
  const at = (t) => `${((t - from) / span) * 100}%`;
  const nights = useMemo(() => nightSpans(from, to), [from, to]);
  const ticks = useMemo(() => marks(from, to), [from, to]);

  const index = Math.max(0, hours.indexOf(hour));
  const last = hours.length - 1;
  const go = (i) => onHourChange(hours[Math.min(Math.max(i, 0), last)]);
  const now = times[index];
  const [clock, setClock] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setClock(Date.now()), 30000);
    return () => clearInterval(timer);
  }, []);
  const minutes = Math.ceil((now - clock) / 60000);
  const delay = [minutes >= 60 && `${Math.floor(minutes / 60)} h`, minutes % 60 && `${minutes % 60} min`]
    .filter(Boolean).join(" ");
  const relative = minutes > 0 ? `in ${delay}` : now + HOUR > clock ? "now" : "past";

  function fromPointer(e) {
    const box = track.current.getBoundingClientRect();
    go(Math.round(((e.clientX - box.left) / box.width) * last));
  }

  function onKeyDown(e) {
    const step = { ArrowRight: 1, ArrowLeft: -1, ArrowUp: 1, ArrowDown: -1, PageUp: 6, PageDown: -6 }[e.key];
    if (step) go(index + step);
    else if (e.key === "Home") go(0);
    else if (e.key === "End") go(last);
    else return;
    e.preventDefault();
  }

  const readout = (
    <div className="min-w-0 shrink-0">
      <p className="text-xs text-muted-foreground">{dayLabel(now)}</p>
      <p className="flex items-baseline gap-2">
        <span className="font-data text-xl leading-tight">{timeLabel(now)}</span>
        <span className="text-xs text-muted-foreground">{relative}</span>
      </p>
    </div>
  );

  const arrows = (
    <div className="flex shrink-0 gap-1">
      <Button variant="outline" size="icon" aria-label="Previous hour" disabled={index <= 0} onClick={() => go(index - 1)}>
        <ChevronLeft />
      </Button>
      <Button variant="outline" size="icon" aria-label="Next hour" disabled={index >= last} onClick={() => go(index + 1)}>
        <ChevronRight />
      </Button>
    </div>
  );

  const slider = (
    <div className="min-w-0 flex-1 pt-1">
      <div
        ref={track}
        role="slider"
        tabIndex={0}
        aria-label="Forecast hour, Almaty time"
        aria-valuemin={0}
        aria-valuemax={last}
        aria-valuenow={index}
        aria-valuetext={`${dayLabel(now)}, ${timeLabel(now)}`}
        onKeyDown={onKeyDown}
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId);
          fromPointer(e);
        }}
        onPointerMove={(e) => e.buttons === 1 && fromPointer(e)}
        className="hour-track relative h-7 cursor-pointer touch-none rounded-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
      >
        {nights.map(([a, b]) => (
          <div key={a} className="hour-night absolute inset-y-0" style={{ left: at(a), width: `${((b - a) / span) * 100}%` }} />
        ))}
        {/* Риски каждого часа: длиннее у полуночи и полудня */}
        {times.map((t) => (
          <span key={t} className="hour-tick absolute bottom-0 w-px" style={{ left: at(t) }} />
        ))}
        {ticks.map(({ t, midnight }) => (
          <span key={t} className={`absolute bottom-0 w-px ${midnight ? "h-full bg-foreground/45" : "h-3 bg-foreground/30"}`} style={{ left: at(t) }} />
        ))}
        <span className="hour-handle absolute -inset-y-1 w-[3px] -translate-x-1/2 rounded-full" style={{ left: at(now) }} />
      </div>
      <div className="relative mt-1 h-4 text-[11px] text-muted-foreground">
        {/* У самых краёв подпись не помещается — её пропускаем */}
        {ticks.filter(({ t }) => (t - from) / span > 0.05 && (t - from) / span < 0.95).map(({ t, midnight }) => (
          <span key={t} className="font-data absolute -translate-x-1/2 whitespace-nowrap" style={{ left: at(t) }}>
            {midnight ? shortDay(t) : "12:00"}
          </span>
        ))}
      </div>
    </div>
  );

  if (compact) {
    return (
      <section aria-label="Map hour" className="space-y-2">
        <div className="flex items-end justify-between gap-3">
          {readout}
          {arrows}
        </div>
        {slider}
      </section>
    );
  }

  return (
    <section aria-label="Map hour" className="hour-strip flex items-center gap-5 px-4 py-2.5">
      {readout}
      {slider}
      {arrows}
      <p className="flex shrink-0 items-center gap-1.5 text-xs text-muted-foreground">
        <span aria-hidden="true" className="hour-night inline-block h-3 w-4 rounded-[2px]" />
        Night
      </p>
    </section>
  );
}
