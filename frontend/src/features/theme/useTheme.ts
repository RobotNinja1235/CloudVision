import { useCallback, useEffect, useSyncExternalStore } from "react";

import {
  currentTheme,
  initTheme,
  otherTheme,
  setTheme,
  subscribeToTheme,
  type Theme,
  type ThemeOrigin,
} from "./theme";

/** The theme the page is drawn in, and the ways to change it. Re-renders when any tab changes it. */
export function useTheme(): {
  theme: Theme;
  choose: (theme: Theme, origin?: ThemeOrigin) => void;
  toggle: (origin?: ThemeOrigin) => void;
} {
  const theme = useSyncExternalStore(subscribeToTheme, currentTheme, () => "light" as const);

  useEffect(() => {
    initTheme();
  }, []);

  const toggle = useCallback((origin?: ThemeOrigin) => {
    setTheme(otherTheme(currentTheme()), origin);
  }, []);

  return { theme, choose: setTheme, toggle };
}
