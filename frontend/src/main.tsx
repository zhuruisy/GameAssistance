import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { isOverlayWindowUrl } from "./lib/tauriDesktop";
import OverlayRoot from "./overlay/OverlayApp";
import "./index.css";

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
