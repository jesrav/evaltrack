import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { initTheme } from "./components/ThemeToggle";
import { FileUrlContext, resolveFromServer } from "./files";
import "./index.css";

initTheme();

const root = document.getElementById("root");
if (!root) throw new Error("missing #root in index.html");
createRoot(root).render(
  <StrictMode>
    <FileUrlContext.Provider value={resolveFromServer}>
      <App />
    </FileUrlContext.Provider>
  </StrictMode>,
);
