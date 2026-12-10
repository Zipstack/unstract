import { cn } from "@v1/lib/cn";

export function Box({ wide }: { wide: boolean }) {
  return <div className={cn("ui:flex", wide && "ui:w-full")} />;
}
