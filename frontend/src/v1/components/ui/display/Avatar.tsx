import { cn } from "@v1/lib/cn";
import { initials as initialsOf } from "@v1/lib/organizations";
import { Avatar as RadixAvatar } from "radix-ui";
import type { JSX } from "react";

/** 24, 28, 32 and 36 px. */
export type AvatarSize = "xs" | "sm" | "md" | "lg";
export type AvatarShape = "round" | "square";
export type AvatarTone = "neutral" | "primary" | "primary-muted";

const SIZE_CLASS: Record<AvatarSize, string> = {
  xs: "ui:size-6 ui:text-overline",
  sm: "ui:size-7 ui:text-overline",
  md: "ui:size-8 ui:text-caption",
  lg: "ui:size-9 ui:text-body-small",
};

const TONE_CLASS: Record<AvatarTone, string> = {
  // `input`, not `muted`: in Unstract `muted` equals the page background.
  // muted-foreground on `input`, and primary on primary-muted, fall under
  // 4.5:1 in some theme, so the text is foreground.
  neutral: "ui:bg-input ui:text-foreground",
  primary: "ui:bg-primary ui:text-primary-foreground",
  "primary-muted": "ui:bg-primary-muted ui:text-foreground",
};

export type AvatarProps = Readonly<{
  /** Who it shows; the accessible name and the source of the initials. */
  name: string;
  /** The picture; the initials show until it loads, or if it fails. */
  src?: string;
  size?: AvatarSize;
  /** `square` has small rounded corners; a `className` radius overrides it. */
  shape?: AvatarShape;
  tone?: AvatarTone;
  /** Letters to show instead of the first letters of two words of `name`. */
  initials?: string;
  /** Hides it from screen readers, for an avatar beside text that already names it. */
  decorative?: boolean;
  className?: string;
}>;

/** A person or organisation as a picture, or their initials. */
export function Avatar({
  name,
  src,
  size = "md",
  shape = "round",
  tone = "neutral",
  initials,
  decorative = false,
  className,
}: AvatarProps): JSX.Element {
  return (
    // One named image whether the picture or the initials show, so a screen
    // reader hears the name once and never the bare letters.
    <RadixAvatar.Root
      data-slot="avatar"
      {...(decorative
        ? { "aria-hidden": true }
        : { role: "img", "aria-label": name })}
      className={cn(
        "ui:inline-flex ui:shrink-0 ui:items-center ui:justify-center ui:overflow-hidden ui:align-middle ui:font-semibold ui:select-none",
        SIZE_CLASS[size],
        TONE_CLASS[tone],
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
      <RadixAvatar.Fallback aria-hidden>
        {initials ?? initialsOf(name)}
      </RadixAvatar.Fallback>
    </RadixAvatar.Root>
  );
}
