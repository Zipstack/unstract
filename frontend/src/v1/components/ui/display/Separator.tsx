import { cn } from "@v1/lib/cn";
import { Separator as SeparatorPrimitive } from "radix-ui";
import type { ComponentProps, JSX } from "react";

export type SeparatorProps = Readonly<
  ComponentProps<typeof SeparatorPrimitive.Root>
>;

/**
 * A 1px rule. Decorative by default, so screen readers skip it; pass
 * `decorative={false}` when it divides content that has no other boundary.
 */
export function Separator({
  orientation = "horizontal",
  decorative = true,
  className,
  ...props
}: SeparatorProps): JSX.Element {
  return (
    <SeparatorPrimitive.Root
      data-slot="separator"
      orientation={orientation}
      decorative={decorative}
      className={cn(
        "ui:shrink-0 ui:bg-border ui:data-[orientation=horizontal]:h-px ui:data-[orientation=horizontal]:w-full ui:data-[orientation=vertical]:w-px ui:data-[orientation=vertical]:self-stretch",
        className,
      )}
      {...props}
    />
  );
}
