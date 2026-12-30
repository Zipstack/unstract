import { screen } from "@testing-library/react";
import type { OrgMember } from "@v1/services/sharing";
import { expectNoA11yViolations, renderV1 } from "@v1/test";
import { type JSX, useState } from "react";
import { expect, it, vi } from "vitest";
import { PrincipalPicker } from "./PrincipalPicker";

const MEMBERS: readonly OrgMember[] = [
  {
    id: "1",
    email: "ada@example.com",
    isAdmin: false,
    isServiceAccount: false,
  },
  {
    id: "2",
    email: "grace@example.com",
    isAdmin: true,
    isServiceAccount: false,
  },
  { id: "5", email: "bot@example.com", isAdmin: false, isServiceAccount: true },
];

function PeopleOnly({
  onChange,
}: Readonly<{ onChange: (values: readonly string[]) => void }>): JSX.Element {
  const [value, setValue] = useState<readonly string[]>([]);
  return (
    <PrincipalPicker
      aria-label="Add members"
      members={MEMBERS}
      excludeUsers={new Set(["1"])}
      value={value}
      onValueChange={(next) => {
        setValue(next);
        onChange(next);
      }}
    />
  );
}

it("works people-only, as a group's Add members does, minus those excluded and service accounts", async () => {
  const onChange = vi.fn();
  const { user, container } = renderV1(<PeopleOnly onChange={onChange} />);
  const input = screen.getByRole("combobox", { name: "Add members" });
  expect(input).toHaveAttribute(
    "placeholder",
    "Search by name, email or group",
  );
  await user.click(input);
  expect(await screen.findAllByRole("option")).toHaveLength(1);
  await user.type(input, "grace@");
  await user.click(screen.getByRole("option", { name: /grace/ }));
  expect(onChange).toHaveBeenLastCalledWith(["user:2"]);
  await user.keyboard("{Escape}");
  expect(
    screen.getByRole("button", { name: "Remove grace" }),
  ).toBeInTheDocument();
  await expectNoA11yViolations(container);
});
