// SEAM: P2-T06 #2635 — stand-ins for what the share-access pattern exports
// (UN-4348-v1-share-access @ 28bae0ec5). Same names, props and behaviour for
// what Access uses. When #2635 lands, delete this file and import:
//   PrincipalPicker, parsePrincipal  from "@v1/components/patterns/share-access"
//   nameFromEmail                    from its draft.ts (#2635's index does not
//                                    export it yet; add it there)
//   OrgMember, OrgGroup              from "@v1/services/sharing"
import { Avatar } from "@v1/components/ui/display";
import { MultiSelect, type SelectOption } from "@v1/components/ui/select";
import { Users } from "lucide-react";
import { type JSX, useMemo } from "react";

/** A member of the organisation, from `GET users/`. */
export type OrgMember = Readonly<{
  /** The user's numeric id, as a string. */
  id: string;
  email: string;
  isAdmin: boolean;
  isServiceAccount: boolean;
}>;

/** A sharing group, from `GET groups/`. */
export type OrgGroup = Readonly<{
  id: number;
  name: string;
  memberCount: number;
}>;

/** "ada" from "ada@example.com": the backend sends no person's name. */
export const nameFromEmail = (email: string): string =>
  email.includes("@") ? email.slice(0, email.indexOf("@")) : email;

const memberCountText = (count: number): string =>
  count === 1 ? "1 member" : `${count} members`;

export type PrincipalPickerProps = Readonly<{
  members: readonly OrgMember[];
  /** Offered after the people; leave out for a people-only picker. */
  groups?: readonly OrgGroup[];
  /** People not offered, by user id (already listed, yourself). */
  excludeUsers?: ReadonlySet<string>;
  /** Groups not offered, by id. */
  excludeGroups?: ReadonlySet<number>;
  /** Picked values, `user:<id>` or `group:<id>` (see `parsePrincipal`). */
  value: readonly string[];
  onValueChange: (values: readonly string[]) => void;
  placeholder?: string;
  disabled?: boolean;
  id?: string;
  "aria-label"?: string;
  "aria-labelledby"?: string;
}>;

const NONE = new Set<never>();

/**
 * People by name or e-mail and groups by name, picked as chips. Service
 * accounts are never offered. Inside a `Field` it takes the Field's label.
 */
export function PrincipalPicker({
  members,
  groups = [],
  excludeUsers = NONE,
  excludeGroups = NONE,
  value,
  onValueChange,
  placeholder = "Search by name, email or group",
  disabled,
  id,
  "aria-label": ariaLabel,
  "aria-labelledby": ariaLabelledBy,
}: PrincipalPickerProps): JSX.Element {
  const options = useMemo<readonly SelectOption[]>(
    () => [
      ...members
        .filter((m) => !m.isServiceAccount && !excludeUsers.has(m.id))
        .map((m) => ({
          value: `user:${m.id}`,
          label: nameFromEmail(m.email),
          description: m.email,
          keywords: [m.email],
          leading: <Avatar name={m.email} size="xs" decorative />,
        })),
      ...groups
        .filter((g) => !excludeGroups.has(g.id))
        .map((g) => ({
          value: `group:${g.id}`,
          label: g.name,
          description: memberCountText(g.memberCount),
          leading: (
            <Users aria-hidden className="ui:size-4 ui:text-muted-foreground" />
          ),
        })),
    ],
    [members, groups, excludeUsers, excludeGroups],
  );
  return (
    <MultiSelect
      id={id}
      aria-label={ariaLabel}
      aria-labelledby={ariaLabelledBy}
      options={options}
      value={value}
      onValueChange={onValueChange}
      placeholder={placeholder}
      disabled={disabled}
    />
  );
}

/** A picker value back to what it names; null for anything else. */
export function parsePrincipal(
  value: string,
): Readonly<
  { kind: "user"; id: string } | { kind: "group"; id: number }
> | null {
  const user = /^user:(.+)$/.exec(value);
  if (user) {
    return { kind: "user", id: user[1] };
  }
  const group = /^group:(\d+)$/.exec(value);
  return group ? { kind: "group", id: Number(group[1]) } : null;
}
