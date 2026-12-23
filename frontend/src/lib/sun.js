// Восход и закат в Алматы: для полос ночи на шкале часов. В Алматы смог копится вечером и ночью,
// поэтому ночь на шкале помогает читать прогноз. Формула NOAA, точность около минуты — для полос хватает

const LAT = 43.238;
const LON = 76.889;
const DAY = 86400000;
const rad = (d) => (d * Math.PI) / 180;

// Восход и закат (мс UTC) для суток, в которые попадает момент ms (как в библиотеке SunCalc)
function sunTimes(ms) {
  const J2000 = 2451545;
  const J0 = 0.0009;
  const lw = rad(-LON);
  const phi = rad(LAT);
  const e = rad(23.4397);
  const d = ms / DAY - 0.5 + 2440588 - J2000;
  const n = Math.round(d - J0 - lw / (2 * Math.PI));
  const ds = J0 + lw / (2 * Math.PI) + n;
  const M = rad(357.5291 + 0.98560028 * ds);
  const C = rad(1.9148 * Math.sin(M) + 0.02 * Math.sin(2 * M) + 0.0003 * Math.sin(3 * M));
  const L = M + C + rad(102.9372) + Math.PI;
  const dec = Math.asin(Math.sin(e) * Math.sin(L));
  const noon = J2000 + ds + 0.0053 * Math.sin(M) - 0.0069 * Math.sin(2 * L);
  const w = Math.acos((Math.sin(rad(-0.833)) - Math.sin(phi) * Math.sin(dec)) / (Math.cos(phi) * Math.cos(dec)));
  const set = J2000 + J0 + (w + lw) / (2 * Math.PI) + n + 0.0053 * Math.sin(M) - 0.0069 * Math.sin(2 * L);
  const rise = noon - (set - noon);
  const toMs = (j) => (j + 0.5 - 2440588) * DAY;
  return { rise: toMs(rise), set: toMs(set) };
}

// Отрезки ночи [начало, конец] в мс UTC, пересекающие окно [from, to]
export function nightSpans(from, to) {
  const spans = [];
  for (let d = from - DAY; d <= to + DAY; d += DAY) {
    const today = sunTimes(d);
    const tomorrow = sunTimes(d + DAY);
    const start = Math.max(today.set, from);
    const end = Math.min(tomorrow.rise, to);
    if (end > start && !spans.some(([a]) => Math.abs(a - start) < 3600000)) spans.push([start, end]);
  }
  return spans;
}
