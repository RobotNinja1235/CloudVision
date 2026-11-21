import { Fragment } from "react";

import { KEY_LINE } from "./jsonText";

/**
 * The small things the sources window is drawn from, shared by the three of its categories
 * (ServiceNow, Grafana, Postgres DB): its marks, and the answer of a request laid out as JSON. How a
 * time and a count are written is `queriesFormat`, and the button that copies is `useCopy`.
 *
 * Nothing here knows a source. It was part of the ServiceNow list until the window had more than one
 * category (the owner, 2026-11-21).
 */

// --- marks -------------------------------------------------------------------------------------

export interface IconProps {
  className?: string;
}

export function Svg({ className, children }: IconProps & { children: React.ReactNode }) {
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

export function CopyIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <rect x="9" y="9" width="11" height="11" rx="2.2" />
      <path d="M5 15V6.2C5 5.5 5.5 5 6.2 5H15" />
    </Svg>
  );
}

export function CheckIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <path d="M5 12.5l4.5 4.5L19 7.5" />
    </Svg>
  );
}

export function ChevronIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <path d="M6 9.5l6 6 6-6" />
    </Svg>
  );
}

export function RefreshIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <path d="M20 11a8 8 0 1 0-2.3 5.7" />
      <path d="M20 5v6h-6" />
    </Svg>
  );
}

export function DownloadIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <path d="M12 4v10.5" />
      <path d="M7.6 10.4l4.4 4.4 4.4-4.4" />
      <path d="M5 19.2h14" />
    </Svg>
  );
}

/**
 * A console: a window with a prompt in it. Not the chain of the link beside it (that opens the
 * instance) and not the cylinder of the popup (that is where the data lives) - this one is the
 * request itself, the thing typed and sent.
 */
export function QueryIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <rect x="3" y="4.5" width="18" height="15" rx="2.6" />
      <path d="M3 9.5h18" />
      <path d="M7.4 13l2.5 1.9-2.5 1.9" />
      <path d="M12.6 16.8h4" />
    </Svg>
  );
}

/** A table: a grid with a header row. The mark of the database's button - what is in it is tables. */
export function TablesIcon({ className }: IconProps) {
  return (
    <Svg className={className}>
      <rect x="3.5" y="4.5" width="17" height="15" rx="2.4" />
      <path d="M3.5 9.8h17" />
      <path d="M3.5 14.7h17" />
      <path d="M9.4 9.8v9.7" />
    </Svg>
  );
}

/** A database cylinder, as the header's own mark draws it (`DatabaseIcon` of the popup). */
export function DatabaseMark({ className }: IconProps) {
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
      <ellipse cx="12" cy="5.6" rx="7.4" ry="2.9" />
      <path d="M4.6 5.6v12.8c0 1.6 3.3 2.9 7.4 2.9s7.4-1.3 7.4-2.9V5.6" />
      <path d="M4.6 12c0 1.6 3.3 2.9 7.4 2.9s7.4-1.3 7.4-2.9" />
    </svg>
  );
}

// --- an answer, as JSON -------------------------------------------------------------------------

/** The answer, indented, with the name of each member marked. */
export function Json({ text }: { text: string }) {
  const lines = text.split("\n");
  return (
    <>
      {lines.map((line, index) => {
        const member = KEY_LINE.exec(line);
        return (
          <Fragment key={index}>
            {member ? (
              <>
                {member[1]}
                <span className="sn-json__key">{member[2]}</span>
                {member[3]}
                {member[4]}
              </>
            ) : (
              line
            )}
            {index < lines.length - 1 ? "\n" : null}
          </Fragment>
        );
      })}
    </>
  );
}
