import { useEffect, useRef, useState } from "react";
import CityPortrait from "@/components/CityPortrait";
import { Basin, CheckSketch, ErrorChart, Ridge, RouteSketch } from "@/components/LandingArt";
import { api } from "@/lib/api";
import { gradientCss } from "@/lib/colors";
import { formatHour } from "@/lib/time";
// Широкий заголовочный шрифт с кириллицей, как надписи на фасадах алматинского модернизма
import "@fontsource-variable/unbounded";
import "./landing.css";

// Лицевая страница. Идея: зимний Алматы под «крышкой» инверсии. Наверху чистый воздух и хребет,
// под дымкой — город из плиток 500 м с живым прогнозом, который можно прокрутить на 48 часов вперёд.
// Сервис открывается по адресам #/map, #/route, #/place, #/quality

const NAV = [
  { href: "#lid", label: "Why" },
  { href: "#tools", label: "Tools" },
  { href: "#method", label: "Method" },
  { href: "#evidence", label: "Evidence" },
  { href: "#team", label: "Team" },
];

const PIPELINE = [
  { title: "146 sensors", text: "AirGradient readings through OpenAQ, every hour" },
  { title: "Forecast", text: "LightGBM at each sensor, 0 to 48 hours, with ECMWF weather" },
  { title: "500 m grid", text: "Inverse distance weighting from sensors to 2,093 cells" },
  { title: "Hourly release", text: "Map and routes read the same release" },
];

const MODELS = [
  { name: "M1 Calibration", job: "Corrects low-cost sensors against reference stations", result: "Did not transfer to AirGradient, so raw readings are used" },
  { name: "M2 Forecast", job: "LightGBM for 0–48 hours at each sensor, daily models for days 3–7", result: "6 h error 19.7 vs 30.1 µg/m³ for persistence, Oct–Dec 2026" },
  { name: "M3 Mapping", job: "Spreads sensor values over the 500 m grid", result: "IDW 6.16 vs LightGBM 6.66 and Random Forest 6.81 on hidden stations" },
  { name: "M4 Sensor faults", job: "Isolation Forest on spikes, offsets and flat readings against five nearby sensors", result: "Fresh week 13–22 Dec: precision 0.90, recall 0.87 on injected faults. Misses most days of a real long fault at KBTU, so flags are for review" },
  { name: "District types", job: "KMeans on daily and seasonal pollution profiles", result: "Three types of areas, silhouette 0.30" },
];

const TEAM = ["Miroslav Sklyar", "Denis Shamrikov", "Yevgeniy Frolov"];

// Медиана и 5% самых чистых и грязных ячеек на выбранный час
function summarize(layer) {
  const values = layer.features.map((f) => f.properties.pm25).filter((v) => v !== null).sort((a, b) => a - b);
  if (!values.length) return null;
  const at = (q) => values[Math.floor(q * (values.length - 1))];
  return { low: at(0.05), median: at(0.5), high: at(0.95) };
}

// Активный выпуск прогноза и сетка на выбранный час. Сетки кэшируем: ползунок двигают туда-обратно
function useForecast() {
  const [health, setHealth] = useState(null);
  const [status, setStatus] = useState("loading");
  const [index, setIndex] = useState(0);
  const [layer, setLayer] = useState(null);
  const cache = useRef(new Map());

  useEffect(() => {
    api.health()
      .then((h) => {
        if (!h) throw new Error("No forecast");
        setHealth(h);
      })
      .catch(() => setStatus("offline"));
  }, []);

  useEffect(() => {
    if (!health) return;
    const hour = health.hours[index];
    if (cache.current.has(hour)) {
      setLayer(cache.current.get(hour));
      setStatus("ready");
      return;
    }
    // Небольшая пауза, чтобы при быстром движении ползунка не грузить каждый промежуточный час
    const timer = setTimeout(() => {
      api.map(hour)
        .then((data) => {
          cache.current.set(hour, data);
          setLayer(data);
          setStatus("ready");
        })
        .catch(() => setStatus("offline"));
    }, layer ? 120 : 0);
    return () => clearTimeout(timer);
  }, [health, index]); // eslint-disable-line react-hooks/exhaustive-deps

  return { health, status, index, setIndex, layer };
}

function Reading({ label, value }) {
  return (
    <div className="la-reading">
      <dt>{label}</dt>
      <dd>
        <span className="la-num">{value}</span> µg/m³
      </dd>
    </div>
  );
}

function Hero({ forecast }) {
  const { health, status, index, setIndex, layer } = forecast;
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
                <Reading label="Cleanest 5% of cells" value={stats.low} />
                <Reading label="Dirtiest 5% of cells" value={stats.high} />
              </>
            ) : (
              <p className="la-note">{status === "offline" ? "The live forecast is not available right now." : "Loading the live forecast…"}</p>
            )}
          </dl>

          <figure className="la-mosaic">
            {layer ? (
              <CityPortrait layer={layer} label={`Almaty as ${layer.features.length} tiles of 500 m, coloured by the PM2.5 forecast for ${formatHour(hour)}.`} />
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
                <input id="la-hour" type="range" min={0} max={health.hours.length - 1} value={index}
                  onChange={(e) => setIndex(Number(e.target.value))} />
                <p className="la-muted">Drag to see the next 48 hours. Issued {formatHour(health.issue)}.</p>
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
    <section id="lid" className="la-section la-why">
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

function Tools({ layer }) {
  return (
    <section id="tools" className="la-section">
      <div className="la-wrap">
        <h2 className="la-h2">What you can do with it</h2>
        <div className="la-tool">
          <div className="la-tool-art">
            {layer ? <CityPortrait layer={layer} crop={[0.25, 0.2, 0.8, 0.7]} label="Close-up of the live forecast tiles in the centre of Almaty." /> : <div className="la-mosaic-empty" />}
          </div>
          <div className="la-tool-copy">
            <h3>Live map</h3>
            <p>Every 500 m cell of the city, hour by hour for the next two days. Faded tiles have few sensors nearby, so the estimate there is less sure.</p>
            <a href="#/map" className="la-link">Open the map</a>
          </div>
        </div>
        <div className="la-tool la-tool-flip">
          <div className="la-tool-art">
            <RouteSketch />
            <p className="la-caption">Illustration, not live data</p>
          </div>
          <div className="la-tool-copy">
            <h3>Cleaner routes</h3>
            <p>
              Compare the shortest way with one that breathes less smog, set a length limit, plan a loop for a run, or ask for the
              best time to leave today or tomorrow. Walk, run or bike.
            </p>
            <a href="#/route" className="la-link">Plan a route</a>
          </div>
        </div>
        <div className="la-tool">
          <div className="la-tool-art">
            <CheckSketch />
            <p className="la-caption">Illustration, not live data</p>
          </div>
          <div className="la-tool-copy">
            <h3>Forecast check</h3>
            <p>Pick any past hour, replay the forecast with only the data known at that time, and compare it with what the sensors measured.</p>
            <a href="#/quality" className="la-link">Check the forecast</a>
          </div>
        </div>
        <p className="la-soon">
          <strong>Coming soon:</strong> a 48-hour outlook for any address, with the three main reasons behind it.
        </p>
      </div>
    </section>
  );
}

function Method() {
  return (
    <section id="method" className="la-section la-method">
      <div className="la-wrap">
        <h2 className="la-h2">How the forecast is made</h2>
        <ol className="la-pipeline">
          {PIPELINE.map((step) => (
            <li key={step.title}>
              <h3>{step.title}</h3>
              <p>{step.text}</p>
            </li>
          ))}
        </ol>
        <p className="la-muted la-method-note">
          Inputs: AirGradient, Clarity and AirNow sensors via OpenAQ, ECMWF IFS weather forecasts, Copernicus CAMS and OpenStreetMap.
        </p>
      </div>
    </section>
  );
}

function Evidence() {
  return (
    <section id="evidence" className="la-section">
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

function Close() {
  return (
    <section id="team" className="la-section la-close">
      <div className="la-wrap">
        <div className="la-close-call">
          <h2 className="la-h2">Check the air before your next walk</h2>
          <div className="la-actions">
            <a href="#/map" className="la-button">Open the live map</a>
            <a href="#/route" className="la-button la-button-quiet">Plan a cleaner route</a>
          </div>
        </div>
        <div className="la-team">
          <p>Built by {TEAM.join(", ")}. Supervisor Adilet Yerkin.</p>
          <p className="la-muted">Machine learning final project, December 2026.</p>
        </div>
      </div>
    </section>
  );
}

export default function Landing() {
  const forecast = useForecast();
  return (
    <div className="la">
      <a href="#la-main" className="la-skip">Skip to content</a>
      <header className="la-nav">
        <nav aria-label="Main" className="la-wrap la-nav-row">
          <a href="#/" className="la-wordmark">AlmatyAir</a>
          <ul>
            {NAV.map((n) => (
              <li key={n.href}><a href={n.href}>{n.label}</a></li>
            ))}
          </ul>
          <a href="#/map" className="la-button la-button-small">Open the map</a>
        </nav>
      </header>
      <main id="la-main">
        <Hero forecast={forecast} />
        <Why />
        <Tools layer={forecast.layer} />
        <Method />
        <Evidence />
        <Close />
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
