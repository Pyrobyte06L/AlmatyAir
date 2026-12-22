import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// Шрифты ставим из npm, а не с Google Fonts: сайт работает и без интернета (например, на защите)
import "@fontsource/fira-sans/400.css";
import "@fontsource/fira-sans/500.css";
import "@fontsource/fira-sans/600.css";
import "@fontsource/fira-code/500.css";
import "leaflet/dist/leaflet.css";
import "./index.css";
import Root from "./Root.jsx";
import { TooltipProvider } from "@/components/ui/tooltip";
import { Toaster } from "@/components/ui/sonner";

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <TooltipProvider>
      <Root />
      <Toaster position="top-center" />
    </TooltipProvider>
  </StrictMode>,
);