import { pmColor } from "@/lib/colors";

// Рисунки лицевой страницы: хребет Заилийского Алатау, «крышка» инверсии, разрез котловины,
// схемы маршрута и проверки прогноза, график ошибок. Всё нарисовано кодом, без картинок

// Хребет Заилийского Алатау: слева низкие предгорья под текстом, справа высокие пики со снегом.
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
      {/* Подножие растворяется в цвете снега, чтобы под дымкой не было видно края рисунка */}
      <defs>
        <linearGradient id="la-back-fade" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0.55" stopColor="#c3cfd4" />
          <stop offset="1" stopColor="#f3f6f7" />
        </linearGradient>
        <linearGradient id="la-front-fade" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0.6" stopColor="#2b3d48" />
          <stop offset="1" stopColor="#f3f6f7" />
        </linearGradient>
      </defs>
      <polygon points={BACK} fill="url(#la-back-fade)" />
      <polygon points={FRONT} fill="url(#la-front-fade)" />
      {SNOW.map(([x, y, s]) => (
        <polygon key={x} points={cap(x, y, s)} fill="#f3f6f7" />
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
      <rect width="640" height="360" fill="#e6ecee" />
      <path d={pool} fill="#b59766" fillOpacity="0.38" />
      <line x1="0" y1="212" x2="452" y2="212" stroke="#8a7148" strokeWidth="2" strokeDasharray="6 6" />
      {houses.map(([x, h]) => (
        <rect key={x} x={x} y={297 - h} width="12" height={h} fill="#4a5a63" />
      ))}
      <path d={ground} fill="#2b3d48" />
      <polygon points="545,82 535,94 544,92 552,100 558,93" fill="#f3f6f7" />
      <polygon points="588,60 576,74 586,71 594,80 600,72" fill="#f3f6f7" />
      <text x="24" y="170" className="la-basin-label">Warmer air</text>
      <text x="24" y="250" className="la-basin-label">Cold air and smoke</text>
      <text x="300" y="204" className="la-basin-label la-basin-label-lid">the lid</text>
      <text x="470" y="44" className="la-basin-label">Zailiysky Alatau</text>
      <text x="24" y="340" className="la-basin-label la-basin-label-light">North</text>
      <text x="580" y="340" className="la-basin-label la-basin-label-light">South</text>
    </svg>
  );
}

// Детерминированные «данные» для схем. Это иллюстрация, а не прогноз: подписываем на странице
function demoValue(col, row, cols, rows) {
  const dx = (col - cols * 0.55) / cols;
  const dy = (row - rows * 0.7) / rows;
  return Math.max(4, 70 * Math.exp(-(dx * dx + dy * dy) * 5) + ((col * 7 + row * 13) % 9));
}

function Tiles({ cols, rows, size, values, x = 0, y = 0 }) {
  return values.map((v, i) => {
    const col = i % cols;
    const row = Math.floor(i / cols);
    return <rect key={i} x={x + col * size + 1.5} y={y + row * size + 1.5} width={size - 3} height={size - 3} rx="2" fill={pmColor(v)} />;
  });
}

export function RouteSketch() {
  const cols = 12;
  const rows = 7;
  const size = 40;
  const values = Array.from({ length: cols * rows }, (_, i) => demoValue(i % cols, Math.floor(i / cols), cols, rows));
  const a = [60, 220];
  const b = [420, 220];
  return (
    <svg viewBox="0 0 480 280" role="img" aria-label="Illustration: the shortest route crosses the dirtiest tiles, a slightly longer route goes around them through cleaner air." className="la-sketch">
      <Tiles cols={cols} rows={rows} size={size} values={values} />
      <polyline points={`${a} 240,236 ${b}`} fill="none" stroke="#14232d" strokeWidth="5" strokeDasharray="10 9" strokeLinecap="round" />
      <polyline points={`${a} 70,90 220,52 380,70 ${b}`} fill="none" stroke="#ffffff" strokeWidth="11" strokeLinejoin="round" strokeLinecap="round" />
      <polyline points={`${a} 70,90 220,52 380,70 ${b}`} fill="none" stroke="#0e7c8c" strokeWidth="6" strokeLinejoin="round" strokeLinecap="round" />
      {[["A", a], ["B", b]].map(([name, [x, y]]) => (
        <g key={name}>
          <circle cx={x} cy={y} r="15" fill="#14232d" stroke="#ffffff" strokeWidth="3" />
          <text x={x} y={y + 5} textAnchor="middle" className="la-pin">{name}</text>
        </g>
      ))}
    </svg>
  );
}

export function CheckSketch() {
  const cols = 8;
  const rows = 6;
  const size = 26;
  const observed = Array.from({ length: cols * rows }, (_, i) => demoValue(i % cols, Math.floor(i / cols), cols, rows) * 1.25);
  // Прогноз сглаживает пики: так модель и ошибается на самом деле (см. вкладку Quality)
  const forecast = observed.map((v) => 18 + (v - 18) * 0.62);
  return (
    <svg viewBox="0 0 480 220" role="img" aria-label="Illustration: the measured map and the forecast for the same hour side by side; the forecast is smoother and misses part of the peak." className="la-sketch">
      <Tiles cols={cols} rows={rows} size={size} values={observed} x={16} y={30} />
      <Tiles cols={cols} rows={rows} size={size} values={forecast} x={256} y={30} />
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
      {[0, 10, 20, 30].map((v) => (
        <g key={v}>
          <line x1="40" x2="560" y1={base - v * scale} y2={base - v * scale} stroke="#cfd8dc" strokeWidth="1" />
          <text x="30" y={base - v * scale + 4} textAnchor="end" className="la-chart-axis">{v}</text>
        </g>
      ))}
      {ERRORS.map((e, i) => {
        const x = 70 + i * 125;
        return (
          <g key={e.horizon}>
            <rect x={x} y={base - e.persistence * scale} width="40" height={e.persistence * scale} fill="#9fb0b8" />
            <rect x={x + 46} y={base - e.model * scale} width="40" height={e.model * scale} fill="#0e7c8c" />
            <text x={x + 20} y={base - e.persistence * scale - 8} textAnchor="middle" className="la-chart-value">{e.persistence.toFixed(1)}</text>
            <text x={x + 66} y={base - e.model * scale - 8} textAnchor="middle" className="la-chart-value la-chart-value-strong">{e.model.toFixed(1)}</text>
            <text x={x + 43} y={base + 26} textAnchor="middle" className="la-chart-axis">{e.horizon} ahead</text>
          </g>
        );
      })}
    </svg>
  );
}
