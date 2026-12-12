/**
 * Browser error reporting (Sentry), switched on from the server.
 *
 * After the app has loaded, it asks /api/monitoring/config/ whether a
 * frontend DSN is configured (SENTRY_FRONTEND_DSN in .env.prod). Only then is
 * the Sentry SDK downloaded (a separate chunk, so the app stays small) and
 * started. Reports go to our own /api/monitoring/errors/ tunnel, so the
 * Content-Security-Policy needs no extra host and ad blockers don't drop them.
 * No personal data, cookies or message text is sent.
 */

let sentry = null;
const early = [];

export function reportError(error, context) {
  if (sentry) sentry.captureException(error, context ? { extra: context } : undefined);
  else if (early.length < 10) early.push([error, context]);
}

async function start() {
  let config;
  try {
    const response = await fetch("/api/monitoring/config/", { credentials: "omit" });
    if (!response.ok) return;
    config = await response.json();
  } catch {
    return;
  }
  if (!config?.sentry_dsn) return;
  const Sentry = await import("@sentry/react");
  Sentry.init({
    dsn: config.sentry_dsn,
    tunnel: "/api/monitoring/errors/",
    environment: config.environment || "production",
    release: config.release || undefined,
    sendDefaultPii: false,
    // Errors only: no performance tracing or session replay (privacy + size).
    tracesSampleRate: 0,
    beforeBreadcrumb(breadcrumb) {
      // Console and UI breadcrumbs can contain message text: keep navigation/HTTP only.
      return breadcrumb.category === "navigation" || breadcrumb.category === "fetch" || breadcrumb.category === "xhr"
        ? breadcrumb
        : null;
    },
  });
  sentry = Sentry;
  early.splice(0).forEach(([error, context]) => reportError(error, context));
}

export function initMonitoring() {
  window.addEventListener("error", (event) => {
    if (!sentry && event.error) reportError(event.error);
  });
  window.addEventListener("unhandledrejection", (event) => {
    if (!sentry) reportError(event.reason);
  });
  const later = window.requestIdleCallback || ((fn) => window.setTimeout(fn, 2000));
  later(() => {
    start();
  });
}
