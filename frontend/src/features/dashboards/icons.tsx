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
