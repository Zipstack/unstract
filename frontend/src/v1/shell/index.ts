// The shell's public API: app/ mounts AppShell; pages import their bars from here.
export { AppShell, type AppShellProps } from "./AppShell";
export {
  ContextBar,
  type ContextBarProps,
  type ShellTab,
  TabBar,
  type TabBarProps,
} from "./bars";
export {
  DOCUMENT_STUDIO,
  type ShellProduct,
  type UrlResolver,
} from "./destinations";
export { UnsupportedWidth } from "./UnsupportedWidth";
