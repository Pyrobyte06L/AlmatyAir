import { useEffect, useState } from "react";
import { ArrowRight, BarChart3, Cpu, Database, LayoutGrid, Map as MapIcon, MapPin, RefreshCw, Route } from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import CityPortrait from "@/components/CityPortrait";
import { api } from "@/lib/api";
import { gradientCss } from "@/lib/colors";
import { formatHour } from "@/lib/time";
import { cn } from "@/lib/utils";

// Лицевая страница: обложка с живой картой города, зачем это нужно, что умеет сервис, как он устроен,
// модели с честными метриками и команда. Сервис открывается по адресам #/map, #/route, #/place, #/quality

// Кнопки-ссылки: высота 44 px, чтобы в них легко попасть и мышью, и пальцем
const cta = cn(buttonVariants({ size: "lg" }), "h-11 cursor-pointer gap-2 px-5 text-base");
const onDark = {
  primary: "bg-sky-400 text-slate-950 hover:bg-sky-300",
  secondary: "border-white/25 bg-transparent text-white hover:bg-white/10",
};

const NAV = [
  { href: "#features", label: "Features" },
  { href: "#how", label: "How it works" },
  { href: "#models", label: "Models" },
  { href: "#team", label: "Team" },
];

const FEATURES = [
  { icon: MapIcon, title: "Live map", text: "Hour-by-hour PM2.5 for the next 48 hours across the whole city.", href: "#/map", action: "Open the map" },
  { icon: Route, title: "Clean routes", text: "Compare the shortest route with a cleaner one, plan a loop of any length or find the best time to go.", href: "#/route", action: "Plan a route" },
  { icon: MapPin, title: "Forecast for a place", text: "A 48-hour outlook for any address, with the three main reasons behind it.", soon: true },
  { icon: BarChart3, title: "Forecast check", text: "Replay a past forecast with only the data known at that time and compare it with what sensors measured.", href: "#/quality", action: "Check the models" },
];

const STEPS = [
  { icon: Database, title: "Collect", text: "146 AirGradient sensors through OpenAQ, ECMWF IFS weather forecasts, Copernicus CAMS and OpenStreetMap." },
  { icon: Cpu, title: "Forecast", text: "A LightGBM model predicts PM2.5 at every sensor for the next 48 hours from recent readings, weather and location." },
  { icon: LayoutGrid, title: "Map", text: "Inverse distance weighting spreads sensor forecasts over a grid of 500 m cells." },
  { icon: RefreshCw, title: "Publish", text: "A new forecast every hour. Routes are scored on it minute by minute along the way." },
];

const MODELS = [
  { tag: "M1", title: "Calibration", text: "Corrects low-cost sensors against reference stations. It did not transfer to AirGradient, so the service keeps raw readings." },
  { tag: "M2", title: "Forecast", text: "LightGBM for 0–48 hours at every sensor, plus daily models for days 3–7." },
  { tag: "M3", title: "Mapping", text: "On hidden stations IDW beat LightGBM and Random Forest: MAE 6.16 against 6.66 and 6.81 µg/m³." },
  { tag: "M4", title: "Sensor faults", text: "Isolation Forest flags broken sensors: precision 0.47 and recall 0.59 on the test period." },
  { tag: "KMeans", title: "District types", text: "Groups the city into three types of areas by their daily and seasonal pollution profiles." },
];

const TEAM = [
  { name: "Miroslav Sklyar", initials: "MS" },
  { name: "Denis Shamrikov", initials: "DS" },
  { name: "Yevgeniy Frolov", initials: "YF" },
];

// Медиана и 5% самых чистых и грязных ячеек — как в сводке на вкладке Map
function summarize(layer) {
  const values = layer.features.map((f) => f.properties.pm25).filter((v) => v !== null).sort((a, b) => a - b);
  if (!values.length) return null;
  const at = (q) => values[Math.floor(q * (values.length - 1))];
  return { low: at(0.05), median: at(0.5), high: at(0.95), cells: values.length };
}

// Текущий выпуск прогноза для обложки. Без бэкенда страница всё равно открывается, просто без живых цифр
function useLiveCity() {
  const [state, setState] = useState({ status: "loading" });
  useEffect(() => {
    let alive = true;
    api
      .health()
      .then((health) => api.map(health.hours[0]).then((layer) => ({ health, layer })))
      .then(({ health, layer }) => alive && setState({ status: "ready", health, layer, stats: summarize(layer) }))
      .catch(() => alive && setState({ status: "offline" }));
    return () => {
      alive = false;
    };
  }, []);
  return state;
}

function Stat({ label, value, unit }) {
  return (
    <div>
      <dt className="text-sm text-slate-400">{label}</dt>
      <dd className="font-data mt-1 text-3xl text-white">
        {value}
        {unit && <span className="ml-1 text-sm text-slate-400">{unit}</span>}
      </dd>
    </div>
  );
}

function LiveStatus({ live }) {
  const text = {
    loading: "Connecting to the forecast…",
    offline: "Live data is unavailable right now",
    ready: live.health && `Live · forecast issued ${formatHour(live.health.issue)}`,
  }[live.status];
  return (
    <p className="inline-flex items-center gap-2 rounded-full border border-white/15 bg-white/5 px-3 py-1 text-sm text-slate-300">
      <span aria-hidden="true" className="relative flex size-2">
        {live.status === "ready" && <span className="absolute inline-flex size-full rounded-full bg-emerald-400 opacity-75 motion-safe:animate-ping" />}
        <span className={cn("relative inline-flex size-2 rounded-full", live.status === "ready" ? "bg-emerald-400" : "bg-slate-500")} />
      </span>
      {text}
    </p>
  );
}

function Hero({ live }) {
  const { stats } = live;
  return (
    <section className="relative overflow-hidden bg-slate-950 text-white">
      {/* Мягкое свечение фона, чисто декоративное */}
      <div aria-hidden="true" className="pointer-events-none absolute -top-40 right-0 size-[640px] rounded-full bg-sky-500/15 blur-3xl" />
      <div className="relative mx-auto grid max-w-6xl items-center gap-12 px-6 pt-32 pb-20 lg:grid-cols-[1.05fr_1fr] lg:pt-40 lg:pb-28">
        <div className="space-y-8">
          <LiveStatus live={live} />
          <h1 className="text-4xl font-semibold tracking-tight text-balance sm:text-5xl lg:text-6xl">
            See the air before you step into it
          </h1>
          <p className="max-w-xl text-lg text-pretty text-slate-300">
            AlmatyAir forecasts PM<sub>2.5</sub> for every 500 m of Almaty, hour by hour for the next 48 hours, and finds walking,
            running and cycling routes with less smog.
          </p>
          <div className="flex flex-wrap gap-3">
            <a href="#/map" className={cn(cta, onDark.primary)}>
              Open the live map <ArrowRight aria-hidden="true" />
            </a>
            <a href="#/route" className={cn(cta, onDark.secondary)}>
              Plan a clean route
            </a>
          </div>
          {stats && (
            <dl className="grid max-w-lg grid-cols-3 gap-6 border-t border-white/10 pt-6">
              <Stat label="Median now" value={stats.median} unit="µg/m³" />
              <Stat label="Dirtiest 5%" value={stats.high} unit="µg/m³" />
              <Stat label="Cells mapped" value={stats.cells} />
            </dl>
          )}
        </div>

        <figure className="space-y-4">
          <div className="rounded-3xl border border-white/10 bg-white/[0.03] p-5 shadow-2xl shadow-sky-950/50">
            {live.status === "ready" ? (
              <CityPortrait layer={live.layer} />
            ) : live.status === "loading" ? (
              <Skeleton className="aspect-[4/3] w-full bg-white/10" />
            ) : (
              <div className="flex aspect-[4/3] items-center justify-center text-center text-sm text-slate-400">
                Start the backend to see the live map of the city here.
              </div>
            )}
          </div>
          <figcaption className="space-y-2 text-sm text-slate-400">
            <div className="h-1.5 rounded-full" style={{ background: gradientCss }} />
            <div className="font-data flex justify-between text-xs">
              <span>0</span>
              <span>25</span>
              <span>50</span>
              <span>100</span>
              <span>150+ µg/m³</span>
            </div>
            <p>Every square is a 500 m cell, coloured by the current forecast. Faded squares have few sensors nearby.</p>
          </figcaption>
        </figure>
      </div>
    </section>
  );
}

function SectionHeading({ eyebrow, title, text }) {
  return (
    <div className="max-w-2xl space-y-3">
      <p className="text-sm font-semibold tracking-wide text-primary uppercase">{eyebrow}</p>
      <h2 className="text-3xl font-semibold tracking-tight text-balance sm:text-4xl">{title}</h2>
      {text && <p className="text-lg text-pretty text-muted-foreground">{text}</p>}
    </div>
  );
}

function WhyItMatters({ stats }) {
  const ratio = stats && stats.low > 0 ? Math.round((stats.high / stats.low) * 10) / 10 : null;
  const facts = [
    { value: "15", unit: "µg/m³", text: "The World Health Organization guideline for average PM2.5 over 24 hours." },
    { value: "207", unit: "µg/m³", text: "Highest hourly reading at a single sensor during the smog of 15 December 2026 in our data." },
    ratio
      ? { value: `${ratio}×`, text: "Right now the dirtiest 5% of the city has this many times more PM2.5 than the cleanest 5%." }
      : { value: "48", unit: "hours", text: "How far ahead the forecast goes. It is refreshed every hour." },
  ];
  return (
    <section className="mx-auto max-w-6xl space-y-12 px-6 py-24">
      <SectionHeading
        eyebrow="Why it matters"
        title="Smog in Almaty is local, and it changes by the hour"
        text="One number for the whole city hides the street you are on. Fine particles get deep into the lungs, so where and when you walk matters."
      />
      <dl className="grid gap-6 sm:grid-cols-3">
        {facts.map((f) => (
          <div key={f.text} className="rounded-2xl border bg-card p-6">
            <dt className="font-data text-4xl text-foreground">
              {f.value}
              {f.unit && <span className="ml-1 text-base text-muted-foreground">{f.unit}</span>}
            </dt>
            <dd className="mt-3 text-muted-foreground">{f.text}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function Features() {
  return (
    <section id="features" className="scroll-mt-20 bg-white">
      <div className="mx-auto max-w-6xl space-y-12 px-6 py-24">
        <SectionHeading eyebrow="Features" title="What you can do" />
        <div className="grid gap-6 sm:grid-cols-2">
          {FEATURES.map(({ icon: Icon, title, text, href, action, soon }) => (
            <article key={title} className={cn("flex flex-col gap-4 rounded-2xl border p-6 transition-shadow duration-200", soon ? "bg-muted/40" : "bg-card hover:shadow-lg")}>
              <div className="flex items-center justify-between">
                <span className="flex size-11 items-center justify-center rounded-xl bg-secondary text-primary">
                  <Icon aria-hidden="true" className="size-5" />
                </span>
                {soon && <span className="rounded-full bg-muted px-3 py-1 text-xs font-medium text-muted-foreground">Coming soon</span>}
              </div>
              <h3 className="text-xl font-semibold">{title}</h3>
              <p className="flex-1 text-muted-foreground">{text}</p>
              {!soon && (
                <a href={href} className="inline-flex cursor-pointer items-center gap-1.5 font-medium text-primary hover:underline">
                  {action} <ArrowRight aria-hidden="true" className="size-4" />
                </a>
              )}
            </article>
          ))}
        </div>
      </div>
    </section>
  );
}

function HowItWorks() {
  return (
    <section id="how" className="mx-auto max-w-6xl scroll-mt-20 space-y-12 px-6 py-24">
      <SectionHeading eyebrow="How it works" title="From sensors to a forecast for every street" />
      <ol className="grid gap-6 md:grid-cols-4">
        {STEPS.map(({ icon: Icon, title, text }, i) => (
          <li key={title} className="relative space-y-3 rounded-2xl border bg-card p-6">
            <div className="flex items-center gap-3">
              <span className="font-data flex size-8 items-center justify-center rounded-full bg-primary text-sm text-primary-foreground">{i + 1}</span>
              <Icon aria-hidden="true" className="size-5 text-primary" />
            </div>
            <h3 className="text-lg font-semibold">{title}</h3>
            <p className="text-muted-foreground">{text}</p>
          </li>
        ))}
      </ol>
    </section>
  );
}

function Models() {
  return (
    <section id="models" className="scroll-mt-20 bg-white">
      <div className="mx-auto max-w-6xl space-y-12 px-6 py-24">
        <SectionHeading
          eyebrow="Models"
          title="Four models, tested honestly"
          text="Each model was chosen on validation data and scored once on a held-out period. Forecasts are compared with persistence: the assumption that the air stays as it is now."
        />
        <div className="grid gap-6 md:grid-cols-2">
          <div className="rounded-2xl bg-slate-950 p-8 text-white">
            <p className="font-data text-5xl text-sky-300">−35%</p>
            <p className="mt-3 text-lg font-medium">6-hour forecast error on the test period</p>
            <p className="mt-2 text-slate-400">October–December 2026: MAE 19.7 µg/m³ against 30.1 for persistence.</p>
          </div>
          <div className="rounded-2xl bg-slate-950 p-8 text-white">
            <p className="font-data text-5xl text-sky-300">−30%</p>
            <p className="mt-3 text-lg font-medium">On a fresh week no model had seen</p>
            <p className="mt-2 text-slate-400">13–19 December 2026: MAE 15.5 µg/m³ against 22.1 at 6 hours ahead.</p>
          </div>
        </div>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          {MODELS.map((m) => (
            <article key={m.tag} className="space-y-2 rounded-2xl border bg-card p-5">
              <span className="font-data rounded-md bg-secondary px-2 py-0.5 text-xs text-primary">{m.tag}</span>
              <h3 className="pt-2 font-semibold">{m.title}</h3>
              <p className="text-sm text-muted-foreground">{m.text}</p>
            </article>
          ))}
        </div>
      </div>
    </section>
  );
}

function Team() {
  return (
    <section id="team" className="mx-auto max-w-6xl scroll-mt-20 space-y-12 px-6 py-24">
      <SectionHeading eyebrow="Team" title="Who built it" text="Machine learning final project, December 2026." />
      <ul className="grid gap-6 sm:grid-cols-3">
        {TEAM.map((p) => (
          <li key={p.name} className="flex items-center gap-4 rounded-2xl border bg-card p-6">
            <span aria-hidden="true" className="font-data flex size-12 items-center justify-center rounded-full bg-secondary text-primary">
              {p.initials}
            </span>
            <span className="text-lg font-medium">{p.name}</span>
          </li>
        ))}
      </ul>
      <p className="text-muted-foreground">Supervisor: Adilet Yerkin</p>
    </section>
  );
}

function FinalCall() {
  return (
    <section className="bg-slate-950 text-white">
      <div className="mx-auto flex max-w-6xl flex-col items-start justify-between gap-6 px-6 py-16 md:flex-row md:items-center">
        <h2 className="text-3xl font-semibold tracking-tight text-balance">Check the air before your next walk</h2>
        <div className="flex flex-wrap gap-3">
          <a href="#/map" className={cn(cta, onDark.primary)}>
            Open the live map <ArrowRight aria-hidden="true" />
          </a>
          <a href="#/route" className={cn(cta, onDark.secondary)}>
            Plan a clean route
          </a>
        </div>
      </div>
    </section>
  );
}

export default function Landing() {
  const live = useLiveCity();
  return (
    <div className="min-h-dvh bg-background text-foreground">
      <a href="#main" className="sr-only rounded-md bg-white px-3 py-2 text-slate-950 focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-[60]">
        Skip to content
      </a>
      <header className="fixed inset-x-0 top-0 z-50 border-b border-white/10 bg-slate-950/80 backdrop-blur-lg">
        <nav aria-label="Main" className="mx-auto flex h-16 max-w-6xl items-center justify-between px-6">
          <a href="#/" className="text-xl font-semibold tracking-tight text-white">
            Almaty<span className="text-sky-400">Air</span>
          </a>
          <div className="flex items-center gap-6">
            <ul className="hidden items-center gap-6 md:flex">
              {NAV.map((n) => (
                <li key={n.href}>
                  <a href={n.href} className="text-sm text-slate-300 transition-colors duration-200 hover:text-white">
                    {n.label}
                  </a>
                </li>
              ))}
            </ul>
            <a href="#/map" className={cn(buttonVariants(), "h-10 cursor-pointer px-4", onDark.primary)}>
              Open the map
            </a>
          </div>
        </nav>
      </header>

      <main id="main">
        <Hero live={live} />
        <WhyItMatters stats={live.stats} />
        <Features />
        <HowItWorks />
        <Models />
        <Team />
        <FinalCall />
      </main>

      <footer className="border-t border-white/10 bg-slate-950 text-slate-400">
        <div className="mx-auto max-w-6xl space-y-2 px-6 py-10 text-sm">
          <p>
            Data: OpenAQ (AirGradient, Clarity, AirNow), Open-Meteo, ECMWF, Copernicus CAMS and ©{" "}
            <a href="https://www.openstreetmap.org/copyright" className="underline hover:text-white">OpenStreetMap contributors</a>.
          </p>
          <p>Forecasts are model estimates, not official air quality warnings.</p>
        </div>
      </footer>
    </div>
  );
}