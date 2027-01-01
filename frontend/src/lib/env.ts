// Where the API is, and whether this is the local edition (see /local).
//
// NEXT_PUBLIC_* values are fixed when the app is built. The hosted site is built
// for one API address. The local edition is built once and runs on whichever port
// was free, so it uses the address the page was opened from.

export const LOCAL_MODE = process.env.NEXT_PUBLIC_LOCAL_MODE === "true";

// During prerendering there is no window; nothing is fetched then.
const LOCAL_ORIGIN = typeof window === "undefined" ? "http://localhost" : window.location.origin;

export const API_BASE = LOCAL_MODE ? LOCAL_ORIGIN : process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export const WS_BASE = LOCAL_MODE
  ? LOCAL_ORIGIN.replace(/^http/, "ws")
  : process.env.NEXT_PUBLIC_WS_URL || "ws://localhost:8000";
