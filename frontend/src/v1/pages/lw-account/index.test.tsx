import { itHostsPluginPage } from "@v1/test";
import { LlmWhispererAccountPage } from "./index";

itHostsPluginPage({
  Page: LlmWhispererAccountPage,
  slot: "page.lw-account",
  feature: "My Account",
  filledText: "Plan and pricing",
});
