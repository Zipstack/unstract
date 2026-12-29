import { List } from "./List";

export function Box({ wide }: { wide: boolean }) {
  return <List listClassName={["ui:flex", wide && "ui:w-full"].join(" ")} />;
}
