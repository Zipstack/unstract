import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button } from "@v1/components/ui/button";
import { InlineAlert } from "@v1/components/ui/feedback";
import { Field, LABEL_CLASS } from "@v1/components/ui/form";
import { Drawer, DrawerSection } from "@v1/components/ui/overlay";
import { SegmentedControl, Select } from "@v1/components/ui/select";
import { toast } from "@v1/lib/notify";
import { useSession } from "@v1/lib/session";
import {
  isEmail,
  type MemberRow,
  plural,
} from "@v1/pages/platform/access/model";
import { defaultRole, roleName } from "@v1/pages/platform/access/roles";
import { toApiError } from "@v1/services/errors";
import { invitationKeys } from "@v1/services/invitations";
import { memberKeys } from "@v1/services/members";
import type { Role } from "@v1/services/roles";
import {
  type InviteResult,
  inviteMembers,
  MAX_EMAILS_PER_REQUEST,
} from "@v1/services/users";
import { Send } from "lucide-react";
import { type FormEvent, type JSX, useId, useState } from "react";
import { EmailListInput } from "./EmailListInput";
import { RolesUnavailable } from "./RolesUnavailable";

export type InviteDrawerProps = Readonly<{
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Addresses to start with, e.g. from "Invite wilson@…" in no results. */
  initialEmails?: readonly string[];
  /** The roles the user may give, already narrowed for them. */
  roles: readonly Role[];
  /** Everyone listed now, to catch an address that is already in. */
  rows: readonly MemberRow[];
  /** Set when the roles failed to load: retries them. */
  onRetryRoles?: () => void;
}>;

const SEGMENTED_MAX = 5;

/** Invite people (frame P07). Mounted while open, so each opening starts clean. */
export function InviteDrawer({
  open,
  onOpenChange,
  initialEmails = [],
  roles,
  rows,
  onRetryRoles,
}: InviteDrawerProps): JSX.Element {
  const { organization } = useSession();
  const queryClient = useQueryClient();
  const formId = useId();
  const [emails, setEmails] = useState<readonly string[]>(initialEmails);
  // Roles may still be loading when the drawer opens from `?invite=1`: the
  // default follows them until the user picks one.
  const [picked, setRole] = useState<string | null>(null);
  const role = picked ?? defaultRole(roles)?.name ?? "";
  const [submitted, setSubmitted] = useState(false);
  const [failed, setFailed] = useState<readonly InviteResult[]>([]);

  const known = new Map(
    rows.map((r) => [
      r.email.toLowerCase(),
      r.kind === "member" ? "already a member" : "already invited",
    ]),
  );
  const already = emails.filter((e) => known.has(e.toLowerCase()));
  const toSend = emails.filter((e) => !known.has(e.toLowerCase()));
  const invalid = toSend.filter((e) => !isEmail(e));
  const tooMany = toSend.length > MAX_EMAILS_PER_REQUEST;

  const invite = useMutation({
    mutationFn: () => inviteMembers(toSend, role),
    meta: { notify: false },
    onSuccess: async (results) => {
      const sent = results.filter((r) => r.ok);
      const refused = results.filter((r) => !r.ok);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: invitationKeys.all() }),
        queryClient.invalidateQueries({ queryKey: memberKeys.all() }),
      ]);
      if (sent.length > 0) {
        toast.success(`${plural(sent.length, "invitation")} sent`);
      }
      if (refused.length === 0) {
        onOpenChange(false);
        return;
      }
      // Keep only what did not go, with the reason beside it.
      const left = new Set(refused.map((r) => r.email.toLowerCase()));
      setEmails(emails.filter((e) => left.has(e.toLowerCase())));
      setFailed(refused);
      setSubmitted(false);
    },
  });

  const emailError = (() => {
    if (!submitted) {
      return undefined;
    }
    if (emails.length === 0) {
      return "Add at least one e-mail address.";
    }
    if (invalid.length > 0) {
      return `Not an e-mail address: ${invalid.join(", ")}`;
    }
    if (tooMany) {
      return `Invite at most ${MAX_EMAILS_PER_REQUEST} people at a time.`;
    }
    return undefined;
  })();

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    setFailed([]);
    if (toSend.length === 0 || invalid.length > 0 || tooMany || role === "") {
      return;
    }
    invite.mutate();
  };

  const error = invite.error ? toApiError(invite.error) : null;
  const roleOptions = roles.map((r) => ({
    value: r.name,
    label: roleName(r.name),
  }));

  return (
    <Drawer
      open={open}
      onOpenChange={onOpenChange}
      busy={invite.isPending}
      title="Invite people"
      description={`They join ${organization.displayName}, not a single workflow.`}
      data-testid="access-invite"
      actions={
        <>
          <Button
            type="submit"
            form={formId}
            size="lg"
            leadingIcon={Send}
            loading={invite.isPending}
            disabled={!invite.isPending && toSend.length === 0}
          >
            {toSend.length === 1
              ? "Send 1 invite"
              : `Send ${toSend.length} invites`}
          </Button>
          <Button
            variant="outline"
            size="lg"
            disabled={invite.isPending}
            onClick={() => onOpenChange(false)}
          >
            Cancel
          </Button>
        </>
      }
    >
      <form
        id={formId}
        noValidate
        onSubmit={submit}
        className="ui:flex ui:flex-col ui:gap-5"
      >
        <DrawerSection>
          <div className="ui:flex ui:flex-col ui:gap-5">
            <Field label="Email addresses" error={emailError}>
              <EmailListInput
                value={emails}
                onValueChange={(next) => {
                  setEmails(next);
                  setFailed([]);
                }}
                placeholder="Type or paste more, separated by commas"
                disabled={invite.isPending}
              />
            </Field>
            {already.length > 0 ? (
              <InlineAlert
                kind="info"
                title="Not sent to people already here"
                data-testid="access-invite-already"
              >
                {already
                  .map((e) => `${e} (${known.get(e.toLowerCase())})`)
                  .join(", ")}
              </InlineAlert>
            ) : null}
            {onRetryRoles ? <RolesUnavailable onRetry={onRetryRoles} /> : null}
            {roles.length > 1 ? (
              <RoleField
                role={role}
                onRoleChange={setRole}
                options={roleOptions}
                disabled={invite.isPending}
              />
            ) : null}
            <div className="ui:rounded-md ui:bg-primary-muted ui:px-3.5 ui:py-3">
              <p className="ui:m-0 ui:text-body-small ui:font-semibold ui:text-primary">
                What happens next
              </p>
              <p className="ui:m-0 ui:text-caption ui:text-foreground">
                Each address gets an e-mail with a link to join. Until it is
                used they show as Invited and cannot sign in.
              </p>
            </div>
            {failed.length > 0 ? (
              <InlineAlert
                title={`${plural(failed.length, "invitation")} not sent`}
                data-testid="access-invite-failed"
              >
                <ul className="ui:m-0 ui:list-none ui:p-0">
                  {failed.map((r) => (
                    <li key={r.email}>
                      {r.email}: {r.message || "refused"}
                    </li>
                  ))}
                </ul>
              </InlineAlert>
            ) : null}
            {error ? (
              <InlineAlert title={error.message}>
                {error.requestId ? `Request ID ${error.requestId}` : null}
              </InlineAlert>
            ) : null}
          </div>
        </DrawerSection>
      </form>
    </Drawer>
  );
}

function RoleField({
  role,
  onRoleChange,
  options,
  disabled,
}: Readonly<{
  role: string;
  onRoleChange: (role: string) => void;
  options: readonly { value: string; label: string }[];
  disabled: boolean;
}>): JSX.Element {
  const labelId = useId();
  if (options.length <= SEGMENTED_MAX) {
    return (
      <div className="ui:flex ui:flex-col ui:gap-1.5">
        <span id={labelId} className={LABEL_CLASS}>
          Role
        </span>
        <SegmentedControl
          aria-labelledby={labelId}
          options={options}
          value={role}
          onValueChange={onRoleChange}
          disabled={disabled}
          className="ui:self-start"
        />
      </div>
    );
  }
  return (
    <Field label="Role">
      <Select
        options={options}
        value={role}
        onValueChange={onRoleChange}
        disabled={disabled}
      />
    </Field>
  );
}
