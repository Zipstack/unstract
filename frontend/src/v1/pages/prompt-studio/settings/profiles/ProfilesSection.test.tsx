import { screen, waitFor, within } from "@testing-library/react";
import { ConfirmHost } from "@v1/components/ui/dialog";
import { type NotifyInput, setNotifier } from "@v1/lib/notify";
import {
  type LlmProfile,
  promptProfileKeys,
} from "@v1/services/promptProfiles";
import {
  apiPath,
  DEFAULT_SESSION,
  HttpResponse,
  http,
  mockApi,
  renderV1,
} from "@v1/test";
import {
  ADAPTER_IDS,
  makeProfile,
  profileFixtures,
  SETTINGS_TOOL_ID,
  settingsHandlers,
} from "@v1/test/fixtures/promptStudioSettings";
import { afterEach, beforeEach, expect, it, onTestFinished, vi } from "vitest";
import { ProfilesSection } from "./ProfilesSection";

const S = DEFAULT_SESSION;
const LIST = apiPath(
  S,
  `/prompt-studio/prompt-studio-profile/${SETTINGS_TOOL_ID}/`,
);
const CREATE = apiPath(S, `/prompt-studio/profilemanager/${SETTINGS_TOOL_ID}`);
const one = (id: string) => apiPath(S, `/prompt-studio/profile-manager/${id}/`);
const [first, second] = profileFixtures.three as [LlmProfile, LlmProfile];

let shown: NotifyInput[] = [];
let unregister: () => void = () => undefined;
beforeEach(() => {
  shown = [];
  unregister = setNotifier({
    show: (input) => {
      shown.push(input);
      return String(shown.length);
    },
    dismiss: () => undefined,
  });
});
afterEach(() => unregister());

/** The list endpoint answers whatever `rows` holds now; returns a setter. */
function serveProfiles(initial: readonly LlmProfile[] = profileFixtures.three) {
  let rows = initial;
  mockApi(
    http.get(LIST, () => HttpResponse.json(rows)),
    ...settingsHandlers(S).filter((_, i) => i !== 1),
  );
  return (next: readonly LlmProfile[]) => {
    rows = next;
  };
}

function renderSection(onDirtyChange = vi.fn()) {
  const view = renderV1(
    <>
      <ProfilesSection
        toolId={SETTINGS_TOOL_ID}
        readOnly={false}
        onDirtyChange={onDirtyChange}
      />
      <ConfirmHost />
    </>,
  );
  return { ...view, onDirtyChange };
}

async function fillNewProfile(
  user: ReturnType<typeof renderSection>["user"],
  name = "prod",
) {
  await user.type(screen.getByLabelText("Name"), name);
  await user.selectOptions(
    await screen.findByLabelText("LLM"),
    await screen.findByRole("option", { name: "gpt-4o" }),
  );
  await user.selectOptions(
    screen.getByLabelText("Embedding Model"),
    await screen.findByRole("option", { name: "az-embed-ada-002" }),
  );
  await user.selectOptions(
    screen.getByLabelText("Vector Database"),
    await screen.findByRole("option", { name: "postgres neon db" }),
  );
  await user.selectOptions(
    screen.getByLabelText("Text Extractor"),
    await screen.findByRole("option", { name: "LLM Whisperer V2" }),
  );
}

it("lists each profile with its adapters and marks the default", async () => {
  serveProfiles();
  renderSection();
  const row = (await screen.findByRole("cell", { name: "test" })).closest("tr");
  expect(row).not.toBeNull();
  expect(
    within(row as HTMLElement)
      .getAllByRole("cell")
      .slice(0, 5)
      .map((c) => c.textContent),
  ).toEqual([
    "test",
    "gpt-4o",
    "az-embed-ada-002",
    "postgres neon db",
    "LLM Whisperer V2",
  ]);
  expect(
    screen.getByRole("radio", { name: "Make test3 the default" }),
  ).toBeChecked();
});

it("shows an empty state when the project has no profiles", async () => {
  serveProfiles([]);
  renderSection();
  expect(await screen.findByText(/No LLM profiles yet/)).toBeVisible();
});

const withDefault = (id: string): LlmProfile[] =>
  profileFixtures.three.map((p) => ({ ...p, is_default: p.profile_id === id }));

/** A promise a handler waits on, and what lets it go. */
function hold() {
  let release: () => void = () => undefined;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { held, release: () => release() };
}

it("makes another profile the default", async () => {
  const setRows = serveProfiles();
  let sent: unknown;
  mockApi(
    http.patch(LIST, async ({ request }) => {
      sent = await request.json();
      setRows(withDefault(second.profile_id));
      return HttpResponse.json({ default_profile: second.profile_id });
    }),
  );
  const { user } = renderSection();
  await user.click(
    await screen.findByRole("radio", { name: "Make test the default" }),
  );
  await waitFor(() =>
    expect(
      screen.getByRole("radio", { name: "Make test the default" }),
    ).toBeChecked(),
  );
  expect(sent).toEqual({ default_profile: second.profile_id });
});

it("offers no delete while the default is changing", async () => {
  const setRows = serveProfiles();
  const { held, release } = hold();
  mockApi(
    http.patch(LIST, async () => {
      await held;
      setRows(withDefault(second.profile_id));
      return HttpResponse.json({ default_profile: second.profile_id });
    }),
  );
  const { user } = renderSection();
  await user.click(
    await screen.findByRole("radio", { name: "Make test the default" }),
  );
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Delete test" })).toBeDisabled(),
  );
  release();
  expect(
    await screen.findByRole("button", { name: "Delete test3" }),
  ).toBeEnabled();
});

it("keeps the new default when an older list answer lands after it", async () => {
  const setRows = serveProfiles();
  const { held, release } = hold();
  mockApi(
    http.patch(LIST, () => {
      setRows(withDefault(second.profile_id));
      return HttpResponse.json({ default_profile: second.profile_id });
    }),
  );
  const { user, queryClient } = renderSection();
  const radio = await screen.findByRole("radio", {
    name: "Make test the default",
  });
  // A refresh that read the old default before the change.
  mockApi(
    http.get(
      LIST,
      async () => {
        await held;
        return HttpResponse.json(profileFixtures.three);
      },
      { once: true },
    ),
  );
  void queryClient.invalidateQueries({
    queryKey: promptProfileKeys.list(SETTINGS_TOOL_ID),
  });
  await user.click(radio);
  await waitFor(() => expect(radio).toBeChecked());
  release();
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(radio).toBeChecked();
});

it("never offers to delete the default profile", async () => {
  serveProfiles();
  renderSection();
  expect(
    await screen.findByRole("button", {
      name: "test3 is the default and cannot be deleted",
    }),
  ).toBeDisabled();
});

it("deletes a profile after confirming, and not without", async () => {
  const setRows = serveProfiles();
  const deleted: string[] = [];
  mockApi(
    http.delete(one(second.profile_id), () => {
      deleted.push(second.profile_id);
      setRows([first]);
      return new HttpResponse(null, { status: 204 });
    }),
  );
  // Only Date is faked, to pass the confirm's 400 ms answer guard.
  vi.useFakeTimers({ toFake: ["Date"] });
  onTestFinished(() => {
    vi.useRealTimers();
  });
  const passGuard = () => vi.setSystemTime(Date.now() + 400);
  const { user } = renderSection();
  const remove = await screen.findByRole("button", { name: "Delete test" });
  await user.click(remove);
  const asked = await screen.findByRole("alertdialog", {
    name: "Delete test?",
  });
  expect(within(asked).getByText("This cannot be undone.")).toBeVisible();
  passGuard();
  await user.click(within(asked).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(deleted).toEqual([]);
  await user.click(remove);
  const again = await screen.findByRole("alertdialog", {
    name: "Delete test?",
  });
  passGuard();
  await user.click(within(again).getByRole("button", { name: "Delete" }));
  await waitFor(() =>
    expect(screen.queryByRole("cell", { name: "test" })).toBeNull(),
  );
  expect(deleted).toEqual([second.profile_id]);
});

it("adds a profile, saving an overlap equal to the chunk size as v0 does", async () => {
  const setRows = serveProfiles();
  let sent: Record<string, unknown> | undefined;
  mockApi(
    http.post(CREATE, async ({ request }) => {
      sent = (await request.json()) as Record<string, unknown>;
      const created = makeProfile({
        profile_id: "new-id",
        profile_name: "prod",
        is_default: false,
      });
      setRows([...profileFixtures.three, created]);
      return HttpResponse.json(created, { status: 201 });
    }),
  );
  const { user, onDirtyChange } = renderSection();
  await user.click(
    await screen.findByRole("button", { name: "Add New LLM Profile" }),
  );
  expect(
    screen.getByRole("region", { name: "Add New LLM Profile" }),
  ).toBeVisible();
  expect(onDirtyChange).toHaveBeenLastCalledWith(false);
  await fillNewProfile(user);
  expect(onDirtyChange).toHaveBeenLastCalledWith(true);
  const size = screen.getByLabelText("Chunk size");
  const overlap = screen.getByLabelText("Chunk overlap");
  await user.clear(size);
  await user.type(size, "1024");
  await user.clear(overlap);
  await user.type(overlap, "1024");
  await user.click(screen.getByLabelText("Reindex on save"));
  // Overlap equal to the size saves, as in v0.
  await user.click(screen.getByRole("button", { name: "Save profile" }));
  await screen.findByRole("cell", { name: "prod" });
  expect(sent).toEqual({
    profile_name: "prod",
    llm: ADAPTER_IDS.llm2,
    embedding_model: ADAPTER_IDS.embedding,
    vector_store: ADAPTER_IDS.vectorDb,
    x2text: ADAPTER_IDS.x2text,
    chunk_size: 1024,
    chunk_overlap: 1024,
    reindex: true,
    retrieval_strategy: "simple",
    similarity_top_k: 3,
    section: "Default",
    prompt_studio_tool: SETTINGS_TOOL_ID,
  });
  expect(shown.map((n) => n.title)).toContain("Profile saved");
  expect(onDirtyChange).toHaveBeenLastCalledWith(false);
});

it("makes a project's first profile its default", async () => {
  const setRows = serveProfiles([]);
  let defaulted: unknown;
  mockApi(
    http.post(CREATE, () => {
      const created = makeProfile({ profile_id: "first", is_default: false });
      setRows([created]);
      return HttpResponse.json(created, { status: 201 });
    }),
    http.patch(LIST, async ({ request }) => {
      defaulted = await request.json();
      return HttpResponse.json({ default_profile: "first" });
    }),
  );
  const { user } = renderSection();
  await user.click(
    await screen.findByRole("button", { name: "Add New LLM Profile" }),
  );
  await fillNewProfile(user, "first");
  await user.click(screen.getByRole("button", { name: "Save profile" }));
  await waitFor(() => expect(defaulted).toEqual({ default_profile: "first" }));
});

it("refreshes the list only after the first profile is the default", async () => {
  const events: string[] = [];
  let rows: readonly LlmProfile[] = [];
  mockApi(
    http.get(LIST, () => {
      events.push("list");
      return HttpResponse.json(rows);
    }),
    ...settingsHandlers(S).filter((_, i) => i !== 1),
    http.post(CREATE, () => {
      const created = makeProfile({ profile_id: "first", is_default: false });
      rows = [{ ...created, is_default: true }];
      return HttpResponse.json(created, { status: 201 });
    }),
    http.patch(LIST, async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
      events.push("default");
      return HttpResponse.json({ default_profile: "first" });
    }),
  );
  const { user } = renderSection();
  await user.click(
    await screen.findByRole("button", { name: "Add New LLM Profile" }),
  );
  await fillNewProfile(user, "first");
  events.length = 0;
  await user.click(screen.getByRole("button", { name: "Save profile" }));
  await waitFor(() => expect(events).toContain("list"));
  expect(events[0]).toBe("default");
});

it("lists the first profile while it is being made the default", async () => {
  let release: () => void = () => undefined;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  const setRows = serveProfiles([]);
  mockApi(
    http.post(CREATE, () => {
      const created = makeProfile({
        profile_id: "first",
        profile_name: "first",
        is_default: false,
      });
      setRows([{ ...created, is_default: true }]);
      return HttpResponse.json(created, { status: 201 });
    }),
    http.patch(LIST, async () => {
      await held;
      return HttpResponse.json({ default_profile: "first" });
    }),
  );
  const { user } = renderSection();
  await user.click(
    await screen.findByRole("button", { name: "Add New LLM Profile" }),
  );
  await fillNewProfile(user, "first");
  await user.click(screen.getByRole("button", { name: "Save profile" }));
  expect(await screen.findByRole("cell", { name: "first" })).toBeVisible();
  expect(screen.queryByText(/No LLM profiles yet/)).toBeNull();
  release();
  await waitFor(() =>
    expect(
      screen.getByRole("radio", { name: "Make first the default" }),
    ).toBeChecked(),
  );
});

it("says so when the first profile could not be made the default", async () => {
  const setRows = serveProfiles([]);
  mockApi(
    http.post(CREATE, () => {
      const created = makeProfile({
        profile_id: "first",
        profile_name: "first",
        is_default: false,
      });
      setRows([created]);
      return HttpResponse.json(created, { status: 201 });
    }),
    http.patch(LIST, () => HttpResponse.json({}, { status: 500 })),
  );
  const { user } = renderSection();
  await user.click(
    await screen.findByRole("button", { name: "Add New LLM Profile" }),
  );
  await fillNewProfile(user, "first");
  await user.click(screen.getByRole("button", { name: "Save profile" }));
  await waitFor(() =>
    expect(shown.map((n) => n.title)).toContain(
      "Profile saved, but it is not the default",
    ),
  );
  expect(shown.filter((n) => n.kind === "error")).toEqual([]);
  expect(await screen.findByRole("cell", { name: "first" })).toBeVisible();
});

it("refuses a name another profile of the project has", async () => {
  serveProfiles();
  const { user } = renderSection();
  await user.click(
    await screen.findByRole("button", { name: "Add New LLM Profile" }),
  );
  await fillNewProfile(user, "test4");
  await user.click(screen.getByRole("button", { name: "Save profile" }));
  expect(
    await screen.findByText("A profile with this name already exists"),
  ).toBeVisible();
});

it("warns instead of confirming when the LLM may not read images", async () => {
  serveProfiles();
  mockApi(
    http.post(CREATE, () =>
      HttpResponse.json(
        makeProfile({ profile_id: "v", vision_warning: "No vision support." }),
        { status: 201 },
      ),
    ),
  );
  const { user } = renderSection();
  await user.click(
    await screen.findByRole("button", { name: "Add New LLM Profile" }),
  );
  await fillNewProfile(user);
  await user.click(screen.getByRole("button", { name: "Save profile" }));
  await waitFor(() =>
    expect(shown).toContainEqual(
      expect.objectContaining({
        kind: "warning",
        description: "No vision support.",
      }),
    ),
  );
});

it("shows the backend's refusal in the form", async () => {
  serveProfiles();
  mockApi(
    http.post(CREATE, () =>
      HttpResponse.json(
        {
          type: "client_error",
          errors: [
            {
              code: "permission_denied",
              detail:
                "Maximum number of profiles (max 4) per prompt studio project has been reached.",
              attr: null,
            },
          ],
        },
        { status: 403 },
      ),
    ),
  );
  const { user } = renderSection();
  await user.click(
    await screen.findByRole("button", { name: "Add New LLM Profile" }),
  );
  await fillNewProfile(user);
  await user.click(screen.getByRole("button", { name: "Save profile" }));
  expect(await screen.findByText(/Maximum number of profiles/)).toBeVisible();
});

it("stops adding at four profiles", async () => {
  serveProfiles([
    ...profileFixtures.three,
    makeProfile({ profile_id: "p4", profile_name: "four", is_default: false }),
  ]);
  renderSection();
  expect(
    await screen.findByRole("button", { name: "Add New LLM Profile" }),
  ).toBeDisabled();
  expect(screen.getByText("A project has at most 4 profiles.")).toBeVisible();
});

it("edits a profile by its adapter ids and keeps one the user cannot see", async () => {
  serveProfiles([
    makeProfile({
      x2text: "Unshared extractor",
      x2text_id: "99999999-9999-4999-8999-999999999999",
      chunk_size: 1024,
      chunk_overlap: 128,
      reindex: true,
      retrieval_strategy: "fusion",
      similarity_top_k: 7,
    }),
  ]);
  let sent: Record<string, unknown> | undefined;
  mockApi(
    http.put(one(first.profile_id), async ({ request }) => {
      sent = (await request.json()) as Record<string, unknown>;
      return HttpResponse.json(makeProfile());
    }),
  );
  const { user } = renderSection();
  await user.click(await screen.findByRole("button", { name: "Edit test3" }));
  expect(
    screen.getByRole("region", { name: "Edit LLM Profile" }),
  ).toBeVisible();
  expect(screen.getByLabelText("Name")).toHaveValue("test3");
  await waitFor(() =>
    expect(screen.getByLabelText("LLM")).toHaveValue(ADAPTER_IDS.llm),
  );
  expect(
    screen.getByRole("option", { name: "Unshared extractor" }),
  ).toBeDisabled();
  expect(screen.getByLabelText("Matching count limit")).toHaveValue("7");
  expect(await screen.findByText(/LLM context 200000/)).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Save profile" }));
  await waitFor(() =>
    expect(sent).toEqual({
      profile_name: "test3",
      llm: ADAPTER_IDS.llm,
      embedding_model: ADAPTER_IDS.embedding,
      vector_store: ADAPTER_IDS.vectorDb,
      x2text: "99999999-9999-4999-8999-999999999999",
      chunk_size: 1024,
      chunk_overlap: 128,
      reindex: true,
      retrieval_strategy: "fusion",
      similarity_top_k: 7,
      section: "Default",
      prompt_studio_tool: SETTINGS_TOOL_ID,
    }),
  );
});

it("limits a profile to a section picked in Advanced settings", async () => {
  serveProfiles([makeProfile({ section: null })]);
  let sent: Record<string, unknown> | undefined;
  mockApi(
    http.put(one(makeProfile().profile_id), async ({ request }) => {
      sent = (await request.json()) as Record<string, unknown>;
      return HttpResponse.json(makeProfile());
    }),
  );
  const { user } = renderSection();
  await user.click(
    await screen.findByRole("button", {
      name: `Edit ${makeProfile().profile_name}`,
    }),
  );
  // Editing opens Advanced settings.
  expect(screen.getByLabelText("Limit to section")).toHaveTextContent(
    "No limit",
  );
  await user.click(screen.getByLabelText("Limit to section"));
  await user.click(await screen.findByRole("option", { name: "Default" }));
  await user.click(screen.getByRole("button", { name: "Save profile" }));
  await waitFor(() => expect(sent?.section).toBe("Default"));
});

it("leaves the context window out when the backend does not know it", async () => {
  serveProfiles();
  let answered = false;
  mockApi(
    http.get(apiPath(S, "/adapter/info/:id/"), ({ params }) => {
      answered = true;
      return HttpResponse.json({ id: params.id, context_window_size: 0 });
    }),
  );
  const { user } = renderSection();
  await user.click(await screen.findByRole("button", { name: "Edit test3" }));
  await screen.findByText(/≈ 0.0k tokens/);
  await waitFor(() =>
    expect(screen.getByLabelText("LLM")).toHaveValue(ADAPTER_IDS.llm),
  );
  await waitFor(() => expect(answered).toBe(true));
  await waitFor(() =>
    expect(screen.getByLabelText("Chunk size")).toBeVisible(),
  );
  expect(screen.queryByText(/LLM context/)).toBeNull();
});

it("moves focus to the field the backend refused", async () => {
  serveProfiles();
  mockApi(
    http.put(one(first.profile_id), () =>
      HttpResponse.json(
        {
          type: "validation_error",
          errors: [
            {
              code: "invalid",
              detail: "This name is taken.",
              attr: "profile_name",
            },
          ],
        },
        { status: 400 },
      ),
    ),
  );
  const { user } = renderSection();
  await user.click(await screen.findByRole("button", { name: "Edit test3" }));
  await waitFor(() =>
    expect(screen.getByLabelText("LLM")).toHaveValue(ADAPTER_IDS.llm),
  );
  // happy-dom focuses a field in a disabled fieldset; browsers do not. So
  // check the lock at the moment focus arrives.
  const name = screen.getByLabelText("Name");
  const lockedAtFocus: boolean[] = [];
  name.addEventListener("focus", () =>
    lockedAtFocus.push(name.closest("fieldset")?.disabled ?? false),
  );
  await user.click(screen.getByRole("button", { name: "Save profile" }));
  expect(await screen.findByText("This name is taken.")).toBeVisible();
  await waitFor(() => expect(name).toHaveFocus());
  expect(lockedAtFocus).toEqual([false]);
});

it("keeps Cancel disabled while the profile saves", async () => {
  serveProfiles();
  let release: () => void = () => undefined;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  mockApi(
    http.put(one(first.profile_id), async () => {
      await held;
      return HttpResponse.json(makeProfile());
    }),
  );
  const { user } = renderSection();
  await user.click(await screen.findByRole("button", { name: "Edit test3" }));
  await waitFor(() =>
    expect(screen.getByLabelText("LLM")).toHaveValue(ADAPTER_IDS.llm),
  );
  await user.click(screen.getByRole("button", { name: "Save profile" }));
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled(),
  );
  release();
});

it("locks the fields while the profile saves, so no edit is left unsaved", async () => {
  serveProfiles();
  let release: () => void = () => undefined;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  mockApi(
    http.put(one(first.profile_id), async () => {
      await held;
      return HttpResponse.json(makeProfile());
    }),
  );
  const { user } = renderSection();
  await user.click(await screen.findByRole("button", { name: "Edit test3" }));
  await waitFor(() =>
    expect(screen.getByLabelText("LLM")).toHaveValue(ADAPTER_IDS.llm),
  );
  await user.click(screen.getByRole("button", { name: "Save profile" }));
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled(),
  );
  const name = screen.getByLabelText("Name");
  await user.type(name, "-late");
  expect(name).toHaveValue("test3");
  for (const label of [
    "LLM",
    "Chunk size",
    "Chunk overlap",
    "Reindex on save",
    "Matching count limit",
  ]) {
    expect(screen.getByLabelText(label)).toBeDisabled();
  }
  // The Radix selects open on pointerdown, which a disabled fieldset lets through.
  for (const label of ["Retrieval strategy", "Limit to section"]) {
    await user.click(screen.getByLabelText(label));
    expect(screen.queryByRole("listbox")).toBeNull();
  }
  release();
  expect(await screen.findByRole("cell", { name: "test4" })).toBeVisible();
});

it("goes back to the list on Cancel", async () => {
  serveProfiles();
  const { user } = renderSection();
  await user.click(await screen.findByRole("button", { name: "Edit test" }));
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  expect(await screen.findByRole("cell", { name: "test4" })).toBeVisible();
});

it("shows the strategy's description and opens Advanced settings with an error", async () => {
  serveProfiles();
  const { user } = renderSection();
  await user.click(
    await screen.findByRole("button", { name: "Add New LLM Profile" }),
  );
  expect(screen.queryByLabelText("Retrieval strategy")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Advanced settings" }));
  await user.click(screen.getByLabelText("Retrieval strategy"));
  await user.click(
    await screen.findByRole("option", {
      name: "Fusion Retrieval (RAG Fusion)",
    }),
  );
  expect(
    screen.getByText(/Fusion Retrieval \(RAG Fusion\) description\./),
  ).toBeVisible();
  const topK = screen.getByLabelText("Matching count limit");
  await user.clear(topK);
  await user.type(topK, "0");
  await user.click(screen.getByRole("button", { name: "Advanced settings" }));
  await fillNewProfile(user);
  await user.click(screen.getByRole("button", { name: "Save profile" }));
  expect(
    await screen.findByText("Enter a whole number, 1 or more"),
  ).toBeVisible();
});
