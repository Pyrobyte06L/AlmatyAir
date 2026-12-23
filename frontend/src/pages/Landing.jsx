import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Moon, Pause, Play, Sun } from "lucide-react";
import CityField from "@/components/CityField";
import { Basin, CheckSketch, ErrorChart, PlaceSketch, Ridge, RouteSketch } from "@/components/LandingArt";
import { api } from "@/lib/api";
import { gradientCss } from "@/lib/colors";
import { formatHour } from "@/lib/time";
import { useTheme } from "@/lib/theme";
// Широкий заголовочный шрифт с кириллицей, как надписи на фасадах алматинского модернизма
import "@fontsource-variable/unbounded";
import "./landing.css";

// Сайт проекта. Идея: зимний Алматы под «крышкой» инверсии. Наверху чистый воздух и хребет,
// под дымкой — город, где смог плавно растекается по живому прогнозу на 48 часов.
// Страницы (#/, #/how, #/team) переключаются вкладками в шапке,
// а на телефоне ещё и свайпом. Сервис открывается по адресам #/map, #/route, #/place, #/quality

// Три страницы: главная (прогноз и почему смог), как это работает (инструменты, метод, результаты), команда
export const PAGES = [
  { id: "forecast", label: "Forecast" },
  { id: "how", label: "How it works" },
  { id: "team", label: "Team" },
];
const hrefOf = (id) => (id === "forecast" ? "#/" : `#/${id}`);

const PIPELINE = [
  { title: "146 sensors", text: "AirGradient readings through OpenAQ, every hour" },
  { title: "Forecast", text: "LightGBM at each sensor, 0 to 48 hours, with ECMWF weather" },
  { title: "500 m grid", text: "Inverse distance weighting from sensors to 2,093 cells" },
  { title: "Hourly release", text: "Map, routes and place forecasts read the same release" },
];

const MODELS = [
  { name: "M1 Calibration", job: "Corrects low-cost sensors against reference stations", result: "Did not transfer to AirGradient, so raw readings are used" },
  { name: "M2 Forecast", job: "LightGBM for 0–48 hours at each sensor, daily models for days 3–7", result: "6 h error 19.7 vs 30.1 µg/m³ for persistence, Oct–Dec 2026" },
  { name: "M3 Mapping", job: "Spreads sensor values over the 500 m grid", result: "IDW 6.16 vs LightGBM 6.66 and Random Forest 6.81 on hidden stations" },
  { name: "M4 Sensor faults", job: "Isolation Forest on spikes, offsets and flat readings against five nearby sensors", result: "Fresh week 13–22 Dec: precision 0.90, recall 0.87 on injected faults. Misses most days of a real long fault at KBTU, so flags are for review" },
  { name: "District types", job: "KMeans on daily and seasonal pollution profiles", result: "Three types of areas, silhouette 0.30" },
];

const TEAM = ["Miroslav Sklyar", "Denis Shamrikov", "Yevgeniy Frolov"];
const PLAY_STEP_MS = 900;

const reducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

// Медиана и 5% самых чистых и грязных ячеек на выбранный час
function summarize(layer) {
  const values = layer.features.map((f) => f.properties.pm25).filter((v) => v !== null).sort((a, b) => a - b);
  if (!values.length) return null;
  const at = (q) => values[Math.floor(q * (values.length - 1))];
  return { low: at(0.05), median: at(0.5), high: at(0.95) };
}

// Активный выпуск прогноза, сетка на выбранный час и проигрывание 48 часов.
// Сетки кэшируем: ползунок двигают туда-обратно, а при проигрывании заранее грузим следующие часы
function useForecast() {
  const [health, setHealth] = useState(null);
  const [status, setStatus] = useState("loading");
  const [index, setIndex] = useState(0);
  const [layer, setLayer] = useState(null);
  const [playing, setPlaying] = useState(false);
  const cache = useRef(new Map());

  const load = (hour) => {
    if (!cache.current.has(hour)) cache.current.set(hour, api.map(hour));
    return cache.current.get(hour);
  };

  useEffect(() => {
    api.health()
      .then((h) => {
        if (!h) throw new Error("No forecast");
        setHealth(h);
      })
      .catch(() => setStatus("offline"));
  }, []);

  useEffect(() => {
    if (!health) return undefined;
    let alive = true;
    const hours = health.hours;
    // Небольшая пауза, чтобы при быстром движении ползунка не грузить каждый промежуточный час
    const timer = setTimeout(() => {
      load(hours[index])
        .then((data) => {
          if (!alive) return;
          setLayer(data);
          setStatus("ready");
        })
        .catch(() => alive && setStatus("offline"));
      if (playing) [1, 2].forEach((k) => load(hours[(index + k) % hours.length]).catch(() => {}));
    }, layer && !playing ? 120 : 0);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [health, index]); // eslint-disable-line react-hooks/exhaustive-deps

  // Проигрывание: час за часом по кругу, пока не нажмут паузу или не тронут ползунок
  useEffect(() => {
    if (!playing || !health) return undefined;
    const timer = setInterval(() => setIndex((i) => (i + 1) % health.hours.length), PLAY_STEP_MS);
    return () => clearInterval(timer);
  }, [playing, health]);

  const choose = (i) => {
    setPlaying(false);
    setIndex(i);
  };
  return { health, status, index, setIndex: choose, layer, playing, setPlaying };
}

// Число плавно доезжает до нового значения, когда меняется час
function useTween(value, ms = 450) {
  const [shown, setShown] = useState(value);
  const from = useRef(value);
  useEffect(() => {
    if (value === null || value === undefined) return undefined;
    if (from.current === null || from.current === undefined || reducedMotion()) {
      from.current = value;
      setShown(value);
      return undefined;
    }
    const start = performance.now();
    const a = from.current;
    let frame = 0;
    const step = (t) => {
      const k = Math.min(1, (t - start) / ms);
      const current = a + (value - a) * (1 - (1 - k) ** 3);
      from.current = current;
      setShown(current);
      if (k < 1) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [value, ms]);
  return shown;
}

function Reading({ label, value }) {
  const shown = useTween(value);
  return (
    <div className="la-reading">
      <dt>{label}</dt>
      <dd>
        <span className="la-num">{Math.round(shown)}</span> µg/m³
      </dd>
    </div>
  );
}

function Hero({ forecast, theme }) {
  const { health, status, index, setIndex, layer, playing, setPlaying } = forecast;
  const stats = layer ? summarize(layer) : null;
  const hour = health?.hours[index];
  return (
    <section className="la-hero" aria-labelledby="la-title">
      <div className="la-wrap la-hero-copy">
        <h1 id="la-title" className="la-display">Find the cleaner air in Almaty, hour by hour</h1>
        <p className="la-lead">
          In winter the city sits under a lid of smog. AlmatyAir forecasts PM<sub>2.5</sub> for every 500 m for the next 48 hours
          and routes your walk, run or ride through the cleaner side of it.
        </p>
        <div className="la-actions">
          <a href="#/map" className="la-button">Open the live map</a>
          <a href="#/route" className="la-button la-button-quiet">Plan a cleaner route</a>
        </div>
      </div>

      <div className="la-stage">
        <Ridge />
        <div className="la-lid" aria-hidden="true">
          <span>Inversion lid: smoke stays below it</span>
        </div>
        <div className="la-wrap la-city">
          <dl className="la-readings">
            {stats ? (
              <>
                <Reading label="City median" value={stats.median} />
                <Reading label="Cleanest 5% of the city" value={stats.low} />
                <Reading label="Dirtiest 5% of the city" value={stats.high} />
              </>
            ) : (
              <p className="la-note">{status === "offline" ? "The live forecast is not available right now." : "Loading the live forecast…"}</p>
            )}
          </dl>

          <figure className="la-mosaic">
            {layer ? (
              <CityField layer={layer} theme={theme} label={`Almaty coloured by the PM2.5 forecast for ${formatHour(hour)}.`} />
            ) : (
              <div className="la-mosaic-empty">{status === "offline" ? "Start the backend to see the city here." : ""}</div>
            )}
          </figure>

          <div className="la-scrub">
            {health && (
              <>
                <label htmlFor="la-hour">
                  Forecast for <strong>{formatHour(hour)}</strong>
                  <span className="la-muted"> {index === 0 ? "now" : `in ${index} h`}</span>
                </label>
                <div className="la-scrub-row">
                  <button type="button" className="la-play" onClick={() => setPlaying(!playing)}
                    aria-label={playing ? "Pause the 48-hour forecast" : "Play the 48-hour forecast"}>
                    {playing ? <Pause aria-hidden="true" size={18} /> : <Play aria-hidden="true" size={18} />}
                  </button>
                  <input id="la-hour" type="range" min={0} max={health.hours.length - 1} value={index}
                    onChange={(e) => setIndex(Number(e.target.value))} />
                </div>
                <p className="la-muted">Press play or drag to watch the next 48 hours. Issued {formatHour(health.issue)}.</p>
              </>
            )}
            <div className="la-scale" aria-hidden="true">
              <div className="la-scale-bar" style={{ background: gradientCss }} />
              <div className="la-scale-ticks"><span>0</span><span>25</span><span>50</span><span>100</span><span>150+</span></div>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}

function Why() {
  return (
    <section className="la-section la-why">
      <div className="la-wrap la-split">
        <div className="la-prose">
          <h2 className="la-h2">Smog in Almaty is local, and it moves by the hour</h2>
          <p>
            On cold, still days warmer air settles above the basin like a lid. Smoke from heating and traffic stays under it,
            while the peaks above stay clear. Inside the city the difference between streets can be several times, and it changes
            through the day.
          </p>
          <dl className="la-facts">
            <div>
              <dt><span className="la-num">15</span> µg/m³</dt>
              <dd>The World Health Organization guideline for average PM2.5 over 24 hours.</dd>
            </div>
            <div>
              <dt><span className="la-num">207</span> µg/m³</dt>
              <dd>The highest hourly reading at one sensor during the smog of 15 December 2026 in our data.</dd>
            </div>
          </dl>
        </div>
        <Basin />
      </div>
    </section>
  );
}

function Tool({ title, text, href, link, art, caption, flip }) {
  return (
    <div className={`la-tool ${flip ? "la-tool-flip" : ""}`}>
      <div className="la-tool-art">
        {art}
        {caption && <p className="la-caption">{caption}</p>}
      </div>
      <div className="la-tool-copy">
        <h2>{title}</h2>
        <p>{text}</p>
        <a href={href} className="la-link">{link}</a>
      </div>
    </div>
  );
}

function Tools({ layer, theme }) {
  return (
    <section className="la-section">
      <div className="la-wrap">
        <h1 className="la-h2">What you can do with it</h1>
        <Tool title="Live map" href="#/map" link="Open the map"
          text="Every part of the city, hour by hour for the next two days. Paler areas have few sensors nearby, so the estimate there is less sure. Hover the map to read the exact value."
          art={layer ? <CityField layer={layer} theme={theme} label="The live PM2.5 forecast across Almaty." /> : <div className="la-mosaic-empty" />} />
        <Tool flip title="Cleaner routes" href="#/route" link="Plan a route" caption="Illustration, not live data" art={<RouteSketch />}
          text="Compare the shortest way with one that breathes less smog, set a length limit, plan a loop for a run, or ask for the best time to leave today or tomorrow. Walk, run or bike." />
        <Tool title="Forecast for a place" href="#/place" link="Pick a place" caption="Illustration, not live data" art={<PlaceSketch />}
          text="Click anywhere in the city: the next 48 hours for that spot, the cleanest and dirtiest hours, a daily outlook for days 3 to 7, and the main reasons behind the forecast in plain words." />
        <Tool flip title="Forecast check" href="#/quality" link="Check the forecast" caption="Illustration, not live data" art={<CheckSketch />}
          text="Pick any past hour, replay the forecast with only the data known at that time, and compare it with what the sensors measured. Next to it, our error against the official CAMS forecast." />
      </div>
    </section>
  );
}

function Method() {
  return (
    <section className="la-section la-method">
      <div className="la-wrap">
        <h2 className="la-h2">How the forecast is made</h2>
        <ol className="la-pipeline">
          {PIPELINE.map((step, i) => (
            <li key={step.title} style={{ animationDelay: `${i * 90}ms` }}>
              <h3>{step.title}</h3>
              <p>{step.text}</p>
            </li>
          ))}
        </ol>
        <p className="la-muted la-method-note">
          Inputs: AirGradient, Clarity and AirNow sensors via OpenAQ, ECMWF IFS weather forecasts, Copernicus CAMS and OpenStreetMap.
          Every forecast uses only data that was available at the hour it was issued.
        </p>
      </div>
    </section>
  );
}

function Results() {
  return (
    <section className="la-section">
      <div className="la-wrap">
        <div className="la-split la-split-chart">
          <div className="la-prose">
            <h2 className="la-h2">Tested on a week it had never seen</h2>
            <p>
              We froze the model and scored it on 13–19 December 2026. Lower is better: the bars show the average error of the
              forecast against simply assuming the air stays as it is now.
            </p>
            <ul className="la-legend">
              <li><span className="la-swatch la-swatch-base" />Persistence: the air stays as it is</li>
              <li><span className="la-swatch la-swatch-model" />AlmatyAir forecast</li>
            </ul>
          </div>
          <figure>
            <ErrorChart />
            <figcaption className="la-caption">Mean absolute error, µg/m³, by how far ahead the forecast looks</figcaption>
          </figure>
        </div>

        <div className="la-versus">
          <h2 className="la-h3">Against the official forecast</h2>
          <p className="la-muted">
            CAMS is the global air quality forecast from Copernicus. A day ahead, from 1 October to 12 December, our mean error at
            the sensors was 24% smaller.
          </p>
          <dl className="la-facts">
            <div>
              <dt><span className="la-num">22.4</span> µg/m³</dt>
              <dd>AlmatyAir, 24 hours ahead</dd>
            </div>
            <div>
              <dt><span className="la-num">29.3</span> µg/m³</dt>
              <dd>CAMS, 24 hours ahead</dd>
            </div>
          </dl>
        </div>

        <table className="la-table">
          <caption className="la-h3">Every model in the project</caption>
          <thead>
            <tr><th scope="col">Model</th><th scope="col">What it does</th><th scope="col">Result</th></tr>
          </thead>
          <tbody>
            {MODELS.map((m) => (
              <tr key={m.name}>
                <th scope="row">{m.name}</th>
                <td>{m.job}</td>
                <td>{m.result}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Team() {
  return (
    <section className="la-section la-close">
      <div className="la-wrap">
        <div className="la-close-call">
          <h1 className="la-h2">Check the air before your next walk</h1>
          <div className="la-actions">
            <a href="#/map" className="la-button">Open the live map</a>
            <a href="#/route" className="la-button la-button-quiet">Plan a cleaner route</a>
          </div>
        </div>
        <div className="la-team">
          <h2 className="la-h3">Who made it</h2>
          <ul>
            {TEAM.map((name) => <li key={name}>{name}</li>)}
          </ul>
          <p className="la-muted">Supervisor Adilet Yerkin. Machine learning final project, December 2026.</p>
        </div>
      </div>
    </section>
  );
}

// Вкладки шапки. Подчёркивание переезжает под выбранную вкладку
function Tabs({ page }) {
  const list = useRef(null);
  const [bar, setBar] = useState(null);
  useLayoutEffect(() => {
    const measure = () => {
      const link = list.current?.querySelector('[aria-current="page"]');
      if (!link) return;
      setBar({ left: link.offsetLeft, width: link.offsetWidth });
      link.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    };
    measure();
    window.addEventListener("resize", measure);
    document.fonts?.ready.then(measure);
    return () => window.removeEventListener("resize", measure);
  }, [page]);
  return (
    <ul ref={list} className="la-tabs">
      {PAGES.map((p) => (
        <li key={p.id}>
          <a href={hrefOf(p.id)} aria-current={p.id === page ? "page" : undefined}>{p.label}</a>
        </li>
      ))}
      {bar && <li aria-hidden="true" className="la-tabs-bar" style={{ transform: `translateX(${bar.left}px)`, width: bar.width }} />}
    </ul>
  );
}

// Свайп влево или вправо на телефоне переходит к соседнему разделу. Ползунок часов свайпом не считается
function useSwipe(page) {
  const start = useRef(null);
  const i = PAGES.findIndex((p) => p.id === page);
  return {
    onTouchStart(e) {
      if (e.target.closest("input, button, .la-table")) return;
      const t = e.touches[0];
      start.current = { x: t.clientX, y: t.clientY, time: Date.now() };
    },
    onTouchEnd(e) {
      const s = start.current;
      start.current = null;
      if (!s) return;
      const t = e.changedTouches[0];
      const dx = t.clientX - s.x;
      const dy = t.clientY - s.y;
      if (Math.abs(dx) < 70 || Math.abs(dx) < 2 * Math.abs(dy) || Date.now() - s.time > 700) return;
      const target = PAGES[i + (dx < 0 ? 1 : -1)];
      if (target) window.location.hash = hrefOf(target.id);
    },
  };
}

export default function Landing({ page = "forecast" }) {
  const [theme, toggleTheme] = useTheme();
  const forecast = useForecast();
  const swipe = useSwipe(page);
  // Без View Transitions страница въезжает сама (класс la-page-in), с ними анимацией занимается браузер
  const [animated] = useState(() => !document.startViewTransition);

  // Новый раздел открывается сверху
  useLayoutEffect(() => {
    window.scrollTo(0, 0);
  }, [page]);

  return (
    <div className="la">
      <a href="#la-main" className="la-skip">Skip to content</a>
      <header className="la-nav">
        <nav aria-label="Main" className="la-wrap la-nav-row">
          <a href="#/" className="la-wordmark">AlmatyAir</a>
          <Tabs page={page} />
          <div className="la-nav-end">
            <button type="button" className="la-icon-button" onClick={toggleTheme}
              aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}>
              {theme === "dark" ? <Sun aria-hidden="true" size={18} /> : <Moon aria-hidden="true" size={18} />}
            </button>
            <a href="#/map" className="la-button la-button-small">Open the map</a>
          </div>
        </nav>
      </header>
      <main id="la-main" key={page} className={`la-main ${animated ? "la-page-in" : ""}`} {...swipe}>
        {page === "forecast" && (
          <>
            <Hero forecast={forecast} theme={theme} />
            <Why />
          </>
        )}
        {page === "how" && (
          <>
            <Tools layer={forecast.layer} theme={theme} />
            <Method />
            <Results />
          </>
        )}
        {page === "team" && <Team />}
      </main>
      <footer className="la-footer">
        <div className="la-wrap">
          <p>
            Data: OpenAQ (AirGradient, Clarity, AirNow), Open-Meteo, ECMWF, Copernicus CAMS and ©{" "}
            <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>.
          </p>
          <p>Forecasts are model estimates, not official air quality warnings.</p>
        </div>
      </footer>
    </div>
  );
}
