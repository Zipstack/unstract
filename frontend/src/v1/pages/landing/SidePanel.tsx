import logo from "@v1/assets/logos/unstract.svg";
import logoDark from "@v1/assets/logos/unstract-dark.svg";
import type { JSX } from "react";

/** The wordmark; its letters are one ink, so each colour mode has its own file. */
export function Wordmark({
  className,
}: Readonly<{ className?: string }>): JSX.Element {
  // `className` goes on the wrapper: `ui:lg:hidden` beside `ui:dark:block` would lose in dark.
  return (
    <div className={className}>
      <img
        src={logo}
        alt="Unstract"
        className="ui:block ui:h-8 ui:w-auto ui:dark:hidden"
      />
      <img
        src={logoDark}
        alt="Unstract"
        className="ui:hidden ui:h-8 ui:w-auto ui:dark:block"
      />
    </div>
  );
}

const CONTOURS = Array.from({ length: 14 }, (_, i) => {
  const y = 120 + i * 34;
  return `M-20 ${y} C 120 ${y - 90 + i * 6}, 220 ${y + 110 - i * 5}, 360 ${y} S 540 ${y - 70 + i * 8}, 660 ${y + 30}`;
});

function Contours(): JSX.Element {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 620 720"
      preserveAspectRatio="xMidYMid slice"
      fill="none"
      stroke="currentColor"
      className="ui:pointer-events-none ui:absolute ui:inset-0 ui:size-full ui:text-primary ui:opacity-20"
    >
      {CONTOURS.map((d) => (
        <path key={d} d={d} />
      ))}
    </svg>
  );
}

/** Frame 421:9727's left half. Hidden on narrow windows, where the form has the page. */
export function SidePanel({
  severalProducts,
}: Readonly<{ severalProducts: boolean }>): JSX.Element {
  return (
    <aside
      aria-label="About Unstract"
      className="ui:relative ui:hidden ui:w-5/12 ui:shrink-0 ui:flex-col ui:justify-between ui:overflow-hidden ui:border-r ui:border-border ui:bg-primary-muted ui:p-11 ui:lg:flex"
    >
      <Contours />
      <Wordmark className="ui:relative" />
      <div className="ui:relative ui:flex ui:flex-col ui:gap-2 ui:text-foreground">
        <p className="ui:m-0 ui:text-page-title ui:font-semibold">
          {severalProducts
            ? "One login for the whole platform."
            : "Unstructured documents in, structured data out."}
        </p>
        <p className="ui:m-0 ui:text-body">
          {severalProducts
            ? "Sign in once and move freely across every product in your workspace."
            : "Create APIs and ETL pipelines that turn documents into structured JSON."}
        </p>
      </div>
    </aside>
  );
}
