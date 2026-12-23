import { itHostsPluginPage } from "@v1/test";
import { LlmWhispererCheckoutPage } from "./index";

itHostsPluginPage({
  Page: LlmWhispererCheckoutPage,
  slot: "page.lw-checkout",
  feature: "custom plan checkout",
  filledText: "Redirecting to Stripe",
});
