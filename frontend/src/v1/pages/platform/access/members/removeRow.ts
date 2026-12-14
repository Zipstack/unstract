import type { QueryClient } from "@tanstack/react-query";
import { confirm } from "@v1/components/ui/dialog";
import { toast } from "@v1/lib/notify";
import type { MemberRow } from "@v1/pages/platform/access/model";
import { groupKeys } from "@v1/services/groups";
import { invitationKeys, revokeInvitation } from "@v1/services/invitations";
import { memberKeys } from "@v1/services/members";
import { removeMember } from "@v1/services/users";
import { UserMinus } from "lucide-react";

type RemoveContext = Readonly<{
  organization: string;
  /** How many admins the organisation has now. */
  adminCount: number;
  queryClient: QueryClient;
}>;

/**
 * Remove from organisation (frame P13), or withdraw a pending invitation.
 * The last admin cannot be removed: the backend guards only demotion, so
 * the page refuses here with the reason.
 */
export async function removeRow(
  row: MemberRow,
  { organization, adminCount, queryClient }: RemoveContext,
): Promise<void> {
  if (row.kind === "invitation") {
    const withdrawn = await confirm({
      tone: "destructive",
      title: `Withdraw the invitation to ${row.email}?`,
      description: "Its link stops working at once.",
      consequence: "To bring them in later, invite them again.",
      confirmLabel: "Withdraw invitation",
      action: async () => {
        await revokeInvitation(row.id);
        await queryClient.invalidateQueries({
          queryKey: invitationKeys.all(),
        });
      },
    });
    if (withdrawn) {
      toast.success(`Invitation to ${row.email} withdrawn`);
    }
    return;
  }
  if (row.isAdmin && adminCount <= 1) {
    await confirm({
      tone: "blocked",
      title: `${row.name} is the only admin`,
      reason: `Make someone else an admin first, so ${organization} keeps one.`,
    });
    return;
  }
  const removed = await confirm({
    tone: "destructive",
    title: `Remove ${row.name} from ${organization}?`,
    description: `${row.name} loses access immediately. What they made stays in the organisation.`,
    consequence: "To bring them back, invite them again.",
    confirmLabel: "Remove member",
    confirmIcon: UserMinus,
    action: async () => {
      await removeMember(row.email);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: memberKeys.all() }),
        queryClient.invalidateQueries({ queryKey: groupKeys.all() }),
      ]);
    },
  });
  if (removed) {
    toast.success(`${row.name} removed from ${organization}`);
  }
}
