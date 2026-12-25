import path from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// При разработке фронт работает на :5173, а запросы к API Vite пересылает на FastAPI (:8088,
// Docker или uvicorn). Для браузера фронт и бэк на одном адресе, поэтому CORS не нужен.
const API = process.env.ALMATYAIR_API || "http://127.0.0.1:8088";
const API_PATHS = ["/health", "/map", "/streets", "/route", "/evaluation", "/forecast", "/address-score", "/clusters", "/tiles"];

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // @ — короткий путь к src, например import { Button } from "@/components/ui/button"
  resolve: { alias: { "@": path.resolve(import.meta.dirname, "./src") } },
  server: { proxy: Object.fromEntries(API_PATHS.map((p) => [p, API])) },
});