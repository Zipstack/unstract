import { ProductMark } from "@v1/components/ui/BrandMark";
import { Slot } from "@v1/lib/plugins";
import { useSession } from "@v1/lib/session";
import type { JSX, ReactNode } from "react";
import { AccountMenu } from "./AccountMenu";
import type { ShellProduct } from "./destinations";
import { OrganizationSwitcher } from "./OrganizationSwitcher";

/**
 * `search` and `notifications` are the consumer's own controls, so its
 * popover can anchor to them.
 */
export type TopBarProps = Readonly<{
  product: Pick<ShellProduct, "name" | "mark">;
  /** The consumer's search control; style it with SIDEBAR_ICON_BUTTON_CLASS. */
  search?: ReactNode;
  /** The consumer's notifications control; style it with SIDEBAR_ICON_BUTTON_CLASS. */
  notifications?: ReactNode;
}>;

/**
 * The 56px bar above every v1 page (frame 586:29): the product on the left,
 * which a plugin's product switcher replaces, then search, notifications,
 * the organisation pill and the account menu on the right.
 */
export function TopBar({
  product,
  search,
  notifications,
}: TopBarProps): JSX.Element {
  const { user, organization } = useSession();
  const identity = (
    <span className="ui:flex ui:h-10 ui:items-center ui:gap-2.5 ui:pl-2 ui:pr-2.5">
      {product.mark && (
        <ProductMark product={product.mark} className="ui:size-6.5" />
      )}
      <span className="ui:text-body ui:font-semibold ui:text-sidebar-foreground">
        {product.name}
      </span>
    </span>
  );
  return (
    <header className="ui:flex ui:h-14 ui:shrink-0 ui:items-center ui:justify-between ui:border-b ui:border-sidebar-border ui:bg-sidebar ui:px-3">
      <Slot id="shell.product-switcher" props={{}} fallback={identity} />
      <div className="ui:flex ui:items-center ui:gap-1.5">
        {(search || notifications) && (
          <>
            {/* A control that renders nothing leaves the group empty, which hides it and the divider. */}
            <span
              data-slot="top-bar-controls"
              className="ui:peer ui:flex ui:items-center ui:gap-1.5 ui:empty:hidden"
            >
              {search}
              {notifications}
            </span>
            <span
              aria-hidden
              data-slot="top-bar-divider"
              className="ui:h-6 ui:w-px ui:bg-sidebar-border ui:peer-empty:hidden"
            />
          </>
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
