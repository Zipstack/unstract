export function Box({ active, base }: { active: boolean; base: string }) {
  return <div className={active ? `${base} ui:bg-muted` : base} />;
}
