/**
 * Coding mode's own light/dark setting: dark unless the user picks light, and
 * separate from the theme of the rest of the app. It lives on <html> so the
 * script in the root layout can set it before first paint.
 */
import { useSyncExternalStore } from "react";

export type CodeTheme = "dark" | "light";

export const CODE_THEME_KEY = "code.theme";
export const CODE_THEME_ATTR = "data-code-theme";

const read = (): CodeTheme =>
  document.documentElement.getAttribute(CODE_THEME_ATTR) === "light" ? "light" : "dark";

function subscribe(onChange: () => void) {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: [CODE_THEME_ATTR] });
  return () => observer.disconnect();
}

export function setCodeTheme(next: CodeTheme) {
  document.documentElement.setAttribute(CODE_THEME_ATTR, next);
  try {
    window.localStorage.setItem(CODE_THEME_KEY, next);
  } catch {
    /* it still applies until the page is closed */
  }
}

export function useCodeTheme(): CodeTheme {
  return useSyncExternalStore(subscribe, read, () => "dark");
}
