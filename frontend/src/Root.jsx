import { useEffect, useState } from "react";
import App from "@/App";
import Landing from "@/pages/Landing";

// Что показать по адресу: #/map, #/route, #/place, #/quality — сервис на этой вкладке,
// всё остальное (#/, пустой адрес, якоря вроде #how) — лицевая страница
const TABS = ["map", "route", "place", "quality"];

function readTab() {
  const match = window.location.hash.match(/^#\/([a-z]+)/);
  return match && TABS.includes(match[1]) ? match[1] : null;
}

export default function Root() {
  const [tab, setTab] = useState(readTab);

  useEffect(() => {
    const sync = () => setTab(readTab());
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, []);

  if (!tab) return <Landing />;
  return <App tab={tab} onTabChange={(next) => { window.location.hash = `#/${next}`; }} />;
}