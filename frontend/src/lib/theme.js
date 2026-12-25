import { useEffect, useState } from "react";

// Dusk по умолчанию. Выбор темы общий для карты и сайта.
const KEY = "almatyair-theme";

function initial() {
  try {
    const saved = window.localStorage.getItem(KEY);
    if (saved === "light" || saved === "dark") return saved;
  } catch {
    // localStorage бывает недоступен (приватный режим) — используем тему по умолчанию
  }
  return "dark";
}

export function useTheme() {
  const [theme, setTheme] = useState(initial);

  useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle("dark", theme === "dark");
    root.style.colorScheme = theme;
    return () => {
      root.classList.remove("dark");
      root.style.colorScheme = "";
    };
  }, [theme]);

  function toggle() {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    try {
      window.localStorage.setItem(KEY, next);
    } catch {
      // не сохранилось — тема всё равно сменится до перезагрузки
    }
  }

  return [theme, toggle];
}
