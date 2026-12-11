import { PLATFORM_MENU_ICONS, RAIL_ICONS } from "@v1/lib/icons";
import { RAIL_DESTINATIONS } from "@v1/lib/rail";
import { describe, expect, it, vi } from "vitest";
import {
  currentRow,
  type Destination,
  DOCUMENT_STUDIO,
  destinationHref,
  isActive,
  type MenuRow,
  type UrlResolver,
  type Viewer,
  visibleGroups,
} from "./destinations";

const everyone: Viewer = {
  role: "unstract_admin",
  isAdmin: true,
  pluginDestinations: ["agentic-studio", "human-review"],
};

const labels = (viewer: Viewer) =>
  visibleGroups(DOCUMENT_STUDIO, viewer).flatMap((g) =>
    g.items.map((i) => i.label),
  );

const item = (label: string): Destination => {
  const found = DOCUMENT_STUDIO.groups
    .flatMap((g) => g.items)
    .find((i) => i.label === label);
  if (!found) {
    throw new Error(`no destination ${label}`);
  }
  return found;
};

const platformRow = (label: string): MenuRow => {
  const found = item("Platform").menu?.find((r) => r.label === label);
  if (!found) {
    throw new Error(`no Platform row ${label}`);
  }
  return found;
};

describe("visibleGroups", () => {
  it("lists four groups and fifteen destinations in the build's order", () => {
    const groups = visibleGroups(DOCUMENT_STUDIO, everyone);
    expect(groups.map((g) => g.label)).toEqual([
      "BUILD",
      "DEPLOY",
      "MONITOR",
      "SETTINGS",
    ]);
    expect(labels(everyone)).toEqual([
      "Prompt Studio",
      "Agentic Studio",
      "Workflows",
      "API Deployments",
      "ETL Pipelines",
      "Task Pipelines",
      "Dashboard",
      "Logs",
      "Human Review",
      "LLMs",
      "Vector DBs",
      "Embedding",
      "Text Extractor",
      "Connectors",
      "Platform",
    ]);
  });

  it("drops Agentic Studio and Human Review when no plugin provides them", () => {
    const shown = labels({ ...everyone, pluginDestinations: [] });
    expect(shown).toHaveLength(13);
    expect(shown).not.toContain("Agentic Studio");
    expect(shown).not.toContain("Human Review");
  });

  it("shows a plugin destination only when its own id is provided", () => {
    const shown = labels({ ...everyone, pluginDestinations: ["human-review"] });
    expect(shown).toContain("Human Review");
    expect(shown).not.toContain("Agentic Studio");
  });

  it("shows Human Review to a reviewer and hides it from a plain member", () => {
    const reviewer: Viewer = {
      ...everyone,
      role: "unstract_reviewer",
      isAdmin: false,
    };
    expect(labels(reviewer)).toContain("Human Review");
    expect(labels({ ...reviewer, role: "unstract_supervisor" })).toContain(
      "Human Review",
    );
    expect(labels({ ...reviewer, role: "user" })).not.toContain("Human Review");
    // Destinations with no roles show to every role.
    expect(labels({ ...reviewer, role: "user" })).toContain("Prompt Studio");
  });

  it("gives a member a Platform flyout of General and Defaults only", () => {
    const member: Viewer = { ...everyone, role: "user", isAdmin: false };
    const platform = visibleGroups(DOCUMENT_STUDIO, member)
      .flatMap((g) => g.items)
      .find((i) => i.id === "platform");
    expect(platform?.menu?.map((r) => r.label)).toEqual([
      "General",
      "Defaults",
    ]);

    const admin = visibleGroups(DOCUMENT_STUDIO, everyone)
      .flatMap((g) => g.items)
      .find((i) => i.id === "platform");
    expect(admin?.menu?.map((r) => r.label)).toEqual([
      "General",
      "Access",
      "API keys",
      "Defaults",
    ]);
  });

  it("drops a group whose every item is hidden", () => {
    const product = {
      ...DOCUMENT_STUDIO,
      groups: [
        {
          id: "only-plugins",
          label: "PLUGINS",
          items: [item("Agentic Studio")],
        },
        ...DOCUMENT_STUDIO.groups,
      ],
    };
    const groups = visibleGroups(product, {
      ...everyone,
      pluginDestinations: [],
    });
    expect(groups.map((g) => g.label)).toEqual([
      "BUILD",
      "DEPLOY",
      "MONITOR",
      "SETTINGS",
    ]);
  });
});

describe("DOCUMENT_STUDIO", () => {
  it("is the Document Studio product with its mark", () => {
    expect(DOCUMENT_STUDIO.key).toBe("document-studio");
    expect(DOCUMENT_STUDIO.mark).toBe("document-studio");
  });

  it("every destination has an icon in RAIL_ICONS under its id", () => {
    const items = DOCUMENT_STUDIO.groups.flatMap((g) => g.items);
    expect(items.map((i) => i.id)).toEqual([...RAIL_DESTINATIONS]);
    for (const i of items) {
      expect(i.icon).toBe(RAIL_ICONS[i.id as keyof typeof RAIL_ICONS]);
      expect(i.description).not.toBe("");
    }
  });

  it("gives each Platform row its flyout icon", () => {
    expect(item("Platform").menu?.map((r) => r.icon)).toEqual([
      PLATFORM_MENU_ICONS.general,
      PLATFORM_MENU_ICONS.access,
      PLATFORM_MENU_ICONS.apiKeys,
      PLATFORM_MENU_ICONS.defaults,
    ]);
  });

  it("marks only Agentic Studio as beta", () => {
    const beta = DOCUMENT_STUDIO.groups
      .flatMap((g) => g.items)
      .filter((i) => i.badge);
    expect(beta.map((i) => [i.label, i.badge])).toEqual([
      ["Agentic Studio", "BETA"],
    ]);
  });
});

describe("destinationHref", () => {
  it("opens the v1 URL when the resolver knows the page, else the v0 path", () => {
    expect(
      destinationHref({ v0Path: "/:orgName/tools" }, "acme", () => null),
    ).toBe("/acme/tools");
    expect(
      destinationHref(
        {
          v0Path: "/:orgName/tools",
          page: { key: "UN02", pattern: "/:orgName/prompt-studio" },
        },
        "acme",
        () => "/acme/prompt-studio",
      ),
    ).toBe("/acme/prompt-studio");
  });

  it("asks the resolver for the page's key and pattern with the organisation", () => {
    const resolve = vi.fn(() => null);
    expect(
      destinationHref(
        {
          v0Path: "/:orgName/tools",
          page: { key: "UN02", pattern: "/:orgName/prompt-studio" },
        },
        "acme",
        resolve,
      ),
    ).toBe("/acme/tools");
    expect(resolve).toHaveBeenCalledWith("UN02", "/:orgName/prompt-studio", {
      orgName: "acme",
    });
  });

  it("encodes the organisation name into the path", () => {
    expect(
      destinationHref({ v0Path: "/:orgName/tools" }, "a b", () => null),
    ).toBe("/a%20b/tools");
  });

  describe("for a Platform flyout row", () => {
    const general = platformRow("General");
    const row: MenuRow = {
      ...general,
      page: { key: "UN40", pattern: "/:orgName/platform/general" },
    };
    // As RouteGate's resolver: the v1 URL while the page is live; while it is
    // not, the v0 URL it maps to.
    const resolve =
      (live: boolean): UrlResolver =>
      (_page, _pattern, p) =>
        live
          ? `/${p.orgName}/platform/general`
          : `/${p.orgName}/settings/platform`;

    it("opens the row's v1 page when it is live", () => {
      expect(destinationHref(row, "acme", resolve(true))).toBe(
        "/acme/platform/general",
      );
    });

    it("opens the row's v0 path when its page is not live or not declared", () => {
      expect(destinationHref(row, "acme", resolve(false))).toBe(
        "/acme/settings/platform",
      );
      expect(destinationHref(row, "acme", () => null)).toBe(
        "/acme/settings/platform",
      );
      const undeclared: MenuRow = { ...general, page: undefined };
      expect(destinationHref(undeclared, "acme", resolve(true))).toBe(
        "/acme/settings/platform",
      );
    });

    it("links General and Defaults to the Platform page's tabs (UN17)", () => {
      expect(platformRow("General").page).toEqual({
        key: "UN17",
        pattern: "/:orgName/settings/platform",
      });
      expect(platformRow("Defaults").page).toEqual({
        key: "UN17",
        pattern: "/:orgName/settings/platform/defaults",
      });
      expect(platformRow("Access").page).toBeUndefined();
      expect(platformRow("API keys").page).toBeUndefined();
    });
  });
});

describe("isActive", () => {
  it("marks an item active on its own path and below it, not on a longer sibling name", () => {
    const tools = item("Prompt Studio");
    expect(isActive(tools, "acme", "/acme/tools")).toBe(true);
    expect(isActive(tools, "acme", "/acme/tools/1")).toBe(true);
    expect(isActive(tools, "acme", "/acme/toolsmith")).toBe(false);
    expect(isActive(tools, "acme", "/acme/workflows")).toBe(false);
    expect(isActive(tools, "acme", "/other/tools")).toBe(false);
  });

  it("marks an item active on its extra patterns", () => {
    expect(isActive(item("Prompt Studio"), "acme", "/acme/lookups/7")).toBe(
      true,
    );
    expect(isActive(item("Human Review"), "acme", "/acme/simple_review")).toBe(
      true,
    );
  });

  it("matches an organisation name the way it is encoded in the path", () => {
    expect(isActive(item("Prompt Studio"), "a b", "/a%20b/tools")).toBe(true);
  });

  it("marks Platform active on /users and /settings/global-api-deployment-keys", () => {
    const platform = item("Platform");
    expect(isActive(platform, "acme", "/acme/settings/platform")).toBe(true);
    expect(isActive(platform, "acme", "/acme/users")).toBe(true);
    expect(isActive(platform, "acme", "/acme/groups")).toBe(true);
    expect(
      isActive(platform, "acme", "/acme/settings/global-api-deployment-keys"),
    ).toBe(true);
    expect(isActive(platform, "acme", "/acme/settings/triad")).toBe(true);
    expect(isActive(platform, "acme", "/acme/settings/llms")).toBe(false);
  });

  it("marks Platform active on a row's v1 page, as a destination's: the pattern under its v0 path or in its activeOn", () => {
    const platform = item("Platform");
    const pattern = "/:orgName/platform/general";
    const page = { key: "UN40", pattern };
    const withRow = (row: MenuRow): Destination => ({
      ...platform,
      menu: [row, ...(platform.menu ?? []).slice(1)],
    });
    const general = platformRow("General");
    expect(
      isActive(withRow({ ...general, page }), "acme", "/acme/platform/general"),
    ).toBe(false);
    expect(
      isActive(
        withRow({ ...general, page, activeOn: [pattern] }),
        "acme",
        "/acme/platform/general",
      ),
    ).toBe(true);
  });
});

describe("currentRow", () => {
  const menu = item("Platform").menu ?? [];

  it.each([
    ["/acme/settings/platform", "General"],
    ["/acme/settings/platform/defaults", "Defaults"],
    ["/acme/settings/triad", "Defaults"],
    ["/acme/groups", "Access"],
    ["/acme/settings/platform/access", "Access"],
    ["/acme/settings/platform/api-keys", "API keys"],
  ])("on %s is %s", (path, label) => {
    expect(currentRow(menu, "acme", path)?.label).toBe(label);
  });

  it("picks the closest match whatever the rows' order", () => {
    const reversed = [...menu].reverse();
    expect(
      currentRow(reversed, "acme", "/acme/settings/platform/defaults")?.label,
    ).toBe("Defaults");
    expect(currentRow(reversed, "acme", "/acme/settings/platform")?.label).toBe(
      "General",
    );
  });

  it("is none off the Platform pages", () => {
    expect(currentRow(menu, "acme", "/acme/tools")).toBeUndefined();
  });
});
