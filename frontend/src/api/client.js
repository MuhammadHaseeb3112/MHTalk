import axios from "axios";

/**
 * Central HTTP client.
 *
 * - Base URL defaults to the Vite proxy (`/api/`); set VITE_API_URL to call a
 *   backend on another origin (for example http://localhost:8001/api/).
 * - Session security: the refresh token lives only in an HttpOnly cookie that
 *   JavaScript can never read; the short-lived access token is kept in memory
 *   (never in localStorage), so an XSS bug cannot steal a long-lived token.
 * - The access token is refreshed silently a minute before it expires, and on
 *   a 401 (once, sharing a single refresh between concurrent calls and between
 *   open tabs). If refreshing fails the session is cleared and listeners are
 *   notified.
 */

export const API_BASE = import.meta.env.VITE_API_URL || "/api/";
const REFRESH_URL = `${API_BASE.replace(/\/$/, "")}/accounts/token/refresh/`;
// Saved by app versions before 1.41; moved into the HttpOnly cookie once.
const LEGACY_KEYS = ["access_token", "refresh_token"];

let accessToken = "";
let refreshTimer = null;

function legacyRefreshToken() {
  try {
    return localStorage.getItem("refresh_token") || "";
  } catch {
    return "";
  }
}

function forgetLegacyTokens() {
  try {
    LEGACY_KEYS.forEach((key) => localStorage.removeItem(key));
  } catch {
    /* storage unavailable */
  }
}

/** Seconds until a JWT expires (0 when unknown/expired). */
function secondsLeft(token) {
  try {
    const payload = JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")));
    return Math.max(0, payload.exp - Date.now() / 1000);
  } catch {
    return 0;
  }
}

function scheduleSilentRefresh() {
  window.clearTimeout(refreshTimer);
  if (!accessToken) return;
  const wait = Math.max(5, secondsLeft(accessToken) - 60) * 1000;
  refreshTimer = window.setTimeout(() => {
    refreshAccessToken().catch(() => {
      /* the next API call or socket reconnect handles an expired session */
    });
  }, wait);
}

export const tokens = {
  get access() {
    return accessToken;
  },
  set({ access }) {
    if (!access) return;
    accessToken = access;
    forgetLegacyTokens();
    scheduleSilentRefresh();
  },
  clear() {
    accessToken = "";
    window.clearTimeout(refreshTimer);
    forgetLegacyTokens();
  },
};

const sessionListeners = new Set();
/** Subscribe to "session expired" events. Returns an unsubscribe function. */
export function onSessionExpired(listener) {
  sessionListeners.add(listener);
  return () => sessionListeners.delete(listener);
}

// withCredentials: send the refresh cookie when the API is on another origin.
const api = axios.create({ baseURL: API_BASE, withCredentials: true });

api.interceptors.request.use((config) => {
  const access = tokens.access;
  if (access && !config.skipAuth) config.headers.Authorization = `Bearer ${access}`;
  return config;
});

function postRefresh() {
  // Only an app from before 1.41 still has a refresh token in localStorage:
  // send it once so the server moves the session into the cookie.
  const legacy = legacyRefreshToken();
  return axios.post(REFRESH_URL, legacy ? { refresh: legacy } : {}, { withCredentials: true });
}

/** Run fn while holding a cross-tab lock, so two tabs never rotate the same cookie at once. */
function withRefreshLock(fn) {
  if (typeof navigator !== "undefined" && navigator.locks?.request) {
    return navigator.locks.request("mhtalk-token-refresh", fn);
  }
  return fn();
}

let refreshPromise = null;

/** Get a new access token from the refresh cookie. Concurrent callers share one request. */
export function refreshAccessToken() {
  if (!refreshPromise) {
    refreshPromise = withRefreshLock(async () => {
      let response;
      try {
        response = await postRefresh();
      } catch (error) {
        // Another tab may have rotated the cookie a moment earlier (browsers
        // without navigator.locks): try once more with the new cookie.
        if (error?.response?.status !== 401) throw error;
        await new Promise((resolve) => window.setTimeout(resolve, 400));
        response = await postRefresh();
      }
      tokens.set({ access: response.data.access });
      return response.data.access;
    }).finally(() => {
      refreshPromise = null;
    });
  }
  return refreshPromise;
}

/** Sign out on the server: revokes the refresh cookie's token and deletes the cookie. */
export function serverLogout() {
  return axios.post(`${API_BASE.replace(/\/$/, "")}/accounts/logout/`, {}, { withCredentials: true });
}

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const original = error.config || {};
    const status = error.response?.status;
    const isAuthCall = /accounts\/(login|register|logout|token\/refresh)\//.test(original.url || "");
    if (status === 401 && !original._retried && !isAuthCall) {
      original._retried = true;
      try {
        const access = await refreshAccessToken();
        original.headers = { ...(original.headers || {}), Authorization: `Bearer ${access}` };
        return api(original);
      } catch {
        tokens.clear();
        sessionListeners.forEach((listener) => listener());
      }
    }
    return Promise.reject(error);
  },
);

/** Turn any API error into one readable sentence for the UI. */
export function errorMessage(error, fallback = "Something went wrong. Please try again.") {
  const data = error?.response?.data;
  if (typeof data === "string" && data.length < 300 && !data.trim().startsWith("<")) return data;
  if (typeof data?.detail === "string") return data.detail;
  if (typeof data?.error === "string") return data.error;
  if (typeof data?.message === "string" && error?.response?.status >= 400) return data.message;
  if (data && typeof data === "object") {
    const parts = Object.entries(data).map(([field, value]) => {
      const text = Array.isArray(value) ? value.map(String).join(" ") : typeof value === "object" ? JSON.stringify(value) : String(value);
      return field === "non_field_errors" || field === "detail" ? text : `${field.replace(/_/g, " ")}: ${text}`;
    });
    if (parts.length) return parts.join(" ");
  }
  const code = error?.response?.status;
  if (code === 502 || code === 503 || code === 504) return "The server isn't reachable right now (it may be restarting). Please try again.";
  if (code >= 500) return `Server error (${code}). Please try again.`;
  if (code === 413) return "This file is too large to upload.";
  if (error?.response?.status === 403) return "You don't have permission to do that.";
  if (!error?.response) return "Can't reach the server. Check your connection.";
  return fallback;
}

/** Normalise list endpoints that may return arrays or paginated envelopes. */
export function asList(data) {
  if (Array.isArray(data)) return data;
  for (const key of ["results", "data", "items"]) {
    if (Array.isArray(data?.[key])) return data[key];
  }
  return [];
}

/** Absolute URL for media paths such as /media/chat/x.jpg. */
export function mediaUrl(path) {
  if (!path || typeof path !== "string") return "";
  if (/^(https?:|data:|blob:)/i.test(path)) return path;
  try {
    const base = new URL(API_BASE, window.location.origin);
    return `${base.origin}${path.startsWith("/") ? path : `/${path}`}`;
  } catch {
    return path;
  }
}

/** WebSocket URL for a path such as /ws/chat/inbox/. */
export function socketUrl(path) {
  const configured = import.meta.env.VITE_WS_URL;
  let origin;
  if (configured) {
    origin = configured.replace(/\/$/, "");
  } else {
    const base = new URL(API_BASE, window.location.origin);
    origin = `${base.protocol === "https:" ? "wss:" : "ws:"}//${base.host}`;
  }
  return `${origin}${path}?token=${encodeURIComponent(tokens.access)}`;
}

export default api;
