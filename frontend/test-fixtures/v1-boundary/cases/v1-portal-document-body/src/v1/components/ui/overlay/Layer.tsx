import { createPortal } from "react-dom";

export function Layer() {
  return createPortal(<div />, document.body);
}
