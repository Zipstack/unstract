import { cn } from "@v1/lib/cn";
import type { JSX } from "react";
import { Avatar, type AvatarShape, type AvatarSize } from "./Avatar";

export type AvatarGroupPerson = Readonly<{
  id: string;
  name: string;
  src?: string;
}>;

/*
 * Overlap and cut-out ring per size, kept small enough that the next avatar
 * and its ring stop short of the centred initials.
 */
const STACK_CLASS: Record<
  AvatarSize,
  Readonly<{ group: string; ring: string }>
> = {
  xs: { group: "ui:-space-x-0.5", ring: "ui:ring-1 ui:ring-background" },
  sm: { group: "ui:-space-x-0.5", ring: "ui:ring-1 ui:ring-background" },
  md: { group: "ui:-space-x-1", ring: "ui:ring-2 ui:ring-background" },
  lg: { group: "ui:-space-x-1", ring: "ui:ring-2 ui:ring-background" },
};

const OVERFLOW_SIZE_CLASS: Record<AvatarSize, string> = {
  xs: "ui:size-6 ui:text-overline",
  sm: "ui:size-7 ui:text-overline",
  md: "ui:size-8 ui:text-caption ui:font-semibold",
  lg: "ui:size-9 ui:text-body-small ui:font-semibold",
};

export type AvatarGroupProps = Readonly<{
  people: ReadonlyArray<AvatarGroupPerson>;
  /** How many avatars show before the rest fold into "+N". */
  max?: number;
  size?: AvatarSize;
  shape?: AvatarShape;
  /** Names the group; defaults to the head count. */
  "aria-label"?: string;
  className?: string;
}>;

/** Overlapping avatars, with the people past `max` counted as "+N". */
export function AvatarGroup({
  people,
  max = 4,
  size = "md",
  shape = "round",
  "aria-label": ariaLabel,
  className,
}: AvatarGroupProps): JSX.Element {
  const shown = people.slice(0, Math.max(0, max));
  const more = people.length - shown.length;
  // The ring cuts each avatar out of the one beneath it.
  const { group, ring } = STACK_CLASS[size];
  return (
    // biome-ignore lint/a11y/useSemanticElements: a fieldset is for form controls; this groups images.
    <div
      data-slot="avatar-group"
      role="group"
      aria-label={
        ariaLabel ??
        `${people.length} ${people.length === 1 ? "person" : "people"}`
      }
      className={cn("ui:flex ui:items-center", group, className)}
    >
      {shown.map((person) => (
        <Avatar
          key={person.id}
          name={person.name}
          src={person.src}
          size={size}
          shape={shape}
          className={ring}
        />
      ))}
      {more > 0 ? (
        <span
          data-slot="avatar-overflow"
          role="img"
          aria-label={`${more} more`}
          className={cn(
            "ui:inline-flex ui:shrink-0 ui:items-center ui:justify-center ui:bg-input ui:text-foreground ui:tabular-nums",
            OVERFLOW_SIZE_CLASS[size],
            shape === "round" ? "ui:rounded-full" : "ui:rounded-sm",
            ring,
          )}
        >
          +{more}
        </span>
      ) : null}
    </div>
  );
}
