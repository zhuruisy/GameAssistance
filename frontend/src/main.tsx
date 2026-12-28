import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { applyColorPalette, loadSavedColorPalette } from "./lib/colorPalettes";
import { isOverlayWindowUrl } from "./lib/tauriDesktop";
import OverlayRoot from "./overlay/OverlayApp";
import "./index.css";

applyColorPalette(loadSavedColorPalette(), { persist: false });

const rootElement = document.getElementById("root");
if (!rootElement) {
  throw new Error("Root element #root not found.");
}

const isOverlayMode = isOverlayWindowUrl();
if (isOverlayMode) {
  document.documentElement.classList.add("overlay-window");
}

createRoot(rootElement).render(
  <StrictMode>{isOverlayMode ? <OverlayRoot /> : <App />}</StrictMode>,
);
