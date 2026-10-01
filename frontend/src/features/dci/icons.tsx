import type { ReactNode } from "react";

import type { DciLineState, DciPairState } from "@/types/dci";

/**
 * The DCI page's inline icons.
 *
 * Inline SVG in `currentColor`, like the rest of the product: a caller colours
 * an icon by colouring its container, and no glyph depends on a platform emoji
 * font. Every icon is `aria-hidden` - each sits beside words that already say
 * what it means.
 *
 * The state glyphs exist so a state is never carried by colour alone. Each has
 * a distinct *shape* - a tick, a half-filled disc, a warning triangle, a cross,
 * a dashed ring - so the five read apart in greyscale and to a reader who cannot
 * tell red from green, with the state's name written beside them regardless.
 */

interface IconProps {
  className?: string;
}

function Svg({ className, children }: IconProps & { children: ReactNode }) {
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
      {children}
    </svg>
  );
}

/** Three connected nodes: the page mark. */
export function TopologyIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <circle cx="12" cy="5" r="2.6" />
      <circle cx="5" cy="18" r="2.6" />
      <circle cx="19" cy="18" r="2.6" />
      <path d="M10.7 7.3 6.4 15.6M13.3 7.3l4.3 8.3M7.6 18h8.8" />
    </Svg>
  );
}

/**
 * A circuit between two data centres: a ring at each end and a line that runs
 * both ways between them.
 *
 * It replaces the double-headed arrow the page used between two names. An arrow
 * says "to", and a circuit is not a direction: it is two places and the link that
 * joins them, with traffic in both. The rings are the places - each with a dot in
 * it, like a node on a network diagram - and the heads on the line say both ways
 * without choosing one. Symmetric, so it reads the same in a right-to-left row.
 */
export function PairGlyph({ className }: IconProps) {
  return (
    <svg
      className={className}
      viewBox="0 0 40 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <circle cx="6" cy="8" r="4" />
      <circle cx="6" cy="8" r="1.2" fill="currentColor" stroke="none" />
      <circle cx="34" cy="8" r="4" />
      <circle cx="34" cy="8" r="1.2" fill="currentColor" stroke="none" />
      <path d="M11 8h18" />
      <path d="M14.2 5.2 11.2 8l3 2.8" />
      <path d="M25.8 5.2 28.8 8l-3 2.8" />
    </svg>
  );
}

/** A data-centre building, for a site card. */
export function SiteIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <rect x="4" y="3.5" width="16" height="17" rx="1.6" />
      <path d="M8 7.5h2M14 7.5h2M8 11h2M14 11h2M8 14.5h2M14 14.5h2M10.5 20.5v-3h3v3" />
    </Svg>
  );
}

export function CloseIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <path d="M6 6l12 12M18 6 6 18" />
    </Svg>
  );
}

export function ChartIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <path d="M4 19h16" />
      <path d="M7 16v-4M11 16V8M15 16v-6M19 16V5" />
    </Svg>
  );
}

export function MapIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <path d="M9 4 3.5 6v14L9 18l6 2 5.5-2V4L15 6 9 4z" />
      <path d="M9 4v14M15 6v14" />
    </Svg>
  );
}

export function ListIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <path d="M9 6h11M9 12h11M9 18h11" />
      <circle cx="4.5" cy="6" r="1" />
      <circle cx="4.5" cy="12" r="1" />
      <circle cx="4.5" cy="18" r="1" />
    </Svg>
  );
}

export function ClockIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.5V12l3 2" />
    </Svg>
  );
}

/** A watching eye: how much of the range anyone was looking at. */
export function EyeIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <path d="M2.8 12S6.2 5.5 12 5.5 21.2 12 21.2 12 17.8 18.5 12 18.5 2.8 12 2.8 12z" />
      <circle cx="12" cy="12" r="2.8" />
    </Svg>
  );
}

/** A pulse line: how often, and how hard, something happened. */
export function PulseIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <path d="M3 12.5h3.6l2.2-6 3.6 12 2.4-6H21" />
    </Svg>
  );
}

/** A padlock: a measurement the source does not give us. */
export function LockIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <rect x="5" y="10.5" width="14" height="9.5" rx="2" />
      <path d="M8.2 10.5V8a3.8 3.8 0 0 1 7.6 0v2.5" />
    </Svg>
  );
}

/** One glyph per state, shaped apart so colour is never the only signal. */
export function StateGlyph({
  state,
  className,
}: {
  state: DciPairState | DciLineState;
  className?: string;
}) {
  switch (state) {
    case "HEALTHY":
    case "UP":
      return (
        <Svg className={className}>
          <circle cx="12" cy="12" r="9" />
          <path d="m8 12.3 2.7 2.7L16.2 9.5" />
        </Svg>
      );
    case "PARTIAL":
      return (
        <Svg className={className}>
          <circle cx="12" cy="12" r="9" />
          <path d="M12 3a9 9 0 0 1 0 18z" fill="currentColor" stroke="none" />
        </Svg>
      );
    case "AT_RISK":
      // A triangle, not a circle: the only state whose outline differs, because
      // it is the one that asks for action before anything has failed.
      return (
        <Svg className={className}>
          <path d="M12 3.6 21.2 19.4H2.8z" />
          <path d="M12 9.8v4.2M12 16.9h.01" />
        </Svg>
      );
    case "CRITICAL":
    case "DOWN":
      return (
        <Svg className={className}>
          <circle cx="12" cy="12" r="9" />
          <path d="m9 9 6 6M15 9l-6 6" />
        </Svg>
      );
    case "UNKNOWN":
      return (
        <Svg className={className}>
          <circle cx="12" cy="12" r="9" strokeDasharray="3.2 2.6" />
          <path d="M9.8 9.6a2.3 2.3 0 1 1 3.3 2.1c-.7.4-1.1.9-1.1 1.7M12 16.6h.01" />
        </Svg>
      );
  }
}
