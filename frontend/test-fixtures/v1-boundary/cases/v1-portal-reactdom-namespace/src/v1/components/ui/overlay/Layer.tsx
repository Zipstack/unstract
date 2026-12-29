import ReactDOM from "react-dom";

export function Layer() {
  return ReactDOM.createPortal(<div />, document.body);
}
