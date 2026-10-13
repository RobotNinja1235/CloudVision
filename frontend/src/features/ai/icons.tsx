import type { ReactNode, SVGProps } from "react";

/**
 * The AI page's icons, drawn once.
 *
 * Inline SVG on `currentColor`, so an icon takes the colour of the text it sits beside and needs no
 * image request - the product runs without an internet connection, and a glyph from an icon font
 * or a CDN is a file that may not be there. Every one is decorative: the control that carries it
 * has a name of its own, so the icon is hidden from assistive technology.
 *
 * Directional icons (a chevron, a paper plane) are drawn for right-to-left reading, since that is
 * the only direction this page is read in: "forward" points left.
 */

type IconProps = Omit<SVGProps<SVGSVGElement>, "children">;

function Icon({ children, ...props }: IconProps & { children: ReactNode }) {
  return (
    <svg
      viewBox="0 0 24 24"
      width="1em"
      height="1em"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      {...props}
    >
      {children}
    </svg>
  );
}

/** The assistant: a four-pointed spark with a small one beside it. */
export function SparkIcon(props: IconProps) {
  return (
    <Icon {...props} fill="currentColor" stroke="none">
      <path d="M11 3l1.9 5.4L18.3 10.3l-5.4 1.9L11 17.6l-1.9-5.4L3.7 10.3l5.4-1.9L11 3z" />
      <path d="M18.5 14.5l.9 2.4 2.4.9-2.4.9-.9 2.4-.9-2.4-2.4-.9 2.4-.9.9-2.4z" />
    </Icon>
  );
}

export function UserIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="12" cy="8" r="3.6" />
      <path d="M4.8 20.2c.9-3.7 3.7-5.6 7.2-5.6s6.3 1.9 7.2 5.6" />
    </Icon>
  );
}

export function TeamIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="9" cy="8.2" r="3.2" />
      <path d="M3 20c.6-3.3 3-5.1 6-5.1s5.4 1.8 6 5.1" />
      <path d="M15.6 5.3a3.2 3.2 0 0 1 0 6.1" />
      <path d="M17.6 15.2c2 .6 3.5 2.3 3.9 4.8" />
    </Icon>
  );
}

export function AlertIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M12 3.6l9.4 16.2H2.6L12 3.6z" />
      <path d="M12 10v4.4" />
      <path d="M12 17.4h.01" />
    </Icon>
  );
}

export function InfoIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v5.2" />
      <path d="M12 7.8h.01" />
    </Icon>
  );
}

export function CloudIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M7.2 18.5a4.3 4.3 0 0 1-.7-8.5 6 6 0 0 1 11.5 1.4 3.6 3.6 0 0 1-.6 7.1H7.2z" />
    </Icon>
  );
}

export function DocumentIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M14 3H7.5A1.5 1.5 0 0 0 6 4.5v15A1.5 1.5 0 0 0 7.5 21h9a1.5 1.5 0 0 0 1.5-1.5V7l-4-4z" />
      <path d="M14 3v4h4" />
      <path d="M9 12.5h6M9 16h6" />
    </Icon>
  );
}

export function DatabaseIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <ellipse cx="12" cy="6" rx="7" ry="2.8" />
      <path d="M5 6v6c0 1.5 3.1 2.8 7 2.8s7-1.3 7-2.8V6" />
      <path d="M5 12v6c0 1.5 3.1 2.8 7 2.8s7-1.3 7-2.8v-6" />
    </Icon>
  );
}

export function BookIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15.5H6.5A2.5 2.5 0 0 0 4 21V5.5z" />
      <path d="M4 18.5A2.5 2.5 0 0 1 6.5 16H20" />
    </Icon>
  );
}

/** What the sources of an answer are, stacked: the layers the answer stands on. */
export function LayersIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M12 3.5l8.5 4.6-8.5 4.6-8.5-4.6L12 3.5z" />
      <path d="M3.5 12.2l8.5 4.6 8.5-4.6" />
      <path d="M3.5 16.4l8.5 4.6 8.5-4.6" />
    </Icon>
  );
}

/** A ship's wheel: the Kubernetes mark, kept to its outline. */
export function HelmIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="12" cy="12" r="2.4" />
      <circle cx="12" cy="12" r="7.4" />
      <path d="M12 2.8v4M12 17.2v4M2.8 12h4M17.2 12h4M5.5 5.5l2.8 2.8M15.7 15.7l2.8 2.8M18.5 5.5l-2.8 2.8M8.3 15.7l-2.8 2.8" />
    </Icon>
  );
}

export function ChatIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M20.5 11.6a8 8 0 0 1-11.7 7.1L3.8 20l1.3-4.4a8 8 0 1 1 15.4-4z" />
    </Icon>
  );
}

export function SearchIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <circle cx="11" cy="11" r="6.6" />
      <path d="M20.2 20.2l-4.6-4.6" />
    </Icon>
  );
}

export function PlusIcon(props: IconProps) {
  return (
    <Icon {...props} strokeWidth="2.2">
      <path d="M12 5v14M5 12h14" />
    </Icon>
  );
}

/** Forward, in a right-to-left page: it points left. */
export function ChevronIcon(props: IconProps) {
  return (
    <Icon {...props} strokeWidth="2.2">
      <path d="M14.5 5.5L8 12l6.5 6.5" />
    </Icon>
  );
}

export function MoreIcon(props: IconProps) {
  return (
    <Icon {...props} fill="currentColor" stroke="none">
      <circle cx="12" cy="5.5" r="1.7" />
      <circle cx="12" cy="12" r="1.7" />
      <circle cx="12" cy="18.5" r="1.7" />
    </Icon>
  );
}

/** A paper plane, pointing the way a right-to-left sentence ends: to the left. */
export function SendIcon(props: IconProps) {
  return (
    <Icon {...props}>
      <path d="M21.2 3.3L2.6 10.4l7.2 3 3 7.2 8.4-17.3z" transform="matrix(-1 0 0 1 24 0)" />
      <path d="M9.8 13.4l5.3-5.3" transform="matrix(-1 0 0 1 24 0)" />
    </Icon>
  );
}
