import { useState } from "react";
import { Button } from "@/components/ui/button";
import { CAMS_HORIZONS, CAMS_PERIODS, CAMS_SERIES } from "@/data/cams";

// Блок вкладки Quality: наш прогноз против официального CAMS. Данные статичные, из src/data/cams.js.
// График ошибки по горизонтам: наведение мышью или стрелки ← → показывают все значения на одном горизонте,
// под графиком та же таблица текстом — для экранных дикторов и тех, кто не различает цвета

const W = 328;
const H = 168;
const PAD = { top: 10, right: 12, bottom: 24, left: 28 };
const TICKS = [0, 25, 50];

function ErrorByHorizon({ period, active, onActive }) {
  const max = Math.max(55, ...CAMS_SERIES.flatMap((s) => period.mae[s.id]));
  const x = (i) => PAD.left + (i * (W - PAD.left - PAD.right)) / (CAMS_HORIZONS.length - 1);
  const y = (v) => PAD.top + (H - PAD.top - PAD.bottom) * (1 - v / max);
  const step = (W - PAD.left - PAD.right) / (CAMS_HORIZONS.length - 1);

  function onKeyDown(e) {
    const current = active ?? -1;
    if (e.key === "ArrowRight") onActive(Math.min(CAMS_HORIZONS.length - 1, current + 1));
    else if (e.key === "ArrowLeft") onActive(Math.max(0, current - 1));
    else return;
    e.preventDefault();
  }

  // Ближайший горизонт к курсору: зона попадания — вся полоса вокруг точки, а не сама точка
  function onPointerMove(e) {
    const box = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - box.left) / box.width) * W;
    onActive(Math.min(CAMS_HORIZONS.length - 1, Math.max(0, Math.round((px - PAD.left) / step))));
  }

  const tip = active === null ? null : active;
  const tipLeft = tip === null ? 0 : (x(tip) / W) * 100;

  return (
    <div className="relative">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="w-full rounded-md focus-visible:outline-2 focus-visible:outline-ring"
        role="img"
        tabIndex={0}
        aria-label={`Mean absolute error by forecast horizon, ${period.label}. Use the arrow keys to read values; the same numbers are in the table below.`}
        onKeyDown={onKeyDown}
        onPointerMove={onPointerMove}
        onPointerLeave={() => onActive(null)}
        onBlur={() => onActive(null)}
      >
        {TICKS.map((t) => (
          <g key={t}>
            <line x1={PAD.left} x2={W - PAD.right} y1={y(t)} y2={y(t)} stroke="currentColor" className="text-border" />
            <text x={PAD.left - 6} y={y(t) + 3.5} textAnchor="end" className="fill-muted-foreground font-data text-[10px]">{t}</text>
          </g>
        ))}
        {CAMS_HORIZONS.map((h, i) => (
          <text key={h} x={x(i)} y={H - 6} textAnchor="middle" className="fill-muted-foreground font-data text-[10px]">{h} h</text>
        ))}
        {tip !== null && (
          <line x1={x(tip)} x2={x(tip)} y1={PAD.top} y2={H - PAD.bottom} stroke="currentColor" className="text-muted-foreground" strokeDasharray="2 3" />
        )}
        {/* Серый базовый уровень рисуем первым, наша модель — последней, поверх остальных */}
        {[...CAMS_SERIES].reverse().map((s) => (
          <g key={s.id}>
            <polyline
              points={period.mae[s.id].map((v, i) => `${x(i)},${y(v)}`).join(" ")}
              fill="none"
              stroke={s.color}
              strokeWidth={s.id === "E6" ? 2.5 : 2}
              strokeDasharray={s.dashed ? "4 3" : undefined}
              strokeLinejoin="round"
              strokeLinecap="round"
            />
            {period.mae[s.id].map((v, i) => (
              <circle key={i} cx={x(i)} cy={y(v)} r={tip === i ? 4.5 : 3} fill={s.color} stroke="white" strokeWidth="1.5" />
            ))}
          </g>
        ))}
      </svg>

      {tip !== null && (
        <div
          role="status"
          className="pointer-events-none absolute top-1 z-10 w-48 rounded-md border bg-popover p-2 text-xs shadow-md"
          style={tipLeft > 55 ? { right: `${100 - tipLeft + 3}%` } : { left: `${tipLeft + 3}%` }}
        >
          <p className="mb-1 font-medium">{CAMS_HORIZONS[tip]} h ahead, mean error</p>
          {CAMS_SERIES.map((s) => (
            <p key={s.id} className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-1.5">
                <span aria-hidden="true" className="h-0.5 w-3" style={{ background: s.color }} />
                {s.label}
              </span>
              <span className="font-data">{period.mae[s.id][tip].toFixed(1)}</span>
            </p>
          ))}
        </div>
      )}
    </div>
  );
}

function Legend() {
  return (
    <ul className="flex flex-wrap gap-x-3 gap-y-1 text-xs" aria-label="Lines on the chart">
      {CAMS_SERIES.map((s) => (
        <li key={s.id} className="flex items-center gap-1.5">
          <svg aria-hidden="true" width="16" height="6">
            <line x1="1" x2="15" y1="3" y2="3" stroke={s.color} strokeWidth="2" strokeDasharray={s.dashed ? "4 3" : undefined} strokeLinecap="round" />
          </svg>
          {s.label}
        </li>
      ))}
    </ul>
  );
}

export default function CamsComparison() {
  const [periodId, setPeriodId] = useState("history");
  const [active, setActive] = useState(null);
  const period = CAMS_PERIODS.find((p) => p.id === periodId);
  const day = CAMS_HORIZONS.indexOf(24);
  const ours = period.mae.E6[day];
  const cams = period.mae.CAMS[day];

  return (
    <section aria-labelledby="cams-title" className="space-y-3 border-t pt-5">
      <div>
        <h3 id="cams-title" className="text-base font-semibold">Against the official forecast</h3>
        <p className="text-sm text-muted-foreground">
          CAMS is the global air quality forecast from Copernicus. Its grid cell is about 45 km wide, so the
          whole city gets one value.
        </p>
      </div>

      <div className="grid grid-cols-2 gap-2" role="group" aria-label="Test period">
        {CAMS_PERIODS.map((p) => (
          <Button key={p.id} variant={periodId === p.id ? "secondary" : "outline"} aria-pressed={periodId === p.id}
            className="cursor-pointer" onClick={() => setPeriodId(p.id)}>
            {p.label}
          </Button>
        ))}
      </div>

      <dl className="grid grid-cols-2 gap-2">
        <div className="rounded-lg border bg-card p-2.5">
          <dt className="text-xs text-muted-foreground">AlmatyAir, a day ahead</dt>
          <dd className="font-data text-lg font-medium">{ours.toFixed(1)}<span className="text-xs font-normal text-muted-foreground"> µg/m³</span></dd>
        </div>
        <div className="rounded-lg border bg-card p-2.5">
          <dt className="text-xs text-muted-foreground">CAMS, a day ahead</dt>
          <dd className="font-data text-lg font-medium">{cams.toFixed(1)}<span className="text-xs font-normal text-muted-foreground"> µg/m³</span></dd>
        </div>
      </dl>
      <p className="text-xs text-muted-foreground">
        Mean absolute error at the sensors, lower is better. Ours is {Math.round((1 - ours / cams) * 100)}% smaller.
      </p>

      <Legend />
      <ErrorByHorizon period={period} active={active} onActive={setActive} />

      <p className="text-sm">
        Our model beats CAMS at every horizon from 1 to 48 hours, in both periods. We also tried CAMS as an extra
        input (E7). Trained on the same rows, it cut the day-ahead error by 2.7%, but that model only had data from
        April and never saw a winter. The site keeps E6.
      </p>
      <p className="text-xs text-muted-foreground">
        CAMS never forecast more than 85 µg/m³ for Almaty, so it missed every hour above 100. {period.note}
      </p>

      {/* pr-2: справа у панели полоса прокрутки, без отступа последний столбец под неё уходит */}
      <details className="pr-2 text-xs">
        <summary className="cursor-pointer text-muted-foreground">Show the numbers as a table</summary>
        <table className="mt-2 w-full text-right">
          <caption className="sr-only">Mean absolute error in µg/m³, {period.label}</caption>
          <thead>
            <tr className="text-muted-foreground">
              <th scope="col" className="text-left font-normal">Hours ahead</th>
              {CAMS_SERIES.map((s) => (
                <th key={s.id} scope="col" className="font-normal">{s.id}</th>
              ))}
            </tr>
          </thead>
          <tbody className="font-data">
            {CAMS_HORIZONS.map((h, i) => (
              <tr key={h}>
                <th scope="row" className="text-left font-normal">{h}</th>
                {CAMS_SERIES.map((s) => (
                  <td key={s.id} className={s.id === "E6" ? "font-medium" : ""}>{period.mae[s.id][i].toFixed(1)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-1 text-muted-foreground">
          E6 is the AlmatyAir model, E7 is E6 with CAMS as an input, E0 repeats the last measurement. Source: CAMS Global
          via Open-Meteo; details in docs/forecast-e7.md.
        </p>
      </details>
    </section>
  );
}
