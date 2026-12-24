import type { ComponentType } from "react";

export function Mark({ Icon }: { Icon: ComponentType<{ size?: number }> }) {
  return <Icon size={16} />;
}
