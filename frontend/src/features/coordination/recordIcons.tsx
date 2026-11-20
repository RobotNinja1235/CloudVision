import type { ReactNode } from "react";

/**
 * The record's inline icons: `currentColor`, `aria-hidden`, each beside words that
 * already say what it means. Drawn on a 24-unit grid with a 1.8 stroke.
 */

function Svg({ className, children }: { className?: string; children: ReactNode }) {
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

type IconProps = { className?: string };

export const TeamIcon = ({ className }: IconProps) => (
  <Svg className={className}>
    <circle cx="9" cy="8" r="3.2" />
    <path d="M3.5 19a5.5 5.5 0 0 1 11 0" />
    <path d="M16.5 6.6a3 3 0 0 1 0 5.8M17.5 14.6A5.5 5.5 0 0 1 21 19" />
  </Svg>
);

/** Stacked layers: the essence of the activity. */
export const LayersIcon = ({ className }: IconProps) => (
  <Svg className={className}>
    <path d="M12 3 3 8l9 5 9-5-9-5Z" />
    <path d="m3 12.5 9 5 9-5M3 17l9 5 9-5" />
  </Svg>
);

/** A cloud with a gear: the service that runs and serves the customers. */
export const ServiceIcon = ({ className }: IconProps) => (
  <Svg className={className}>
    <path d="M7 18.5a4.5 4.5 0 0 1-.6-8.96A6 6 0 0 1 17.8 8.6 4.95 4.95 0 0 1 17 18.5" />
    <circle cx="12" cy="15.5" r="1.9" />
    <path d="M12 11.6v1.2M12 18.2v1.2M8.6 13.5l1 .6M14.4 16.9l1 .6M8.6 17.5l1-.6M14.4 14.1l1-.6" />
  </Svg>
);

export const StatusIcon = ({ className }: IconProps) => (
  <Svg className={className}>
    <path d="M5 21V4" />
    <path d="M5 4.5h11l-2 4 2 4H5" />
  </Svg>
);

export const TypeIcon = ({ className }: IconProps) => (
  <Svg className={className}>
    <path d="M3 12V4h8l10 10-8 8L3 12Z" />
    <circle cx="7.5" cy="8.5" r="1.3" />
  </Svg>
);

export const HistoryIcon = ({ className }: IconProps) => (
  <Svg className={className}>
    <path d="M3.5 12a8.5 8.5 0 1 0 2.6-6.1" />
    <path d="M3 4.5v4.2h4.2" />
    <path d="M12 7.5V12l3 2" />
  </Svg>
);

/** A bolt: what the activity does to the service. */
export const ImpactIcon = ({ className }: IconProps) => (
  <Svg className={className}>
    <path d="M13 2.5 4.5 13.5H11l-1 8 8.5-11H12l1-8Z" />
  </Svg>
);

/** A rack of servers: where the activity reaches. */
export const SitesIcon = ({ className }: IconProps) => (
  <Svg className={className}>
    <rect x="3" y="3.5" width="18" height="7" rx="1.6" />
    <rect x="3" y="13.5" width="18" height="7" rx="1.6" />
    <path d="M7 7h.01M7 17h.01M11 7h6M11 17h6" />
  </Svg>
);

export const ClockIcon = ({ className }: IconProps) => (
  <Svg className={className}>
    <circle cx="12" cy="12" r="8.5" />
    <path d="M12 7.5V12l3 2" />
  </Svg>
);

export const PaperclipIcon = ({ className }: IconProps) => (
  <Svg className={className}>
    <path d="m20 11-8.5 8.5a5 5 0 0 1-7-7L13 4a3.3 3.3 0 0 1 4.7 4.7l-8.5 8.5a1.6 1.6 0 0 1-2.3-2.3l7.8-7.8" />
  </Svg>
);

/** Four-pointed sparkle - the mark of something a model made. */
export const SparkleIcon = ({ className }: IconProps) => (
  <svg className={className} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
    <path
      d="M12 2.5c.7 5.2 3.8 8.3 9 9-5.2.7-8.3 3.8-9 9-.7-5.2-3.8-8.3-9-9 5.2-.7 8.3-3.8 9-9Z"
      fill="currentColor"
    />
  </svg>
);

export const ExternalIcon = ({ className }: IconProps) => (
  <Svg className={className}>
    <path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" />
  </Svg>
);
