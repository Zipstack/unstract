import { createPortal as mountPortal } from "react-dom";

export function Layer() {
  return mountPortal(<div />, document.body);
}
