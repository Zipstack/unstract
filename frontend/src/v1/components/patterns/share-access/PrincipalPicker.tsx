import { Avatar } from "@v1/components/ui/display";
import { MultiSelect, type SelectOption } from "@v1/components/ui/select";
import type { OrgGroup, OrgMember } from "@v1/services/sharing";
import { Users } from "lucide-react";
import { type JSX, useMemo } from "react";
import { groupValue, memberCountText, nameFromEmail, userValue } from "./draft";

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
          value: userValue(m.id),
          label: nameFromEmail(m.email),
          description: m.email,
          keywords: [m.email],
          leading: <Avatar name={m.email} size="xs" decorative />,
        })),
      ...groups
        .filter((g) => !excludeGroups.has(g.id))
        .map((g) => ({
          value: groupValue(g.id),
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
