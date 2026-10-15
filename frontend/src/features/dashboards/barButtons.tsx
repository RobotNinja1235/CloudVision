import { useLayoutEffect, useMemo, useRef, type MutableRefObject } from "react";

/**
 * The bars of the dashboards' charts, as buttons, and the one geometry they are all drawn in.
 */

/**
 * The one bar geometry every chart in the product draws: an 18px bar in a 30px row. A bar thicker
 * than this next to a 12-character team name read as a slab, and charts that each chose their own
 * size could not be read side by side. Pages do not pass their own.
 */
export const BAR_SIZE = 18;
export const ROW_HEIGHT = 30;

/** What a clickable bar says it opens, for the screen reader. */
const OPENS = "פתיחת הרשומות";

/** The drawn bar's geometry, as the charting library hands it to a custom shape. */
interface BarGeometry {
  x: number;
  y: number;
  width: number;
  height: number;
  fill?: string;
  /** The datum's position in the chart's data - the one reliable way to know which bar this is. */
  index?: number;
  payload?: { label?: string };
}

/** What a bar is called and says, for the screen reader. */
export interface BarName {
  label: string;
  text: string;
}

/**
 * The newest value of something, readable from a component that must not be re-created.
 *
 * A shape the charting library draws is a component, and a *new* component each render is a new
 * element: the browser's pointer-down on a bar and its pointer-up would land on two different
 * nodes whenever the page re-rendered in between (a tooltip following the pointer does exactly
 * that), and the click would be lost. So the shapes below are made once and read the data and the
 * handler at the moment they draw or are pressed.
 */
function useLatest<T>(value: T): MutableRefObject<T> {
  const latest = useRef(value);
  useLayoutEffect(() => {
    latest.current = value;
  });
  return latest;
}

function press(event: { key: string; preventDefault: () => void }, open: () => void) {
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    open();
  }
}

/**
 * A bar that is also a button: the same rectangle, wrapped so it takes focus, answers Enter and
 * Space, and says what it opens. The ring is drawn by the stylesheet around the rectangle.
 * Undefined - a plain bar - when the chart has nowhere to go.
 */
export function useBarShape(
  bars: readonly BarName[],
  onSelect: ((index: number) => void) | undefined,
) {
  const latest = useLatest({ bars, onSelect });
  const interactive = onSelect !== undefined;
  return useMemo(() => {
    if (!interactive) return undefined;
    return function ClickableBar(props: unknown) {
      const { x, y, width, height, fill, index: position, payload } = props as BarGeometry;
      const { bars: named, onSelect: select } = latest.current;
      const index =
        typeof position === "number"
          ? position
          : Math.max(
              0,
              named.findIndex((bar) => bar.label === payload?.label),
            );
      const bar = named[index];
      const open = () => select?.(index);
      return (
        <g
          className="ops-bar-button"
          role="button"
          tabIndex={0}
          aria-label={`${bar?.label ?? ""}: ${bar?.text ?? ""}. ${OPENS}`}
          onClick={open}
          onKeyDown={(event) => press(event, open)}
        >
          <rect x={x} y={y} width={Math.max(0, width)} height={height} fill={fill} />
        </g>
      );
    };
  }, [interactive, latest]);
}

/**
 * One coloured segment of a stacked bar, as a button: one shape per category, keyed by it, each
 * focusable, answering Enter and Space, saying which team and which category it opens. A segment
 * with no width (a category the team has none of) draws nothing and is not a button.
 */
export function useSegmentShapes(
  teamLabels: readonly string[],
  categories: readonly { key: string; label: string }[],
  onSelect: ((teamIndex: number, categoryKey: string) => void) | undefined,
) {
  const latest = useLatest({ teamLabels, categories, onSelect });
  const interactive = onSelect !== undefined;
  const keys = categories.map((category) => category.key).join("\u0000");
  return useMemo(() => {
    const shapes: Record<string, (props: unknown) => React.ReactElement> = {};
    if (!interactive) return shapes;
    for (const key of keys.split("\u0000")) {
      shapes[key] = function ClickableSegment(props: unknown) {
        const { x, y, width, height, fill, index: position, payload } = props as BarGeometry;
        if (!(width > 0)) return <g />;
        const { teamLabels: teams, categories: all, onSelect: select } = latest.current;
        const index =
          typeof position === "number"
            ? position
            : Math.max(
                0,
                teams.findIndex((label) => label === payload?.label),
              );
        const category = all.find((item) => item.key === key)?.label ?? key;
        const open = () => select?.(index, key);
        return (
          <g
            className="ops-bar-button"
            role="button"
            tabIndex={0}
            aria-label={`${teams[index] ?? ""}: ${category}. ${OPENS}`}
            onClick={open}
            onKeyDown={(event) => press(event, open)}
          >
            <rect x={x} y={y} width={width} height={height} fill={fill} />
          </g>
        );
      };
    }
    return shapes;
  }, [interactive, keys, latest]);
}

/** What recharts hands a custom axis tick. */
interface TickProps {
  x?: number | string;
  y?: number | string;
  index?: number;
  textAnchor?: "start" | "middle" | "end" | "inherit";
  payload?: { value?: string | number };
}

/**
 * The names on a chart's category axis - a team's, a project's - as buttons: pressing one opens the
 * same list its bar opens, so the name and the bar are one target. Made once, like the shapes, and
 * undefined (the plain label) when the chart has nowhere to go.
 */
export function useAxisTick(onSelect: ((index: number) => void) | undefined) {
  const latest = useLatest(onSelect);
  const interactive = onSelect !== undefined;
  return useMemo(() => {
    if (!interactive) return undefined;
    return function ClickableTick(props: TickProps) {
      const { x = 0, y = 0, index = 0, textAnchor = "end", payload } = props;
      const open = () => latest.current?.(index);
      const name = String(payload?.value ?? "");
      return (
        <g
          className="ops-axis-button"
          role="button"
          tabIndex={0}
          aria-label={`${name}. ${OPENS}`}
          onClick={open}
          onKeyDown={(event) => press(event, open)}
        >
          <text
            className="recharts-text"
            x={Number(x)}
            y={Number(y)}
            dy="0.355em"
            textAnchor={textAnchor}
          >
            {name}
          </text>
        </g>
      );
    };
  }, [interactive, latest]);
}
