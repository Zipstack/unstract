import { Popover } from "radix-ui";

export function Hint() {
  return <Popover.Portal container={document.body} />;
}
