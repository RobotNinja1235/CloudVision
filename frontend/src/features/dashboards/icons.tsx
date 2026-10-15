import type { ReactNode } from "react";

interface IconProps {
  className?: string;
}

/** Line icons, `currentColor`, `aria-hidden`: each sits beside a heading that names it. */
function Glyph({ className, children }: IconProps & { children: ReactNode }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {children}
    </svg>
  );
}

/** Object storage: a box - things kept whole, as they came. */
export function ObjectStorageIcon({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <path d="M12 3l8 4.4v9.2L12 21l-8-4.4V7.4L12 3z" />
      <path d="M4 7.4l8 4.5 8-4.5M12 11.9V21" />
    </Glyph>
  );
}

/** Block storage: a stack of disks. */
export function BlockStorageIcon({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <ellipse cx="12" cy="6" rx="7.5" ry="3" />
      <path d="M4.5 6v6c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3V6" />
      <path d="M4.5 12v6c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3v-6" />
    </Glyph>
  );
}

/** Memory: a RAM module with its pins. */
export function MemoryIcon({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <rect x="2.5" y="6.5" width="19" height="9" rx="1.6" />
      <path d="M6 10v2M10 10v2M14 10v2M18 10v2M6 15.5v3M10 15.5v3M14 15.5v3M18 15.5v3" />
    </Glyph>
  );
}

/** CPU: a chip with its legs. */
export function CpuIcon({ className }: IconProps) {
  return (
    <Glyph className={className}>
      <rect x="6.5" y="6.5" width="11" height="11" rx="1.8" />
      <rect x="9.5" y="9.5" width="5" height="5" rx="0.8" />
      <path d="M9.5 3v3.5M14.5 3v3.5M9.5 17.5V21M14.5 17.5V21M3 9.5h3.5M3 14.5h3.5M17.5 9.5H21M17.5 14.5H21" />
    </Glyph>
  );
}

/**
 * The one icon the three pages need that the shared set does not have: the information mark on the
 * Problems cards. Inline SVG and `currentColor`, like the rest, and `aria-hidden` because it sits
 * beside a heading that already says what the card is.
 */
export function InfoIcon({ className }: { className?: string }) {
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
      <path d="M12 11v5.2" />
      <circle cx="12" cy="7.8" r="0.6" fill="currentColor" />
    </svg>
  );
}
