# Share access

One share dialog for every shareable resource (design frames L08, A08, G04).
Import from `@v1/components/patterns/share-access`.

```tsx
import { ShareAccessDialog } from "@v1/components/patterns/share-access";
import { shareAdapters } from "@v1/services/sharing";

<ShareAccessDialog
  open={open}
  onOpenChange={setOpen}
  adapter={shareAdapters.adapter}
  resourceId={profile.id}
  resourceName={profile.adapter_name}
  description="Co-owners can edit this profile and use it in their own workflows"
  orgShareDescription="Everyone can use the profile in a workflow · only co-owners can edit it"
  canEdit={isOwner || session.user.isAdmin}
  onApplied={() => queryClient.invalidateQueries({ queryKey: adapterKeys.all() })}
/>;
```

## The contract

A resource supplies its endpoints as a `ShareAdapter` (`services/sharing.ts`);
the dialog is otherwise the same everywhere.

| Member | Does |
| --- | --- |
| `resource` | Names the resource in query keys |
| `getAccess(id)` | Reads the access list (`<resource>/{id}/users/`, or `<resource>/users/{id}/`) as a `ShareAccess` |
| `share(id, update)` | `POST <resource>/{id}/share/` with only the axes given (`sharedUsers`, `sharedGroups`, `sharedToOrg`) |
| `addOwner(id, userId)` / `removeOwner(id, userId)` | `POST <resource>/{id}/owners/`, `DELETE <resource>/{id}/owners/{userId}/` |

`shareAdapters` has one for each shareable resource: `adapter` (LLMs,
embeddings, vector DBs, text extractors), `connector`, `promptStudio`,
`workflow`, `pipeline` (ETL and task pipelines) and `apiDeployment`. A new
shareable resource adds one there: backend URLs live only in `services/`.

## Props

| Prop | Type | |
| --- | --- | --- |
| `open`, `onOpenChange` | | controlled; nothing is read while closed |
| `adapter` | `ShareAdapter` | the resource's endpoints |
| `resourceId`, `resourceName` | `string` | the title is Share “{resourceName}” |
| `description` | `string` | the line under the title, worded for the resource |
| `orgShareDescription` | `string` | the switch's second line |
| `allowOrgShare` | `boolean`, default `true` | false hides the organisation-wide switch |
| `canEdit` | `boolean` | the resource decides (owner or admin); false shows the list with Close only |
| `onApplied` | `() => void` | after an Apply that saved anything, also one that stopped partway, e.g. to refresh the list |

## Behaviour

- **Staged.** Every change (the switch, Add, the row menus) is staged; Apply
  sends them, Cancel drops them. Chips picked but not yet added are applied
  too. While Apply runs every control is locked.
- **Changed underneath.** If the access list changes while you have unsaved
  changes (another owner, or a refused Apply's re-read), your changes are
  kept and a warning offers Start over, which shows the new list and clears
  the last Apply's error. With nothing unsaved the new list just shows.
- **Search.** People by name or e-mail and groups by name, in one picker
  (`PrincipalPicker`). Never offered: yourself, service accounts, anyone or
  any group already listed, and an owner removed in this draft (adding them
  back would drop their ownership first; Cancel brings them back). Admins are
  offered, so a resource whose only owner left can get an owner again. An
  admin left at Can use is not saved (they already have access, and the share
  would e-mail them); their row says so.
- **Organisation-wide.** With the switch on, the list shows owners and
  co-owners only and the picker is hidden. People and groups stay shared
  underneath, so switching it off again brings them back.
- **Access list.** The creator ("Owner"), co-owners, then people and groups
  ("Can use"). A person's row menu has Make co-owner and Remove access; an
  owner's and a group's, Remove access. A person no longer in the
  organisation has Remove access only, as the backend makes only members
  owners. There is no demotion to "Can use":
  the backend has no atomic one, and removing the owner row first would clear
  the user's adapter defaults and mail them that they lost access.
- **Last-owner guard.** An owner can lose ownership only while another owner
  who is still in the organisation remains (as the backend checks). Otherwise
  the row has no menu, and a line under the list says why.
- **Apply order.** New owners, then other owners removed, then one share call
  with only the changed axes, then your own removal last. It stops at the
  first failure, shows how many changes were saved with the request id, and
  reads the access list again. If some were saved, the dialog shows what the
  backend holds; if none were, your changes stay for another try. If that
  read fails, your changes stay on show but every control is locked (another
  Apply would resend the saved steps), the error says the list may be out of
  date, and its Retry reads the list again.
  After you give up your own ownership the list is not read again (you may
  no longer see it); the dialog closes.
- **States.** A skeleton while the access list, members and groups load; a
  failed read shows its error with Retry. Reopened, the dialog shows the
  cached list locked until it is read again, so no Apply is planned from an
  old list.
- **Known limit.** The `users/` reads leave service accounts out of
  `shared_users`, and the share call replaces the whole set, so an Apply that
  changes people drops a service account shared directly; the fix is on the
  backend.

## Pieces

- `PrincipalPicker`: the people and group `MultiSelect`, values
  `user:<id>` / `group:<id>` (`parsePrincipal`). Leave `groups` out for a
  people-only picker.
- `ShareAccessForm`: the dialog body and footer over loaded data (the
  gallery renders it).
- `useShareAccess(adapter, id, enabled)` and `useApplyShare(adapter, id)`:
  the three reads and the Apply mutation.
- `draft.ts`: the staged state, `planChanges()` and the last-owner guard,
  as pure functions.
- `services/sharing.ts` also exports `sharingQueries.members()` and
  `sharingQueries.groups()` for any page that lists the organisation's
  people or groups.

## Tests

`draft.test.ts` (guard, plan order, rows), `ShareAccessDialog.test.tsx`
(two resources, the switch, group sharing, promotion, removing yourself, partial
failure, read-only), `PrincipalPicker.test.tsx`, and `markup.test.tsx`,
which snapshots every `share-access.gallery.tsx` entry into
`__snapshots__/markup.md` and runs axe on each.
