import { useMediaQuery } from "@v1/hooks/useMediaQuery";
import { SHELL_ICONS } from "@v1/lib/icons";
import { type JSX, type ReactNode, useId } from "react";

const NarrowIcon = SHELL_ICONS.unsupportedWidth;

/**
 * Its children at `min` pixels wide and above; below that, a notice asking for
 * a wider window (dev spec: "< 1024 · Not supported for Prompt Studio. Show
 * the unsupported-width notice."). The design draws no notice. It keeps its own
 * layout rather than the screen-state kit's, since shell/ may not import
 * components/patterns/. Below `min` the children are unmounted, so a resize that narrow loses the page's state.
 */
export function UnsupportedWidth({
  min = 1024,
  children,
}: Readonly<{ min?: number; children: ReactNode }>): JSX.Element {
  // Fractional widths just under `min` count as too narrow, as RAIL_NARROW_QUERY does.
  const narrow = useMediaQuery(`(max-width: ${min - 0.02}px)`);
  const titleId = useId();
  if (!narrow) {
    return <>{children}</>;
  }
  return (
    <section
      aria-labelledby={titleId}
      className="ui:flex ui:flex-1 ui:flex-col ui:items-center ui:justify-center ui:gap-3 ui:p-12 ui:text-center"
    >
      <span className="ui:flex ui:size-12 ui:items-center ui:justify-center ui:rounded-lg ui:bg-muted">
        <NarrowIcon
          aria-hidden
          className="ui:size-6 ui:text-muted-foreground"
        />
      </span>
      <h2
        id={titleId}
        className="ui:text-section-title ui:font-semibold ui:text-foreground"
      >
        This screen needs a wider window
      </h2>
      <p className="ui:max-w-md ui:text-body-small ui:text-muted-foreground">
        Widen the window to at least {min} pixels to keep working.
      </p>
    </section>
  );
}
