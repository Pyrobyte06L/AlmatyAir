import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import App from "@/App";
import Landing, { PAGES } from "@/pages/Landing";

// Что показать по адресу:
//   #/map, #/route, #/place, #/quality — сервис на этой вкладке;
//   #/how, #/team — страницы сайта (How it works и Team);
//   всё остальное (#/, пустой адрес) — главная с живым прогнозом
const TABS = ["map", "route", "place", "quality"];
const PAGE_IDS = PAGES.map((p) => p.id);
// Старые адреса разделов: раньше каждый был отдельной страницей
const ALIASES = { why: "forecast", tools: "how", method: "how", results: "how" };

function readRoute() {
  const match = window.location.hash.match(/^#\/([a-z]+)/);
  const name = match?.[1];
  if (name && TABS.includes(name)) return { kind: "app", tab: name };
  const page = ALIASES[name] ?? name;
  return { kind: "landing", page: PAGE_IDS.includes(page) ? page : "forecast" };
}

const reducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

export default function Root() {
  const [route, setRoute] = useState(readRoute);
  const current = useRef(route);
  current.current = route;

  useEffect(() => {
    const sync = () => {
      const next = readRoute();
      const prev = current.current;
      const between = prev.kind === "landing" && next.kind === "landing" && prev.page !== next.page;
      // Переход между разделами сайта — сдвиг страницы вбок, в сторону выбранной вкладки.
      // View Transitions есть в Chrome, Edge и Safari 18; без них страница просто въезжает (см. landing.css)
      if (between) {
        const forward = PAGE_IDS.indexOf(next.page) > PAGE_IDS.indexOf(prev.page);
        document.documentElement.dataset.navDir = forward ? "forward" : "back";
        if (document.startViewTransition && !reducedMotion()) {
          document.startViewTransition(() => flushSync(() => setRoute(next)));
          return;
        }
      }
      setRoute(next);
    };
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, []);

  if (route.kind === "landing") return <Landing page={route.page} />;
  return <App tab={route.tab} onTabChange={(next) => { window.location.hash = `#/${next}`; }} />;
}
