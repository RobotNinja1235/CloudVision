import type { ReactNode } from "react";

import { bidiDir } from "./bidi";

/**
 * A piece of free text written the way its script reads (see `bidi.ts`): Hebrew - or Hebrew with
 * English names in it - right to left, English from its first character. A text that is not a
 * string (a number, a node) is drawn as it is, in the page's direction.
 */
export function BidiText({
  children,
  className,
  title,
}: {
  children?: ReactNode;
  className?: string;
  title?: string;
}) {
  return (
    <span
      className={className}
      title={title}
      dir={bidiDir(typeof children === "string" ? children : null)}
    >
      {children}
    </span>
  );
}
