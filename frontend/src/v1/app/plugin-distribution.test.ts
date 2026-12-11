import { expect, it, vi } from "vitest";

// The frontend image passes VITE_DISTRIBUTION through even when unset, as "".
it.each([
  "",
  " OSS ",
  "cloud",
])("VITE_DISTRIBUTION=%j loads the plugin registry", async (value) => {
  vi.stubEnv("VITE_DISTRIBUTION", value);
  vi.resetModules();
  await expect(import("@v1/plugins")).resolves.toHaveProperty("registry");
});

it("rejects a distribution it does not know", async () => {
  vi.stubEnv("VITE_DISTRIBUTION", "cluod");
  vi.resetModules();
  await expect(import("@v1/plugins")).rejects.toThrow(/must be one of/);
});

it.each([
  "/:orgName/v1-demo",
  "/:org/V1-Demo",
  "/:orgName/*",
])("rejects a plugin route %s on a page the OSS route registry declares", async (path) => {
  vi.resetModules();
  const { pluginRegistry } = await import("@v1/plugins");
  expect(() =>
    pluginRegistry(
      [
        {
          id: "clash",
          distributions: ["cloud"],
          routes: [
            {
              path,
              load: async () => ({ default: () => null }),
            },
          ],
        },
      ],
      "cloud",
    ),
  ).toThrow(
    // A splat overlaps every OSS route; it names the first one it meets.
    path.endsWith("*")
      ? /\/:orgName\/\S+.*\bOSS\b.*\bclash\b/
      : /\/:orgName\/v1-demo.*\bOSS\b.*\bclash\b/,
  );
});

it.each([
  ["/:orgName/v1-demo/:id?", /segment ':id\?'/],
  ["billing", /must start with \//],
])("rejects a plugin route %s the route registry's pattern rule refuses", async (path, why) => {
  vi.resetModules();
  const { pluginRegistry } = await import("@v1/plugins");
  const manifest = {
    id: "odd",
    distributions: ["cloud"] as const,
    routes: [{ path, load: async () => ({ default: () => null }) }],
  };
  expect(() => pluginRegistry([manifest], "cloud")).toThrow(
    /odd route .* is not accepted/,
  );
  expect(() => pluginRegistry([manifest], "cloud")).toThrow(why);
});

it("logs a route gate's failure without a notification: the gate shows its own alert", async () => {
  vi.resetModules();
  const { reportPluginError } = await import("@v1/plugins");
  const { setNotifier } = await import("@v1/lib/notify");
  const shown: unknown[] = [];
  const unregister = setNotifier({
    show: (input) => {
      shown.push(input);
      return input.id ?? "";
    },
    dismiss: () => undefined,
  });
  const logged = vi.spyOn(console, "error").mockImplementation(() => undefined);
  reportPluginError("entitlements", "route.entitlement", new Error("chunk"));
  unregister();
  expect(logged).toHaveBeenCalledTimes(1);
  expect(shown).toEqual([]);
});

it("logs a plugin failure and raises one error notification per slot", async () => {
  vi.resetModules();
  const { reportPluginError } = await import("@v1/plugins");
  const { setNotifier } = await import("@v1/lib/notify");
  const shown: unknown[] = [];
  const unregister = setNotifier({
    show: (input) => {
      shown.push(input);
      return input.id ?? "";
    },
    dismiss: () => undefined,
  });
  const logged = vi.spyOn(console, "error").mockImplementation(() => undefined);
  const error = new Error("chunk");
  reportPluginError("billing", "account-menu.plan-billing", error);
  unregister();
  expect(logged).toHaveBeenCalledWith(
    "v1 plugin billing failed in slot account-menu.plan-billing",
    error,
  );
  expect(shown).toEqual([
    expect.objectContaining({
      kind: "error",
      id: "plugin-billing-account-menu.plan-billing",
    }),
  ]);
});
