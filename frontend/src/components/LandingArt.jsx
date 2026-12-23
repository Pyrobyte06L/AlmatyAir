import { useMemo } from "react";
import { pmColor, pmRgb } from "@/lib/colors";

// Рисунки лицевой страницы: хребет Заилийского Алатау, «крышка» инверсии, разрез котловины,
// схемы маршрута, прогноза для места и проверки прогноза, график ошибок. Всё нарисовано кодом.
// Цвета берём из переменных landing.css, поэтому рисунки сами меняются в тёмной теме

const v = (name) => ({ fill: `var(--${name})` });

// Хребет: слева низкие предгорья под текстом, справа высокие пики со снегом.
// Нижний край спрятан в дымке «крышки» (см. .la-lid в landing.css)
const BACK = "0,320 0,250 200,240 420,232 600,210 700,170 780,150 860,96 940,120 1020,62 1100,90 1180,44 1260,84 1340,60 1440,92 1440,320";
const FRONT = "0,320 0,276 180,268 380,262 560,248 660,224 740,196 800,170 870,132 920,150 980,100 1040,124 1100,70 1150,96 1210,58 1270,98 1330,80 1390,112 1440,104 1440,320";
const SNOW = [[870, 132, 18], [980, 100, 22], [1100, 70, 26], [1210, 58, 28], [1330, 80, 22]];

function cap(x, y, s) {
  return [[x, y], [x - 1.1 * s, y + s], [x - 0.5 * s, y + 0.8 * s], [x - 0.1 * s, y + 1.2 * s], [x + 0.45 * s, y + 0.75 * s], [x + s, y + 0.95 * s]]
    .map((p) => p.join(",")).join(" ");
}

export function Ridge() {
  return (
    <svg viewBox="0 0 1440 320" preserveAspectRatio="xMaxYMax slice" aria-hidden="true" className="la-ridge">
      {/* Подножие растворяется в цвете фона, чтобы под дымкой не было видно края рисунка */}
      <defs>
        <linearGradient id="la-back-fade" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0.55" style={{ stopColor: "var(--ridge-back)" }} />
          <stop offset="1" style={{ stopColor: "var(--snow)" }} />
        </linearGradient>
        <linearGradient id="la-front-fade" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0.6" style={{ stopColor: "var(--ridge-front)" }} />
          <stop offset="1" style={{ stopColor: "var(--snow)" }} />
        </linearGradient>
      </defs>
      <polygon points={BACK} fill="url(#la-back-fade)" />
      <polygon points={FRONT} fill="url(#la-front-fade)" />
      {SNOW.map(([x, y, s]) => (
        <polygon key={x} points={cap(x, y, s)} style={v("ridge-snow")} />
      ))}
    </svg>
  );
}

// Разрез котловины с севера на юг: тёплый воздух сверху, холодный воздух с дымом прижат к городу
export function Basin() {
  const ground = "M0,300 L260,296 L330,286 L380,262 L420,230 L455,190 L490,140 L520,112 L545,82 L566,98 L588,60 L612,88 L640,72 L640,360 L0,360 Z";
  const pool = "M0,212 L452,212 L420,230 L380,262 L330,286 L260,296 L0,300 Z";
  const houses = [[150, 12], [166, 20], [184, 9], [198, 26], [216, 14], [232, 22], [250, 10], [266, 18], [284, 12], [300, 8]];
  return (
    <svg viewBox="0 0 640 360" role="img" aria-label="Cross-section of the Almaty basin: in winter a layer of warmer air sits above cold air, and smoke from the city stays trapped below it while the mountain peaks stay clear." className="la-basin">
      <rect width="640" height="360" style={v("snow-deep")} />
      <path d={pool} className="la-basin-smoke" />
      <line x1="0" y1="212" x2="452" y2="212" strokeWidth="2" strokeDasharray="6 6" style={{ stroke: "var(--haze-ink)" }} />
      {houses.map(([x, h]) => (
        <rect key={x} x={x} y={297 - h} width="12" height={h} style={v("ink-soft")} />
      ))}
      <path d={ground} style={v("ridge-front")} />
      <polygon points="545,82 535,94 544,92 552,100 558,93" style={v("ridge-snow")} />
      <polygon points="588,60 576,74 586,71 594,80 600,72" style={v("ridge-snow")} />
      <text x="24" y="170" className="la-basin-label">Warmer air</text>
      <text x="24" y="250" className="la-basin-label">Cold air and smoke</text>
      <text x="300" y="204" className="la-basin-label la-basin-label-lid">the lid</text>
      <text x="470" y="44" className="la-basin-label">Zailiysky Alatau</text>
      <text x="24" y="340" className="la-basin-label la-basin-label-light">North</text>
      <text x="580" y="340" className="la-basin-label la-basin-label-light">South</text>
    </svg>
  );
}

// Детерминированное «поле» для схем. Это иллюстрация, а не прогноз: на странице так и подписано
function demoValue(x, y) {
  const dx = x - 0.55;
  const dy = y - 0.7;
  return Math.max(4, 70 * Math.exp(-(dx * dx + dy * dy) * 5) + 6 * Math.sin(x * 9) * Math.cos(y * 7) + 4);
}

// Плавное поле картинкой: значение считается в каждой точке, цвет — по шкале PM2.5, как на карте
function useFieldImage(width, height, fn) {
  return useMemo(() => {
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    const image = ctx.createImageData(width, height);
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        const [r, g, b] = pmRgb(fn(x / width, y / height));
        image.data.set([r, g, b, 235], (y * width + x) * 4);
      }
    }
    ctx.putImageData(image, 0, 0);
    return canvas.toDataURL("image/png");
  }, [width, height]); // eslint-disable-line react-hooks/exhaustive-deps
}

export function RouteSketch() {
  const field = useFieldImage(160, 94, demoValue);
  const a = [60, 220];
  const b = [420, 220];
  return (
    <svg viewBox="0 0 480 280" role="img" aria-label="Illustration: the shortest route crosses the dirtiest air, a slightly longer route goes around it through cleaner air." className="la-sketch">
      <clipPath id="la-route-clip"><rect width="480" height="280" rx="8" /></clipPath>
      <image href={field} width="480" height="280" preserveAspectRatio="none" clipPath="url(#la-route-clip)" />
      <polyline points={`${a} 240,236 ${b}`} fill="none" strokeWidth="5" strokeDasharray="10 9" strokeLinecap="round" style={{ stroke: "var(--ink)" }} />
      <polyline points={`${a} 70,90 220,52 380,70 ${b}`} fill="none" strokeWidth="11" strokeLinejoin="round" strokeLinecap="round" style={{ stroke: "var(--snow)" }} />
      <polyline points={`${a} 70,90 220,52 380,70 ${b}`} fill="none" strokeWidth="6" strokeLinejoin="round" strokeLinecap="round" className="la-route-draw" style={{ stroke: "var(--glacier)" }} pathLength="1" />
      {/* Точки как на карте сервиса: буква на ножке, место — кружок у основания. A — бирюза, B — тёмная */}
      {[["A", a, "var(--glacier)", "var(--on-glacier)"], ["B", b, "var(--ink)", "var(--snow)"]].map(([name, [x, y], fill, text]) => (
        <g key={name} className="la-sketch-pin">
          <line x1={x} x2={x} y1={y - 4} y2={y - 15} strokeWidth="2.5" style={{ stroke: "var(--snow)" }} />
          <circle cx={x} cy={y} r="5" strokeWidth="2.5" style={{ fill, stroke: "var(--snow)" }} />
          <circle cx={x} cy={y - 29} r="14" strokeWidth="2.5" style={{ fill, stroke: "var(--snow)" }} />
          <text x={x} y={y - 24} textAnchor="middle" className="la-pin" style={{ fill: text }}>{name}</text>
        </g>
      ))}
    </svg>
  );
}

// Прогноз для места: 48 часов столбиками, ночи затенены, ниже две причины словами
export function PlaceSketch() {
  const hours = Array.from({ length: 48 }, (_, h) => {
    const t = (h + 15) % 24; // шкала начинается в 15:00
    const evening = Math.exp(-((t - 21) ** 2) / 10) + Math.exp(-((t + 3) ** 2) / 10);
    return 18 + 62 * evening + 8 * Math.sin(h / 3);
  });
  const x = (h) => 24 + h * 9;
  const y = (val) => 168 - val * 1.5;
  // Ночь с 17:00 до 08:00 местного: часы 2–17 и 26–41 от начала шкалы
  const nights = [[2, 17], [26, 41]];
  return (
    <svg viewBox="0 0 480 260" role="img" aria-label="Illustration: a 48-hour forecast for one place, with dirtier evenings and nights, and two reasons in words." className="la-sketch">
      {nights.map(([a, b]) => (
        <rect key={a} x={x(a)} y="20" width={(b - a) * 9} height="148" className="la-night" />
      ))}
      {hours.map((val, h) => (
        <rect key={h} x={x(h) + 1} y={y(val)} width="7" height={168 - y(val)} rx="1" fill={pmColor(val)} className="la-bar" style={{ animationDelay: `${h * 12}ms` }} />
      ))}
      <line x1="24" x2="456" y1="168" y2="168" strokeWidth="1" style={{ stroke: "var(--rule)" }} />
      <text x="24" y="186" className="la-sketch-label">Now</text>
      <text x="456" y="186" textAnchor="end" className="la-sketch-label">+48 h</text>
      <text x="24" y="222" className="la-sketch-text">Smoke is stuck under a low layer of air</text>
      <text x="456" y="222" textAnchor="end" className="la-sketch-up">+6.2</text>
      <text x="24" y="248" className="la-sketch-text">Wind is carrying the smoke away</text>
      <text x="456" y="248" textAnchor="end" className="la-sketch-down">−3.1</text>
    </svg>
  );
}

export function CheckSketch() {
  const measured = useFieldImage(104, 78, (px, py) => demoValue(px, py) * 1.25);
  // Прогноз сглаживает пики: так модель и ошибается на самом деле (см. вкладку Quality)
  const forecast = useFieldImage(104, 78, (px, py) => 18 + (demoValue(px, py) * 1.25 - 18) * 0.62);
  return (
    <svg viewBox="0 0 480 220" role="img" aria-label="Illustration: the measured map and the forecast for the same hour side by side; the forecast is smoother and misses part of the peak." className="la-sketch">
      <clipPath id="la-check-a"><rect x="16" y="30" width="208" height="156" rx="6" /></clipPath>
      <clipPath id="la-check-b"><rect x="256" y="30" width="208" height="156" rx="6" /></clipPath>
      <image href={measured} x="16" y="30" width="208" height="156" preserveAspectRatio="none" clipPath="url(#la-check-a)" />
      <image href={forecast} x="256" y="30" width="208" height="156" preserveAspectRatio="none" clipPath="url(#la-check-b)" />
      <text x="16" y="20" className="la-sketch-label">Measured</text>
      <text x="256" y="20" className="la-sketch-label">Forecast 6 h earlier</text>
    </svg>
  );
}

// Ошибка прогноза на свежей неделе 13–19.12.2026: «как сейчас» (E0) против нашей модели (E6), MAE в µg/m³
const ERRORS = [
  { horizon: "1 h", persistence: 12.9, model: 10.6 },
  { horizon: "6 h", persistence: 22.1, model: 15.5 },
  { horizon: "24 h", persistence: 25.0, model: 17.1 },
  { horizon: "48 h", persistence: 28.6, model: 17.2 },
];

export function ErrorChart() {
  const top = 30;
  const base = 250;
  const scale = (base - top) / 30;
  return (
    <svg viewBox="0 0 560 300" role="img" aria-label="Bar chart of forecast error on 13 to 19 December 2026. Persistence: 12.9, 22.1, 25.0 and 28.6 micrograms at 1, 6, 24 and 48 hours ahead. AlmatyAir: 10.6, 15.5, 17.1 and 17.2." className="la-chart">
      {[0, 10, 20, 30].map((t) => (
        <g key={t}>
          <line x1="40" x2="560" y1={base - t * scale} y2={base - t * scale} strokeWidth="1" style={{ stroke: "var(--rule)" }} />
          <text x="30" y={base - t * scale + 4} textAnchor="end" className="la-chart-axis">{t}</text>
        </g>
      ))}
      {ERRORS.map((e, i) => {
        const x = 70 + i * 125;
        return (
          <g key={e.horizon}>
            <rect x={x} y={base - e.persistence * scale} width="40" height={e.persistence * scale} className="la-bar" style={{ fill: "var(--chart-base)", animationDelay: `${i * 90}ms` }} />
            <rect x={x + 46} y={base - e.model * scale} width="40" height={e.model * scale} className="la-bar" style={{ fill: "var(--glacier)", animationDelay: `${i * 90 + 45}ms` }} />
            <text x={x + 20} y={base - e.persistence * scale - 8} textAnchor="middle" className="la-chart-value">{e.persistence.toFixed(1)}</text>
            <text x={x + 66} y={base - e.model * scale - 8} textAnchor="middle" className="la-chart-value la-chart-value-strong">{e.model.toFixed(1)}</text>
            <text x={x + 43} y={base + 26} textAnchor="middle" className="la-chart-axis">{e.horizon} ahead</text>
          </g>
        );
      })}
    </svg>
  );
}
