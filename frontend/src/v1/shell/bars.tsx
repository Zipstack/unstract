import { Tabs, TabsList, TabsTrigger } from "@v1/components/ui/navigation";
import { SHELL_ICONS } from "@v1/lib/icons";
import { createContext, type ReactNode, useContext } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";

/*
 * The context bar (Nav 2) and tab bar (Nav 3) contract. The shell owns one
 * element for each; a page mounts <ContextBar> and, if it has tabs, <TabBar>
 * anywhere in its tree, and they portal into those elements. A portal goes
 * with the component that rendered it, so when the page unmounts both bars
 * are left empty: no stale title from the page before.
 */

export type ShellBarSlots = Readonly<{
  contextBar: HTMLElement | null;
  tabBar: HTMLElement | null;
}>;

/** undefined: no shell above (a page's own test), so the bars render inline. */
const ShellBarsContext = createContext<ShellBarSlots | undefined>(undefined);

/** Gives ContextBar and TabBar the shell's two bar elements. */
export function ShellBarsProvider({
  slots,
  children,
}: Readonly<{ slots: ShellBarSlots; children: ReactNode }>): ReactNode {
  return (
    <ShellBarsContext.Provider value={slots}>
      {children}
    </ShellBarsContext.Provider>
  );
}

/** The context bar's box: always 52 high, so the shell keeps it while empty. */
export const CONTEXT_BAR_SLOT_CLASS =
  "ui:flex ui:h-13 ui:shrink-0 ui:border-b ui:border-border ui:bg-sidebar";

/**
 * Inside a shell: into the shell's element once it is attached (nothing
 * before, so the bar never flashes inline). Outside one: in place.
 */
function ShellBar({
  slot,
  inline,
  children,
}: Readonly<{
  slot: keyof ShellBarSlots;
  inline: (bar: ReactNode) => ReactNode;
  children: ReactNode;
}>): ReactNode {
  const slots = useContext(ShellBarsContext);
  if (slots === undefined) {
    return inline(children);
  }
  const target = slots[slot];
  return target ? createPortal(children, target) : null;
}

export type ContextBarProps = Readonly<{
  title: string;
  /** Where Back goes, and its accessible name, e.g. { to: "/acme/tools", label: "Back to Prompt Studio" }. */
  back?: Readonly<{ to: string; label: string }>;
  /** Chips and meta beside the title. */
  subtitle?: ReactNode;
  /** Secondary then primary actions, right-aligned. */
  actions?: ReactNode;
}>;

const BackIcon = SHELL_ICONS.back;

/**
 * Nav 2 (frame 586:78): Back, the page's <h1>, its chips and meta, then the
 * actions on the right.
 */
export function ContextBar({
  title,
  back,
  subtitle,
  actions,
}: ContextBarProps): ReactNode {
  return (
    <ShellBar
      slot="contextBar"
      inline={(bar) => <div className={CONTEXT_BAR_SLOT_CLASS}>{bar}</div>}
    >
      <div
        data-slot="context-bar"
        className="ui:flex ui:min-w-0 ui:flex-1 ui:items-center ui:gap-2.5 ui:pr-5 ui:pl-4"
      >
        {back && (
          // An IconButton is a <button>; Back navigates, so it is a link drawn as one (30, muted fill).
          <Link
            to={back.to}
            aria-label={back.label}
            className="ui:inline-flex ui:size-7.5 ui:shrink-0 ui:items-center ui:justify-center ui:rounded-sm ui:bg-muted ui:text-foreground ui:outline-none ui:transition-colors ui:hover:bg-accent ui:focus-visible:focus-ring ui:motion-reduce:transition-none"
          >
            <BackIcon aria-hidden className="ui:size-4" />
          </Link>
        )}
        <h1 className="ui:min-w-0 ui:truncate ui:text-body ui:font-semibold ui:text-foreground">
          {title}
        </h1>
        {subtitle && (
          <div className="ui:flex ui:shrink-0 ui:items-center ui:gap-2.5">
            {subtitle}
          </div>
        )}
        {actions && (
          <div className="ui:ml-auto ui:flex ui:shrink-0 ui:items-center ui:gap-2">
            {actions}
          </div>
        )}
      </div>
    </ShellBar>
  );
}

export type ShellTab = Readonly<{ value: string; label: string }>;

export type TabBarProps = Readonly<{
  label: string;
  tabs: readonly ShellTab[];
  value: string;
  onValueChange: (value: string) => void;
}>;

/**
 * Nav 3 (frame 586:95): the `bar` tabs, 44 high, 32 in from each side. The
 * page renders the selected tab's content in main itself.
 */
export function TabBar({
  label,
  tabs,
  value,
  onValueChange,
}: TabBarProps): ReactNode {
  return (
    <ShellBar slot="tabBar" inline={(bar) => bar}>
      <Tabs
        variant="bar"
        value={value}
        onValueChange={onValueChange}
        className="ui:h-11 ui:shrink-0 ui:border-b ui:border-border ui:bg-sidebar ui:px-8"
      >
        <TabsList aria-label={label} className="ui:h-full">
          {tabs.map((tab) => (
            // The panels live in main, outside these Tabs: no element to control.
            <TabsTrigger
              key={tab.value}
              value={tab.value}
              aria-controls={undefined}
            >
              {tab.label}
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>
    </ShellBar>
  );
}
