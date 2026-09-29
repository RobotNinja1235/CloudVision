import { useEffect, useRef, type PointerEvent, type ReactNode } from "react";

/**
 * A faint blue glow that follows the mouse across the board.
 *
 * Decoration only, and built so it can never get in the way:
 *
 * - the glow is a CSS layer with `pointer-events: none`, so every card, button
 *   and scrollbar underneath receives its clicks exactly as before;
 * - the pointer position is written straight into two CSS custom properties,
 *   once per animation frame - no React state, so moving the mouse never
 *   re-renders the board;
 * - touch input is ignored: a glow under a finger is hidden by the finger and
 *   would linger after it lifts.
 *
 * One wrapper serves the week, multi-week, day and month views alike.
 */
export function BoardSpotlight({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const frame = useRef(0);

  useEffect(() => () => cancelAnimationFrame(frame.current), []);

  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    if (event.pointerType === "touch") return;
    const element = ref.current;
    if (!element) return;
    const bounds = element.getBoundingClientRect();
    const x = event.clientX - bounds.left;
    const y = event.clientY - bounds.top;
    cancelAnimationFrame(frame.current);
    frame.current = requestAnimationFrame(() => {
      element.style.setProperty("--spot-x", `${x}px`);
      element.style.setProperty("--spot-y", `${y}px`);
      element.dataset.spotlight = "on";
    });
  };

  const onPointerLeave = () => {
    cancelAnimationFrame(frame.current);
    if (ref.current) delete ref.current.dataset.spotlight;
  };

  return (
    <div
      ref={ref}
      className="coord-spotlight"
      onPointerMove={onPointerMove}
      onPointerLeave={onPointerLeave}
    >
      {children}
    </div>
  );
}
