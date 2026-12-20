import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { MantineProvider } from "@mantine/core";
import { Notifications } from "@mantine/notifications";
import App from "./App";
import { session } from "./api/client";
import { warmSignupMode } from "./lib/auth";
import { theme, cssVariablesResolver } from "./theme";
import "@fontsource-variable/inter-tight"; // Latin only; Hangul is covered by Pretendard below
import "pretendard/dist/web/variable/pretendardvariable-dynamic-subset.css";
import "@fontsource-variable/jetbrains-mono";
import "@mantine/core/styles.css";
import "@mantine/notifications/styles.css";
import "@mantine/dropzone/styles.css";
import "./styles.css"; // after Mantine — layout-only rules built on theme vars
import "./components/shell.css";

async function boot() {
  // The dev server uses a real API by default (vite proxy to :8000). The MSW mocks are loaded only
  // by `npm run dev:mock`.
  if (import.meta.env.DEV && import.meta.env.VITE_MOCK) {
    const { worker } = await import("./mocks/browser");
    await worker.start({ onUnhandledRequest: "bypass" });
  }

  // Signed out only: the login screen needs the policy before first paint to decide whether to
  // show the sign-up link. The wait is capped, so the screen appears even if the server is down.
  if (!session().token) await warmSignupMode();

  ReactDOM.createRoot(document.getElementById("root")!).render(
    <React.StrictMode>
      <MantineProvider
        theme={theme}
        cssVariablesResolver={cssVariablesResolver}
        defaultColorScheme="light"
      >
        <Notifications position="bottom-right" autoClose={5000} />
        <BrowserRouter basename={import.meta.env.BASE_URL}>
          <App />
        </BrowserRouter>
      </MantineProvider>
    </React.StrictMode>,
  );
}

boot();
