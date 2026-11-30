import { cn } from "@v1/lib/cn";
import { Avatar as RadixAvatar } from "radix-ui";
import type { JSX } from "react";

export type AvatarSize = "sm" | "md";
export type AvatarShape = "round" | "square";

const SIZE_CLASS: Record<AvatarSize, string> = {
  sm: "ui:size-6 ui:text-overline",
  md: "ui:size-8 ui:text-caption ui:font-semibold",
};

/** Up to two initials: first and last word ("Ada Lovelace" is "AL"). */
export function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  const first = words[0]?.charAt(0) ?? "";
  const last = words.length > 1 ? (words.at(-1)?.charAt(0) ?? "") : "";
  return (first + last).toUpperCase();
}

export type AvatarProps = Readonly<{
  /** Who it shows; the accessible name and the source of the initials. */
  name: string;
  /** The picture; the initials show until it loads, or if it fails. */
  src?: string;
  size?: AvatarSize;
  shape?: AvatarShape;
  className?: string;
}>;

/** A person or organisation as a picture, or their initials. */
export function Avatar({
  name,
  src,
  size = "md",
  shape = "round",
  className,
}: AvatarProps): JSX.Element {
  return (
    // One named image whether the picture or the initials show, so a screen
    // reader hears the name once and never the bare letters.
    <RadixAvatar.Root
      data-slot="avatar"
      role="img"
      aria-label={name}
      // `input`, not `muted`: in Unstract `muted` equals the page background.
      // muted-foreground on `input` falls short of 4.5:1, so text is foreground.
      className={cn(
        "ui:inline-flex ui:shrink-0 ui:items-center ui:justify-center ui:overflow-hidden ui:bg-input ui:align-middle ui:text-foreground ui:select-none",
        SIZE_CLASS[size],
        shape === "round" ? "ui:rounded-full" : "ui:rounded-sm",
        className,
      )}
    >
      {src ? (
        <RadixAvatar.Image
          src={src}
          alt=""
          className="ui:size-full ui:object-cover"
        />
      ) : null}
      <RadixAvatar.Fallback aria-hidden>{initials(name)}</RadixAvatar.Fallback>
    </RadixAvatar.Root>
  );
}
