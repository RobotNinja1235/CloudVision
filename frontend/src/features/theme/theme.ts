/**
 * The look of the product: bright, as it always was, or dark.
 *
 * The choice lives in one place - the `data-theme` attribute of `<html>` - and the stylesheet
 * (`styles/theme-dark.css`) reads it from there. Bright is the absence of the attribute, so a page that
 * was never switched is byte for byte the page it was before the dark theme existed.
 *
 * What a person chooses is remembered in the browser (`cloudvision.theme`), and a second open tab
 * follows the first. Nothing here asks the operating system what it prefers: the product starts bright
 * until somebody switches it, on every machine, and stays however it was left.
 *
 * A small store rather than React state, because three things have to agree - the attribute the
 * stylesheet reads, the browser's storage, and the switch in the header - and none of them is React's.
 * The inline script in `index.html` applies a remembered dark theme before the first paint; this module
 * applies it again when the application starts, so the two cannot drift.
 */

export type Theme = "light" | "dark";

export const THEME_STORAGE_KEY = "cloudvision.theme";

/** How long the cross-fade between the themes lasts, in milliseconds (the CSS holds the same figure). */
export const THEME_FADE_MS = 420;

type Listener = () => void;

const listeners = new Set<Listener>();
let watching = false;
let fadeTimer: number | undefined;

function isTheme(value: unknown): value is Theme {
  return value === "light" || value === "dark";
}

/** What the browser remembers, or null when nothing is stored or storage is not available. */
export function readStoredTheme(): Theme | null {
  try {
    const stored = window.localStorage.getItem(THEME_STORAGE_KEY);
    return isTheme(stored) ? stored : null;
  } catch {
    // Storage can be blocked or throw (private windows, site data off): the product is then bright.
    return null;
  }
}

function writeStoredTheme(theme: Theme): void {
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // The choice then lasts until the page is closed, which is all it can.
  }
}

/** The theme the page is drawn in right now. */
export function currentTheme(): Theme {
  return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
}

function notify(): void {
  for (const listener of listeners) {
    listener();
  }
}

/** Sets the attribute the stylesheet reads. Bright removes it: nothing is left behind. */
function paint(theme: Theme): void {
  if (theme === "dark") {
    document.documentElement.setAttribute("data-theme", "dark");
  } else {
    document.documentElement.removeAttribute("data-theme");
  }
}

/**
 * While the themes trade places every colour on the page eases from one to the other instead of
 * jumping, which is what makes the switch feel like one thing happening. The class that allows it is on
 * the page only for that moment: a hover or a focus ring must never be slowed down by it afterwards.
 */
function fade(): void {
  const root = document.documentElement;
  root.classList.add("theme-switching");
  window.clearTimeout(fadeTimer);
  fadeTimer = window.setTimeout(() => {
    root.classList.remove("theme-switching");
  }, THEME_FADE_MS + 80);
}

/** Where the new theme spreads from: the middle of the control that was pressed. */
export interface ThemeOrigin {
  x: number;
  y: number;
}

type ViewTransitionLike = { ready: Promise<void>; finished: Promise<void> };
type DocumentWithTransitions = Document & {
  startViewTransition?: (update: () => void) => ViewTransitionLike;
};

/**
 * Switches the theme, remembers it, and tells every listener.
 *
 * In a browser that can do it the new theme spreads over the page as a circle that grows from the
 * control that was pressed (a view transition, clipped to a circle); everywhere else - and in a page
 * with nothing to spread from - every colour eases from one theme to the other. Both end in exactly
 * the same page.
 */
export function setTheme(theme: Theme, origin?: ThemeOrigin): void {
  if (theme === currentTheme()) {
    writeStoredTheme(theme);
    return;
  }
  writeStoredTheme(theme);

  const transitions = document as DocumentWithTransitions;
  if (origin && typeof transitions.startViewTransition === "function") {
    const radius = Math.hypot(
      Math.max(origin.x, window.innerWidth - origin.x),
      Math.max(origin.y, window.innerHeight - origin.y),
    );
    const transition = transitions.startViewTransition(() => {
      paint(theme);
      notify();
    });
    void transition.ready
      .then(() => {
        document.documentElement.animate(
          {
            clipPath: [
              `circle(0px at ${origin.x}px ${origin.y}px)`,
              `circle(${radius}px at ${origin.x}px ${origin.y}px)`,
            ],
          },
          {
            duration: 620,
            easing: "cubic-bezier(0.22, 0.8, 0.3, 1)",
            pseudoElement: "::view-transition-new(root)",
          },
        );
      })
      .catch(() => undefined);
    return;
  }

  fade();
  paint(theme);
  notify();
}

/** The other theme. */
export function otherTheme(theme: Theme): Theme {
  return theme === "dark" ? "light" : "dark";
}

function onStorage(event: StorageEvent): void {
  if (event.key !== null && event.key !== THEME_STORAGE_KEY) {
    return;
  }
  // Another tab changed it (or cleared storage): follow, without writing back what it just wrote.
  const next = readStoredTheme() ?? "light";
  if (next !== currentTheme()) {
    fade();
    paint(next);
    notify();
  }
}

/**
 * Applies what the browser remembers and starts following the other tabs. Safe to call more than once.
 * The application calls it before it renders; the switch calls it too, so a page rendered without that
 * (a test, a story) is still in step with its storage.
 */
export function initTheme(): void {
  const stored = readStoredTheme();
  if (stored && stored !== currentTheme()) {
    paint(stored);
    notify();
  }
  if (!watching) {
    watching = true;
    window.addEventListener("storage", onStorage);
  }
}

export function subscribeToTheme(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
