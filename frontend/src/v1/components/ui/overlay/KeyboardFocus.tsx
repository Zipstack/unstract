import { Slot } from "radix-ui";
import type { ComponentProps, JSX } from "react";

type KeyboardFocusProps = ComponentProps<typeof Slot.Root> &
  Readonly<{
    /** Use the child as is (default), or render a link. */
    asChild?: boolean;
    /** The caller's own handler, run on any focus. */
    ownFocus?: ComponentProps<typeof Slot.Root>["onFocus"];
  }>;

/** Passes focus on to the Radix trigger around it only when the keyboard brought it, not when a mouse close returned it. */
export function KeyboardFocus({
  asChild = true,
  ownFocus,
  onFocus,
  ...props
}: KeyboardFocusProps): JSX.Element {
  const Host = asChild ? Slot.Root : "a";
  return (
    <Host
      {...(props as ComponentProps<"a">)}
      onFocus={(event) => {
        ownFocus?.(event);
        if (event.currentTarget.matches(":focus-visible")) {
          onFocus?.(event);
        }
      }}
    />
  );
}
