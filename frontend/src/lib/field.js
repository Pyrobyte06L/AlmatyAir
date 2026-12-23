// Плавное поле PM2.5 вместо квадратов 500 м.
//
// Сервер отдаёт сетку ячеек (GeoJSON-квадраты в UTM 43N). Здесь мы:
//   1. восстанавливаем номер строки и столбца каждой ячейки по её углам (сетка повёрнута к меридианам на ~1,3°);
//   2. для каждого пикселя картинки находим дробное место в сетке и смешиваем значения четырёх соседних ячеек
//      (билинейно). Смешиваем именно значения, а цвет берём уже после: так между 20 и 60 µg/m³ будет цвет 40,
//      а не грязная смесь зелёного с красным;
//   3. прозрачность тоже смешивается: у края сетки и рядом с ячейками без данных поле плавно растворяется.
// Картинка строится в проекции Меркатора, поэтому Leaflet растягивает её без искажений (L.imageOverlay).

const R = 6378137; // радиус Земли в веб-Меркаторе, м
// По умолчанию (карта сервиса): пикселей картинки на ячейку 500 м и размытие в долях ячейки.
// Браузер сам сглаживает картинку при увеличении карты. Размытие убирает «ромбики» интерполяции
const PX_PER_CELL = 8;
const BLUR_CELLS = 0.7;
const smoothstep = (a, b, x) => {
  const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return t * t * (3 - 2 * t);
};

const mercY = (lat) => R * Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360));
const latFromY = (y) => (360 / Math.PI) * Math.atan(Math.exp(y / R)) - 90;

// layer: { data (GeoJSON), value(feature) → число или null, alpha(feature) → 0..1,
//          color(value) → [r, g, b], categorical: true — не смешивать значения, брать ближайшую ячейку }
export function buildGrid(data) {
  const features = data.features.filter((f) => f.geometry?.type === "Polygon");
  if (!features.length) return null;
  const rings = features.map((f) => f.geometry.coordinates[0]);

  // Локальная плоская система в метрах вокруг центра города: на 30 км ошибка меньше 30 м
  let lon0 = 0;
  let lat0 = 0;
  for (const r of rings) {
    lon0 += (r[0][0] + r[2][0]) / 2;
    lat0 += (r[0][1] + r[2][1]) / 2;
  }
  lon0 /= rings.length;
  lat0 /= rings.length;
  const kx = (Math.cos((lat0 * Math.PI) / 180) * Math.PI * 6371008.8) / 180;
  const ky = (Math.PI * 6371008.8) / 180;
  const local = (lon, lat) => [(lon - lon0) * kx, (lat - lat0) * ky];

  // Оси сетки берём из первого квадрата: угол 0 → 1 — вдоль строки, 0 → 3 — вдоль столбца
  const [p0, p1, p3] = [rings[0][0], rings[0][1], rings[0][3]].map(([lon, lat]) => local(lon, lat));
  const size = Math.hypot(p1[0] - p0[0], p1[1] - p0[1]);
  const ex = [(p1[0] - p0[0]) / size, (p1[1] - p0[1]) / size];
  const ey = [(p3[0] - p0[0]) / size, (p3[1] - p0[1]) / size];
  const center = (r) => local((r[0][0] + r[2][0]) / 2, (r[0][1] + r[2][1]) / 2);
  const origin = center(rings[0]);
  const toGrid = (x, y) => {
    const dx = x - origin[0];
    const dy = y - origin[1];
    return [(dx * ex[0] + dy * ex[1]) / size, (dx * ey[0] + dy * ey[1]) / size];
  };

  const ij = rings.map((r) => toGrid(...center(r)).map(Math.round));
  const iMin = Math.min(...ij.map((p) => p[0]));
  const jMin = Math.min(...ij.map((p) => p[1]));
  const width = Math.max(...ij.map((p) => p[0])) - iMin + 1;
  const height = Math.max(...ij.map((p) => p[1])) - jMin + 1;
  const index = new Int32Array(width * height).fill(-1);
  ij.forEach(([i, j], k) => {
    index[(j - jMin) * width + (i - iMin)] = k;
  });

  // Границы картинки: все углы ячеек плюс одна ячейка запаса, чтобы край поля успел раствориться
  let west = Infinity, east = -Infinity, south = Infinity, north = -Infinity;
  for (const r of rings) {
    for (const [lon, lat] of r) {
      west = Math.min(west, lon); east = Math.max(east, lon);
      south = Math.min(south, lat); north = Math.max(north, lat);
    }
  }
  const padLon = (size / kx) * 1.0;
  const padLat = (size / ky) * 1.0;
  const bounds = [[south - padLat, west - padLon], [north + padLat, east + padLon]];

  // Дробное место точки (lat, lon) в сетке: столбец fi и строка fj от угла массива
  const locate = (lat, lon) => {
    const [gi, gj] = toGrid(...local(lon, lat));
    return [gi - iMin, gj - jMin];
  };
  return { features, rings, index, width, height, bounds, locate, size, kx, ky };
}

// Значения и прозрачность каждой ячейки для конкретного слоя
function cellArrays(grid, layer) {
  const n = grid.width * grid.height;
  const value = new Float32Array(n).fill(NaN);
  const alpha = new Float32Array(n);
  for (let k = 0; k < n; k++) {
    const f = grid.index[k];
    if (f < 0) continue;
    const feature = grid.features[f];
    const v = layer.value(feature);
    if (v === null || v === undefined || !Number.isFinite(v)) continue;
    value[k] = v;
    alpha[k] = layer.alpha(feature);
  }
  return { value, alpha };
}

// Одиночные ячейки сетки без оценки внутри города (рядом нет датчиков именно в этот час) заполняем
// средним соседей. Без этого при чётком крае на месте такой ячейки была бы «дырка»
function fillHoles(grid, arrays) {
  const { width, height, index } = grid;
  const { value, alpha } = arrays;
  const filled = [];
  for (let j = 0; j < height; j++) {
    for (let i = 0; i < width; i++) {
      const k = j * width + i;
      if (index[k] < 0 || alpha[k] > 0) continue;
      let n = 0;
      let sum = 0;
      let minAlpha = 1;
      for (let dj = -1; dj <= 1; dj++) {
        for (let di = -1; di <= 1; di++) {
          const ii = i + di;
          const jj = j + dj;
          if ((di || dj) && ii >= 0 && jj >= 0 && ii < width && jj < height && alpha[jj * width + ii] > 0) {
            n += 1;
            sum += value[jj * width + ii];
            minAlpha = Math.min(minAlpha, alpha[jj * width + ii]);
          }
        }
      }
      if (n >= 5) filled.push([k, sum / n, minAlpha]);
    }
  }
  for (const [k, v, a] of filled) {
    value[k] = v;
    alpha[k] = a;
  }
}

// Значение в дробной точке сетки: смешиваем четыре соседние ячейки с весами по расстоянию.
// Для чисел смешиваем значения (цвет потом по шкале), для категорий — сразу цвета, чтобы граница
// между типами районов была плавной полосой, а не лесенкой. Возвращает { value, rgb, alpha, cell } или null
function sampleAt(grid, arrays, fi, fj, layer) {
  const { width, height } = grid;
  const i0 = Math.floor(fi);
  const j0 = Math.floor(fj);
  const tx = fi - i0;
  const ty = fj - j0;
  let a = 0;
  let va = 0;
  let presence = 0; // доля соседей с данными: у края сетки падает от 1 до 0
  let r = 0;
  let g = 0;
  let b = 0;
  for (let dj = 0; dj <= 1; dj++) {
    const j = j0 + dj;
    if (j < 0 || j >= height) continue;
    for (let di = 0; di <= 1; di++) {
      const i = i0 + di;
      if (i < 0 || i >= width) continue;
      const k = j * width + i;
      const al = arrays.alpha[k];
      if (!(al > 0)) continue;
      const w0 = (di ? tx : 1 - tx) * (dj ? ty : 1 - ty);
      const w = w0 * al;
      presence += w0;
      a += w;
      va += w * arrays.value[k];
      if (layer.categorical) {
        const c = layer.color(arrays.value[k]);
        r += w * c[0];
        g += w * c[1];
        b += w * c[2];
      }
    }
  }
  if (a <= 0.001) return null;
  const ci = Math.min(width - 1, Math.max(0, Math.round(fi)));
  const cj = Math.min(height - 1, Math.max(0, Math.round(fj)));
  const cell = grid.index[cj * width + ci];
  // Для категорий значение — категория ближайшей ячейки (для подписи под курсором)
  const value = layer.categorical ? arrays.value[cj * width + ci] : va / a;
  const rgb = layer.categorical ? [r / a, g / a, b / a] : null;
  return { value, rgb, alpha: a, presence, cell };
}

// Маска «здесь город» для чёткого края: 1 в ячейках с данными, 0 вне их, сглаженная фильтром 1-2-1
// по строкам и столбцам. Её контур — плавная линия, а не лесенка из квадратов 500 м
function edgeMask(grid, arrays) {
  const { width, height } = grid;
  const raw = new Float32Array(width * height);
  for (let k = 0; k < raw.length; k++) raw[k] = arrays.alpha[k] > 0 ? 1 : 0;
  const pass = (src, dx, dy) => {
    const out = new Float32Array(src.length);
    for (let j = 0; j < height; j++) {
      for (let i = 0; i < width; i++) {
        let sum = 2 * src[j * width + i];
        let w = 2;
        for (const s of [-1, 1]) {
          const ii = i + s * dx;
          const jj = j + s * dy;
          w += 1;
          if (ii >= 0 && jj >= 0 && ii < width && jj < height) sum += src[jj * width + ii];
        }
        out[j * width + i] = sum / w;
      }
    }
    return out;
  };
  const mask = pass(pass(raw, 1, 0), 0, 1);
  // Надёжность (прозрачность) тоже сглаживаем, иначе граница «мало датчиков» видна лесенкой
  const weighted = pass(pass(arrays.alpha, 1, 0), 0, 1);
  for (let k = 0; k < raw.length; k++) {
    if (raw[k] > 0 && mask[k] > 0) arrays.alpha[k] = weighted[k] / mask[k];
  }
  return mask;
}

function bilinear(grid, arr, fi, fj) {
  const { width, height } = grid;
  const i0 = Math.floor(fi);
  const j0 = Math.floor(fj);
  const tx = fi - i0;
  const ty = fj - j0;
  let v = 0;
  for (let dj = 0; dj <= 1; dj++) {
    for (let di = 0; di <= 1; di++) {
      const i = i0 + di;
      const j = j0 + dj;
      if (i < 0 || j < 0 || i >= width || j >= height) continue;
      v += (di ? tx : 1 - tx) * (dj ? ty : 1 - ty) * arr[j * width + i];
    }
  }
  return v;
}

// Картинка слоя: { url, bounds, width, height } для L.imageOverlay и sample(lat, lon) для подсказки под курсором.
// options: pxPerCell и blurCells — чёткость картинки; crispEdge — чёткий край города вместо растворения
// (для лицевой страницы, где поле висит без подложки и мягкий край выглядит мыльным)
export function rasterize(grid, layer, options = {}) {
  const pxPerCell = options.pxPerCell ?? PX_PER_CELL;
  const blurCells = options.blurCells ?? BLUR_CELLS;
  const arrays = cellArrays(grid, layer);
  if (options.crispEdge && !layer.categorical) fillHoles(grid, arrays);
  const mask = options.crispEdge ? edgeMask(grid, arrays) : null;
  const [[south, west], [north, east]] = grid.bounds;
  const cellsWide = (east - west) * grid.kx / grid.size;
  const cellsHigh = (north - south) * grid.ky / grid.size;
  const w = Math.max(2, Math.round(cellsWide * pxPerCell));
  const h = Math.max(2, Math.round(cellsHigh * pxPerCell));
  const yTop = mercY(north);
  const yBottom = mercY(south);

  const raw = document.createElement("canvas");
  raw.width = w;
  raw.height = h;
  const ctx = raw.getContext("2d");
  const image = ctx.createImageData(w, h);
  const px = image.data;
  const cache = new Map();
  // Цвет по шкале считаем один раз на каждые 0,25 µg/m³
  const colorOf = (v) => {
    const key = Math.round(v * 4);
    let c = cache.get(key);
    if (!c) {
      c = layer.color(key / 4);
      cache.set(key, c);
    }
    return c;
  };

  for (let y = 0; y < h; y++) {
    const lat = latFromY(yTop + ((y + 0.5) / h) * (yBottom - yTop));
    for (let x = 0; x < w; x++) {
      const lon = west + ((x + 0.5) / w) * (east - west);
      const [fi, fj] = grid.locate(lat, lon);
      const s = sampleAt(grid, arrays, fi, fj, layer);
      if (!s) continue;
      const c = s.rgb ?? colorOf(s.value);
      const o = (y * w + x) * 4;
      px[o] = Math.round(c[0]);
      px[o + 1] = Math.round(c[1]);
      px[o + 2] = Math.round(c[2]);
      // Чёткий край: прозрачность по надёжности внутри, а у границы — короткий сглаженный спуск
      const alpha = mask ? (s.alpha / s.presence) * smoothstep(0.4, 0.6, bilinear(grid, mask, fi, fj)) : s.alpha;
      px[o + 3] = Math.round(255 * Math.min(1, alpha));
    }
  }
  ctx.putImageData(image, 0, 0);

  // Размытие на втором холсте: так края категорий и интерполяции становятся мягкими
  const out = document.createElement("canvas");
  out.width = w;
  out.height = h;
  const octx = out.getContext("2d");
  octx.filter = `blur(${(pxPerCell * blurCells).toFixed(1)}px)`;
  octx.drawImage(raw, 0, 0);

  return {
    url: out.toDataURL("image/png"),
    bounds: grid.bounds,
    width: w,
    height: h,
    sample(lat, lon) {
      const [fi, fj] = grid.locate(lat, lon);
      const s = sampleAt(grid, arrays, fi, fj, layer);
      return s && { ...s, feature: s.cell >= 0 ? grid.features[s.cell] : null };
    },
  };
}

// Квадрат ячейки, в которую попала точка (для выбранного места на вкладке Place). null — вне сетки
export function cellRing(grid, lat, lon) {
  const [fi, fj] = grid.locate(lat, lon);
  const i = Math.round(fi);
  const j = Math.round(fj);
  if (i < 0 || j < 0 || i >= grid.width || j >= grid.height) return null;
  const k = grid.index[j * grid.width + i];
  return k < 0 ? null : grid.rings[k];
}
