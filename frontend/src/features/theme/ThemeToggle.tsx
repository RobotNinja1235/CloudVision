import { useTheme } from "./useTheme";

/**
 * The switch between the bright and the dark look of the product, in the header.
 *
 * A switch, not a button that changes label: one control whose state is the theme, so a screen reader
 * says "מצב כהה, מופעל" and the keyboard's Space does what it does on every switch. The two modes each
 * have their own mark - a sun for bright, a crescent for dark - and the knob carries the mark of the
 * mode the page is in, while the other mode's mark waits at the far end of the track as the place the
 * knob goes next. Where the browser can, the new theme spreads from the knob as a circle (see
 * `setTheme`); everywhere else it eases.
 *
 * Inline SVG, like the header's other marks: an emoji sun is a different picture on every platform.
 */

const SUN_RAYS =
  "M12 2.2v2.2M12 19.6v2.2M2.2 12h2.2M19.6 12h2.2M5.07 5.07l1.56 1.56M17.37 17.37l1.56 1.56M5.07 18.93l1.56-1.56M17.37 6.63l1.56-1.56";

function SunMark({ className }: { className: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      aria-hidden="true"
      focusable="false"
    >
      <circle cx="12" cy="12" r="4.4" fill="currentColor" />
      <path d={SUN_RAYS} />
    </svg>
  );
}

function MoonMark({ className }: { className: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="currentColor"
      stroke="currentColor"
      strokeWidth="1.4"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M20.4 14.9A8.7 8.7 0 1 1 9.1 3.6a7 7 0 0 0 11.3 11.3z" />
    </svg>
  );
}

export const THEME_SWITCH_LABEL = "מצב כהה";

export function ThemeToggle() {
  const { theme, toggle } = useTheme();
  const dark = theme === "dark";

  return (
    <button
      type="button"
      className="theme-toggle"
      role="switch"
      aria-checked={dark}
      aria-label={THEME_SWITCH_LABEL}
      title={dark ? "מעבר למצב בהיר" : "מעבר למצב כהה"}
      onClick={(event) => {
        const box = event.currentTarget.getBoundingClientRect();
        toggle({ x: box.left + box.width / 2, y: box.top + box.height / 2 });
      }}
    >
      <span className="theme-toggle__track" aria-hidden="true">
        <span className="theme-toggle__slot theme-toggle__slot--start">
          <SunMark className="theme-toggle__glyph" />
        </span>
        <span className="theme-toggle__slot theme-toggle__slot--end">
          <MoonMark className="theme-toggle__glyph" />
        </span>
        <span className="theme-toggle__knob">
          <SunMark className="theme-toggle__icon theme-toggle__icon--sun" />
          <MoonMark className="theme-toggle__icon theme-toggle__icon--moon" />
        </span>
      </span>
    </button>
  );
}
