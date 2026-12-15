import { getPortalContainer } from "@v1/lib/portal";
import { Popover } from "radix-ui";

export function Hint() {
  return <Popover.Portal container={getPortalContainer()} />;
}
