import { Tabs, TabsList, TabsTrigger } from "@v1/components/ui/navigation";
import { SHELL_ICONS } from "@v1/lib/icons";
import type { LucideIcon } from "lucide-react";
import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useId,
  useLayoutEffect,
  useMemo,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";

/*
 * The context bar (Nav 2) and tab bar (Nav 3) contract. The shell owns one
 * element for each; a page mounts <ContextBar> and, if it has tabs, <TabBar>
 * anywhere in its tree, and they portal into those elements. A portal goes
 * with the component that rendered it, so when the page unmounts both bars
 * are left empty: no stale title from the page before. While the next page's
 * chunk loads, React hides the previous page rather than unmount it, and the
 * hiding does not reach its portals: its bars keep showing until the new
 * page mounts its own (app/VersionSwitch.test.tsx).
 *
 * One bar of each kind shows at a time: the last one mounted wins. Each bar
 * registers with the shell when it mounts and unregisters when it unmounts;
 * only the most recently registered bar of a kind renders into its slot, and
 * when it unmounts the one before it shows again. Registration happens in a
 * layout effect, so no frame is painted with two bars. Outside a shell there
 * is no registry and every bar renders inline.
 */

export type ShellBarSlots = Readonly<{
  contextBar: HTMLElement | null;
  tabBar: HTMLElement | null;
}>;

type BarKind = keyof ShellBarSlots;

type ShellBars = Readonly<{
  slots: ShellBarSlots;
  /** The id of the bar of each kind that renders: the last registered. */
  shown: Readonly<Record<BarKind, string | undefined>>;
  /** Adds the bar as the newest of its kind; the returned function removes it. */
  register: (kind: BarKind, id: string) => () => void;
}>;

/** undefined: no shell above (a page's own test), so the bars render inline. */
const ShellBarsContext = createContext<ShellBars | undefined>(undefined);

type Registry = Readonly<Record<BarKind, readonly string[]>>;

const without = (ids: readonly string[], id: string) =>
  ids.filter((other) => other !== id);

const newest = (ids: readonly string[]) => ids[ids.length - 1];

/** Gives ContextBar and TabBar the shell's two bar elements and the registry. */
export function ShellBarsProvider({
  slots,
  children,
}: Readonly<{ slots: ShellBarSlots; children: ReactNode }>): ReactNode {
  const [registry, setRegistry] = useState<Registry>({
    contextBar: [],
    tabBar: [],
  });
  const register = useCallback((kind: BarKind, id: string) => {
    // Re-registering an id moves it to the end rather than adding it twice.
    setRegistry((r) => ({ ...r, [kind]: [...without(r[kind], id), id] }));
    return () => setRegistry((r) => ({ ...r, [kind]: without(r[kind], id) }));
  }, []);
  const value = useMemo<ShellBars>(
    () => ({
      slots,
      shown: {
        contextBar: newest(registry.contextBar),
        tabBar: newest(registry.tabBar),
      },
      register,
    }),
    [slots, registry, register],
  );
  return (
    <ShellBarsContext.Provider value={value}>
      {children}
    </ShellBarsContext.Provider>
  );
}

/** The context bar's box: always 52 high, so the shell keeps it while empty. */
export const CONTEXT_BAR_SLOT_CLASS =
  "ui:flex ui:h-13 ui:shrink-0 ui:border-b ui:border-sidebar-border ui:bg-sidebar";

/**
 * Inside a shell: into the shell's element once it is attached and while this
 * is the newest bar of its kind (nothing otherwise, so a bar never flashes
 * inline or beside another). Outside one: in place.
 */
function ShellBar({
  slot,
  inline,
  children,
}: Readonly<{
  slot: BarKind;
  inline: (bar: ReactNode) => ReactNode;
  children: ReactNode;
}>): ReactNode {
  const bars = useContext(ShellBarsContext);
  const id = useId();
  const register = bars?.register;
  useLayoutEffect(() => register?.(slot, id), [register, slot, id]);
  if (bars === undefined) {
    return inline(children);
  }
  const target = bars.slots[slot];
  return target && bars.shown[slot] === id
    ? createPortal(children, target)
    : null;
}

export type ContextBarProps = Readonly<{
  title: string;
  /** The page's glyph before the title, as on API Hub's top-level pages. */
  icon?: LucideIcon;
  /** Where Back goes, and its accessible name, e.g. { to: "/acme/tools", label: "Back to Prompt Studio" }. */
  back?: Readonly<{ to: string; label: string }>;
  /** Chips and meta beside the title. */
  subtitle?: ReactNode;
  /** Secondary then primary actions, right-aligned. */
  actions?: ReactNode;
}>;

const BackIcon = SHELL_ICONS.back;

/**
 * Nav 2 (frame 586:78): Back, the page's icon and <h1>, its chips and meta,
 * then the actions on the right.
 */
export function ContextBar({
  title,
  icon: Icon,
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
        {Icon && (
          <Icon
            aria-hidden
            className="ui:size-4.5 ui:shrink-0 ui:text-sidebar-foreground"
          />
        )}
        <h1 className="ui:min-w-0 ui:truncate ui:text-body ui:font-semibold ui:text-sidebar-foreground">
          {title}
        </h1>
        {subtitle && (
          <div className="ui:flex ui:shrink-0 ui:items-center ui:gap-2.5 ui:text-sidebar-muted-foreground">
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

/**
 * The bar sits on the sidebar surface, so its labels take the sidebar text
 * pair; the Tabs defaults (muted-foreground, foreground) are for the page
 * background and fail contrast on the Unstract theme's navy.
 */
const TAB_ON_SIDEBAR_CLASS =
  "ui:text-sidebar-muted-foreground ui:not-disabled:hover:text-sidebar-foreground ui:data-[state=active]:text-sidebar-foreground";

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
        className="ui:h-11 ui:shrink-0 ui:border-b ui:border-sidebar-border ui:bg-sidebar ui:px-8"
      >
        <TabsList aria-label={label} className="ui:h-full">
          {tabs.map((tab) => (
            // The panels live in main, outside these Tabs: no element to control.
            <TabsTrigger
              key={tab.value}
              value={tab.value}
              aria-controls={undefined}
              className={TAB_ON_SIDEBAR_CLASS}
            >
              {tab.label}
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>
    </ShellBar>
  );
}
