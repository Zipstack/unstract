import { Dialog, DialogContent, DialogHeader } from "@v1/components/ui/dialog";
import { InlineAlert } from "@v1/components/ui/feedback";
import type { OrgGroup, OrgMember, ShareAccess } from "@v1/services/sharing";
import type { ReactElement, ReactNode } from "react";
import { ShareAccessForm } from "./ShareAccessForm";

export type GalleryEntry = Readonly<{ name: string; element: ReactElement }>;

const MEMBERS: readonly OrgMember[] = [
  ["1", "jagadeeswaran@zipstack.com"],
  ["2", "vikash@zipstack.com"],
  ["3", "tanushree@zipstack.com"],
  ["4", "nageshwaran@zipstack.com"],
].map(([id = "", email = ""]) => ({
  id,
  email,
  isAdmin: false,
  isServiceAccount: false,
}));

const GROUPS: readonly OrgGroup[] = [
  { id: 11, name: "Platform team", memberCount: 24 },
  { id: 12, name: "Finance", memberCount: 6 },
];

/** Frame L08: the creator, a co-owner and a group. */
const SHARED: ShareAccess = {
  owners: [
    { id: "1", email: "jagadeeswaran@zipstack.com" },
    { id: "2", email: "vikash@zipstack.com" },
  ],
  sharedUsers: [{ id: "3", email: "tanushree@zipstack.com" }],
  sharedGroups: [{ id: 11, name: "Platform team" }],
  sharedToOrg: false,
  createdBy: "1",
};

const ORG_WIDE: ShareAccess = { ...SHARED, sharedToOrg: true };

const SOLE_OWNER: ShareAccess = {
  owners: [{ id: "1", email: "jagadeeswaran@zipstack.com" }],
  sharedUsers: [],
  sharedGroups: [],
  sharedToOrg: false,
  createdBy: "1",
};

const noop = (): void => undefined;

function ShareDialog({
  access,
  canEdit = true,
  error,
}: Readonly<{ access: ShareAccess; canEdit?: boolean; error?: ReactNode }>) {
  return (
    <Dialog defaultOpen>
      <DialogContent size="md">
        <DialogHeader
          title="Share “Sonnet 5 bedrock”"
          description="Co-owners can edit this profile and use it in their own workflows"
        />
        <ShareAccessForm
          access={access}
          members={MEMBERS}
          groups={GROUPS}
          selfId="1"
          orgName="Zipstack"
          orgShareDescription="Everyone can use the profile in a workflow · only co-owners can edit it"
          canEdit={canEdit}
          error={error}
          onApply={noop}
        />
      </DialogContent>
    </Dialog>
  );
}

export const SHARE_ACCESS_GALLERY: readonly GalleryEntry[] = [
  {
    name: "Shared with people and a group",
    element: <ShareDialog access={SHARED} />,
  },
  {
    name: "Shared with the whole organisation",
    element: <ShareDialog access={ORG_WIDE} />,
  },
  { name: "Last owner", element: <ShareDialog access={SOLE_OWNER} /> },
  {
    name: "Read-only",
    element: <ShareDialog access={SHARED} canEdit={false} />,
  },
  {
    name: "Apply failed",
    element: (
      <ShareDialog
        access={SHARED}
        error={
          <InlineAlert
            kind="error"
            title="You can't remove other people's access."
          >
            1 of 2 changes were saved; the other 1 were not. The list shows the
            access as it is now.
          </InlineAlert>
        }
      />
    ),
  },
];
