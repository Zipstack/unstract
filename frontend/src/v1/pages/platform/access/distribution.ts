import type { Distribution } from "@v1/lib/plugins";
import { registry } from "@v1/plugins";

/**
 * The build's distribution. OSS's auth service has no invitations and no
 * removal, so Access leaves those out there. A function, so tests mock it.
 */
export function accessDistribution(): Distribution {
  return registry.distribution;
}
