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
  API_HUB,
  DOCUMENT_STUDIO,
  LLM_WHISPERER,
  type ShellProduct,
  type UrlResolver,
} from "./destinations";
export { SIDEBAR_ICON_BUTTON_CLASS } from "./sidebar";
export { UnsupportedWidth } from "./UnsupportedWidth";
