// Прогноз на главной странице. Из почасовых значений города или выбранной точки
// строит график и синхронизирует его с картой. Открыть #/ в локальном приложении.
import { useState } from "react";
import { ArrowRight, LocateFixed, Pause, Play, X } from "lucide-react";
import { api } from "@/lib/api";
import { formatHour, formatTime } from "@/lib/time";
import { forecastLayer } from "@/lib/layers";
import MapView from "./MapView";
import Legend from "./Legend";

function Trend({ rows, index, choose }) {
  const values = rows.map(r => r.pm25).filter(v => v != null);
  const bottom = Math.max(0, Math.min(...values) - 10);
  const span = Math.max(...values) + 10 - bottom;
  const x = i => 600 * i / Math.max(1, rows.length - 1);
  const y = v => 115 - (v - bottom) / span * 105;
  const ticks = Math.min(6, rows.length - 1);
  const row = rows[index];
  // Не проводим линию через пропуски в прогнозе.
  const path = rows.map(({ pm25 }, i) => {
    if (pm25 == null) return "";
    const previous = rows[i - 1]?.pm25;
    if (previous == null) return `M${x(i)},${y(pm25)}`;
    const mid = (x(i - 1) + x(i)) / 2;
    return `C${mid},${y(previous)} ${mid},${y(pm25)} ${x(i)},${y(pm25)}`;
  }).join(" ");
  return (
    <div className="dusk-trend">
      <svg viewBox="0 0 600 125" preserveAspectRatio="none" aria-hidden="true">
        <defs>
          <linearGradient id="haze" x2="0" y2="1">
            <stop stopColor="currentColor" stopOpacity=".38" />
            <stop offset="1" stopColor="currentColor" stopOpacity="0" />
          </linearGradient>
        </defs>
        {[12, 46, 80, 114].map(v => <path key={v} d={`M0 ${v}H600`} stroke="currentColor" opacity=".25" />)}
        {rows.length > 1 && values.length === rows.length && <path d={path + " L600,125 H0 Z"} fill="url(#haze)" />}
        <path d={path} stroke="currentColor" strokeWidth="3" strokeLinejoin="round" fill="none" />
        <path d={`M${x(index)} 0V125`} stroke="currentColor" opacity=".5" strokeDasharray="3 4" />
        {row.pm25 != null && <circle cx={x(index)} cy={y(row.pm25)} r="5" fill="white" />}
      </svg>
      <div aria-hidden="true">{Array.from({length: ticks + 1}, (_, i) => {
        const n = Math.round(i * (rows.length - 1) / (ticks || 1));
        return <span key={n} style={{ left: x(n) / 6 + "%" }}>{formatTime(rows[n].time_utc)}
          {rows.length > 24 && <small>{new Date(rows[n].time_utc).toLocaleDateString("en-GB", { timeZone: "Asia/Almaty", weekday: "short" })}</small>}
        </span>;
      })}</div>
      <input type="range" min="0" max={rows.length - 1} value={index} aria-label="Forecast hour"
        aria-valuetext={formatHour(row.time_utc)} onChange={e => choose(Number(e.target.value))} />
    </div>
  );
}

export default function DuskForecast({ forecast, theme }) {
  const { health, layer, status, playing, setPlaying, index, setIndex, retry } = forecast;
  const [point, setPoint] = useState(null);
  const [notice, setNotice] = useState("");
  const [locating, setLocating] = useState(false);

  const local = point && point.run_id === health?.run_id && point;
  const rows = local ? local.hours.filter(r => Date.parse(r.time_utc) >= Date.parse(health.hours[0].time_utc)) : health?.hours ?? [];
  const current = rows[index];
  const lowest = rows.reduce((a, r) => r.pm25 != null && (!a || r.pm25 < a.pm25) ? r : a, null);
  const mapReady = layer && current && Date.parse(layer.time_utc) === Date.parse(current.time_utc);
  const location = local ? { p: local.coords } : {};

  function locate() {
    if (!navigator.geolocation) return setNotice("Location is unavailable. Choose a place on the map.");

    setLocating(true);
    setNotice("");
    navigator.geolocation.getCurrentPosition(async ({ coords }) => {
      const { latitude: lat, longitude: lon } = coords;
      try {
        const data = await api.forecast(lat, lon, health.run_id);

        if (!data) throw new Error();
        setPoint({ ...data, coords: { lat, lon } });
        setIndex(0);
      } catch (error) {
        setNotice(error.status === 404 ? "This location is outside the forecast area." : "Local forecast unavailable. Try again.");
      } finally { setLocating(false); }
    }, () => {
      setLocating(false);
      setNotice("Location unavailable. Check browser permissions or use the map.");
    }, { timeout: 10000 });
  }

  return <>
    <section className="dusk-hero" aria-labelledby="la-title">
      <div className="dusk-grid">
        <div className="dusk-copy">
          <h1 id="la-title">Air quality<br />in Almaty.</h1>
          <p>See how PM2.5 changes across<br /> the city over the next 48 hours.</p>
          <div className="dusk-actions">
            <button onClick={locate} disabled={locating || !current}><LocateFixed />{locating ? "Locating…" : "Use my location"}</button>
            <a href="#/route">Plan a route <ArrowRight /></a>
          </div>
          {notice && <small role="status">{notice}</small>}
        </div>
        <section className="forecast-glass" aria-label="Hourly forecast">
          <header>
            <div><h2>{local ? "Local forecast" : "City forecast"}</h2>
              {current && <p>{new Date(current.time_utc).toLocaleString("en-GB", {timeZone:"Asia/Almaty",weekday:"long",day:"numeric",month:"long"})} · {formatTime(current.time_utc)}</p>}
            </div>
            {local ? <button onClick={() => setPoint(null)}>My location <X size={15} /></button> : <span>Almaty</span>}
          </header>
          {current ? <>
            <div className="dusk-value">{current.pm25 == null ? "No data" : <>{Math.round(current.pm25)} µg/m³</>}
              <p>{local ? (current.coverage === "weak" ? "Local PM2.5 · Few sensors nearby" : "Local PM2.5") : "City median PM2.5"}</p>
            </div>
            <Trend rows={rows} index={index} choose={setIndex} />
            {lowest && <button className="dusk-low" onClick={() => setIndex(rows.indexOf(lowest))}>
              <span>Lowest forecast · {formatHour(lowest.time_utc)}</span><b>{Math.round(lowest.pm25)} µg/m³</b>
            </button>}
          </> : <p role="status">{status === "loading" ? "Loading forecast…" : <>
            {status === "expired" ? "The latest forecast has expired." : "Forecast unavailable."} <button onClick={retry}>Retry</button>
          </>}</p>}
        </section>
      </div>
    </section>
    {current && <section className="dusk-preview la-wrap" aria-label="Forecast map">
      <div>
        <h2>Air across Almaty</h2>
        <p>Issued {formatHour(health.issue)} · Almaty time</p>
        <Legend />
        <div className="dusk-play">
          <button aria-label={playing ? "Pause forecast" : "Play forecast"} onClick={() => setPlaying(!playing)}>
            {playing ? <Pause /> : <Play />}
          </button>
          <strong>{formatHour(current.time_utc)}</strong>
        </div>
        <input type="range" aria-label="Map hour" min="0" max={rows.length - 1} value={index}
          onChange={e => setIndex(Number(e.target.value))} />
        <a href="#/map">Open map ↗</a>
      </div>
      <div className="dusk-mini">
        <MapView preview bounds={health.map_bounds} points={location} layer={mapReady ? forecastLayer(layer, theme) : null} theme={theme} opacity={0.33} />
        {!mapReady && <span role="status">{status === "error" ? "Layer unavailable" : "Loading…"}</span>}
      </div>
    </section>}
  </>;
}
