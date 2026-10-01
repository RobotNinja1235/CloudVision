/**
 * The dashboard's inline icons.
 *
 * Inline SVG rather than an icon font or an emoji. An emoji renders in the
 * platform's own colour and shape - `🔗` is a grey-brown chain on Windows and a
 * blue one on macOS - so it cannot be part of a design that specifies a blue
 * mark, and it carries a text baseline that no amount of CSS aligns reliably.
 * A font would be a network asset for six glyphs.
 *
 * Every icon is `aria-hidden`: each one sits beside a heading that already says
 * what it means, and announcing "chain link, activities" would only add noise.
 * `currentColor` throughout, so a caller colours an icon by colouring its
 * container.
 *
 * The filter card's calendar and team glyphs are deliberately *not* here. They
 * decorate a control that belongs to the shared `TimeRangeSelector`, so putting
 * them in markup would mean editing a component four dashboards mount. They are
 * background images in `global.css`, scoped to `.change-filters`.
 */

interface IconProps {
  className?: string;
}

/** The page mark: two interlocking links, as on the reference title. */
export function LinkIcon({ className }: IconProps) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71" />
      <path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71" />
    </svg>
  );
}

/** The two timing panels are both about elapsed time. */
export function ClockIcon({ className }: IconProps) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.9"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5.4l3.4 2" />
    </svg>
  );
}

/** The composition panel: three bars of different heights. */
export function BarsIcon({ className }: IconProps) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="currentColor"
      aria-hidden="true"
      focusable="false"
    >
      <rect x="3" y="12" width="4.6" height="9" rx="1" />
      <rect x="9.7" y="7" width="4.6" height="14" rx="1" />
      <rect x="16.4" y="3" width="4.6" height="18" rx="1" />
    </svg>
  );
}

/** The disclosure marker on a Top table, and on the filter controls. */
export function ChevronIcon({ className }: IconProps) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M5 9l7 7 7-7" />
    </svg>
  );
}

/** Volume over time: a line that rises. */
export function TrendIcon({ className }: IconProps) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M3 17l5.5-5.5 4 4L21 7" />
      <path d="M15 7h6v6" />
    </svg>
  );
}

/** The records behind a figure: a ruled list. */
export function ListIcon({ className }: IconProps) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M9 6h12M9 12h12M9 18h12" />
      <circle cx="4.5" cy="6" r="1" />
      <circle cx="4.5" cy="12" r="1" />
      <circle cx="4.5" cy="18" r="1" />
    </svg>
  );
}

/** A distribution across a few categories: stacked layers. */
export function LayersIcon({ className }: IconProps) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.9"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M12 3 3 8l9 5 9-5z" />
      <path d="m3 13 9 5 9-5" />
    </svg>
  );
}
