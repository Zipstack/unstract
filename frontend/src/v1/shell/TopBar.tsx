import { ProductMark } from "@v1/components/ui/BrandMark";
import { IconButton } from "@v1/components/ui/button";
import { SHELL_ICONS } from "@v1/lib/icons";
import { Slot } from "@v1/lib/plugins";
import { useSession } from "@v1/lib/session";
import type { JSX } from "react";
import { AccountMenu } from "./AccountMenu";
import type { ShellProduct } from "./destinations";
import { OrganizationSwitcher } from "./OrganizationSwitcher";
import { SIDEBAR_ICON_BUTTON_CLASS } from "./sidebar";

export type TopBarProps = Readonly<{
  product: Pick<ShellProduct, "name" | "mark">;
  /** The Search trigger renders only when given (R3). */
  onOpenSearch?: () => void;
  /** The Notifications trigger renders only when given (R3). */
  onOpenNotifications?: () => void;
}>;

/**
 * The 56px bar above every v1 page (frame 586:29): the product on the left,
 * which a plugin's product switcher replaces, then search, notifications,
 * the organisation pill and the account menu on the right.
 */
export function TopBar({
  product,
  onOpenSearch,
  onOpenNotifications,
}: TopBarProps): JSX.Element {
  const { user, organization } = useSession();
  const identity = (
    <span className="ui:flex ui:h-10 ui:items-center ui:gap-2.5 ui:pl-2 ui:pr-2.5">
      <ProductMark product={product.mark} className="ui:size-6.5" />
      <span className="ui:text-body ui:font-semibold ui:text-sidebar-foreground">
        {product.name}
      </span>
    </span>
  );
  return (
    <header className="ui:flex ui:h-14 ui:shrink-0 ui:items-center ui:justify-between ui:border-b ui:border-sidebar-border ui:bg-sidebar ui:px-3">
      <Slot id="shell.product-switcher" props={{}} fallback={identity} />
      <div className="ui:flex ui:items-center ui:gap-1.5">
        {onOpenSearch && (
          <IconButton
            aria-label="Search"
            icon={SHELL_ICONS.search}
            onClick={onOpenSearch}
            className={SIDEBAR_ICON_BUTTON_CLASS}
          />
        )}
        {onOpenNotifications && (
          <IconButton
            aria-label="Notifications"
            icon={SHELL_ICONS.notifications}
            onClick={onOpenNotifications}
            className={SIDEBAR_ICON_BUTTON_CLASS}
          />
        )}
        {(onOpenSearch || onOpenNotifications) && (
          <span
            aria-hidden
            data-slot="top-bar-divider"
            className="ui:h-6 ui:w-px ui:bg-sidebar-border"
          />
        )}
        <OrganizationSwitcher current={organization} />
        <AccountMenu
          user={user}
          profileHref={`/${encodeURIComponent(organization.name)}/profile`}
        />
      </div>
    </header>
  );
}
