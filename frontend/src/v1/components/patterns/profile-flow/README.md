# Profile flows

One add, test, edit and delete flow for adapter profiles (LLM, embedding,
vector DB, text extractor, OCR) and connectors (P2-T05, UN-4335). Import from
`@v1/components/patterns/profile-flow`. The five settings lists (P3-T01…T05),
workspace setup (P2-T09), the Workflows connector steps (P5-T17) and Prompt
Studio profiles (P5-T06) build on it, so the exports below are a contract: add
to them, do not rename them.

## Target

Every export takes a `ProfileTarget`, the one switch between kinds:

```ts
{ kind: "adapter", adapterType: "LLM" | "EMBEDDING" | "VECTOR_DB" | "X2TEXT" | "OCR" }
{ kind: "connector", modes?: ConnectorMode[] } // default ["FILESYSTEM", "DATABASE"], as v0
```

## Add or edit

```tsx
<ProfileFlowDialog
  target={{ kind: "adapter", adapterType: "LLM" }}
  open={open}
  onOpenChange={setOpen}
  editId={profile?.id}          // edit this profile; leave out to add one
  providerId="openai|502ecf49-…" // optional: skip step one (a picker that knows it)
  onSaved={(profile) => select(profile.id)}
/>
```

- **Step one**: a logo grid with search, Popular first, then all providers A–Z.
  No Op adapters are never listed (D12). Names are normalised for display
  (`normaliseProviderName`: "AzureOpenAIEmbedding" reads "Azure OpenAI").
- **Step two**: the provider's JSON schema as a form, through
  `@v1/components/patterns/schema-form` (P1-T20): `withDefaults` seeds it,
  `validate` checks it and `submitValues` builds the payload, which keeps the
  stored keys the form does not show. A stored sign-in is dropped once the
  form authenticates another way. A schema that fails to load shows an error
  with Retry and keeps the provider chosen.
- **Test connection** sends the unsaved settings and shows Connected, or the
  failure with the server's cause and request id. Changing a setting clears
  the result. Saving without a test is allowed; the profile then shows the
  status the server holds (`never_tested` until P2-T12 records a result).
- **OAuth connectors** (Google Drive, SharePoint with OAuth) sign in through
  the existing popup and land back on step two. A new connector can be tested
  or saved only once signed in; an edited one keeps its stored tokens unless
  the user signs in again. A blocked popup shows an inline instruction with a
  retry link. The popup reports through v0's `/oauth-status` page, unchanged.
- **Edit** opens the same form prefilled with the saved settings. Settings the
  form does not show are kept as stored: OAuth tokens, and object settings such
  as Vertex AI's `safety_settings` (a new profile sends their defaults). Fields
  of a branch that is no longer chosen are dropped. A field a change reveals
  starts at its default.
- A sign-in window closed before it reports frees the button again.
- Escape, an outside click, × and Cancel ask "Discard your changes?" once
  the form differs from where it started or a sign-in happened; an untouched
  form closes at once, and a save closes without asking.
- The dialog closes after a save, refreshes every query of the kind and calls
  `onSaved` with the saved `Profile`.

## The list, details and delete

```tsx
<ProfileList
  target={{ kind: "adapter", adapterType: "LLM" }}
  title="LLMs"
  contextBar={ContextBar}               // from @v1/shell
  drawerSections={(p) => <Health profile={p} />} // P2-T12's health and Used in
  usedIn={(p) => openUsedIn(p.id)}
/>
```

- `ProfileList` is one kind's list page on the resource list pattern
  (`@v1/components/patterns/resource-list`): the context bar with New, the
  search toolbar, the table (sorted and paged in the browser, held in the
  URL), Edit and Delete per row, the details drawer (deep-linked by `?id=`),
  and the empty, loading and error states. `prefix` keeps the URL parameters
  of several lists on one page apart (`llm.q`, `llm.id`).
- `profileDrawer({ api, permissions, onEdit, sections })` is the drawer it
  passes the pattern, for a page that builds its own `ResourceList`: the test
  status, the configuration and About, with Edit, and the list's own Delete.
- `useDeleteProfile(api, { usedIn })` is the pattern's `remove`: the
  confirm's text, the delete, and the server's reason when it refuses because
  the profile is in use (409), with a link to Used in when `usedIn` is given.
  It refreshes the kind's queries but not the deleted profile's own settings.
- `GroupedProfiles` groups rows by provider, A–Z with counts (L15, C15). The
  list does not show it yet: in the designs grouping is the table sorted by
  provider, which the settings list pages (P3-T01…T05) add.
- `useProfilePermissions`: `canAdd` from the capability settings (PB-T04),
  `canEdit` / `canDelete` from ownership (P0-T06). As the backend and v0
  allow: an Unstract-provisioned adapter can be deleted by any member and
  edited by no one, and a deprecated one can no longer be edited. Views remove what the user
  may not do; they never show it disabled. The drawer shows an adapter's
  settings only to owners and admins, as the backend allows: an object's own
  settings under its label (`Proxy · Host`), secrets as "Stored encrypted",
  and hidden fields never.

## Data

`profileApi(target)` is the only place that knows adapters from connectors. It
returns query options (`list`, `providers`, `form`, `settings`) and the
mutations (`test`, `create`, `update`, `remove`). Keys extend the services'
keys, so `invalidateQueries({ queryKey: api.allKey() })` refreshes everything
of the kind. Endpoints (this task changed two backend answers: an
expired sign-in on a connector test or update now returns 408):

| Action | Adapter | Connector |
| --- | --- | --- |
| Providers | `supported_adapters/?adapter_type=` | `supported_connectors/` |
| Schema | `adapter_schema/?id=` | `connector_schema/?id=` (`oauth`, `python_social_auth_backend`) |
| Test | `test_adapters/` (name stays in the metadata) | `test_connectors/` (OAuth key inside the metadata) |
| Save | `POST adapter/`, `PATCH adapter/<id>/` | `POST connector/`, `PATCH connector/<id>/` (OAuth key as `?oauth-key=`) |
| Delete | `DELETE adapter/<id>/` (409 when in use) | `DELETE connector/<id>/` (409 when in use) |
| OAuth | | `GET /api/v1/oauth/cache-key/<backend>`, popup on `/api/v1/oauth/login/<backend>` |

## Seams

- `/:orgName/v1-demo/profiles` (dev routes only) mounts every kind's
  `ProfileList`, each with its own URL prefix, for the E2E run and dev
  testing, until the settings list pages register.
