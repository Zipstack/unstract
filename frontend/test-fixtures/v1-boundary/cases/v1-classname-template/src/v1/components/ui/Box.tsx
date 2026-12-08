export function Box({ wide }: { wide: boolean }) {
  return <div className={`ui:flex ${wide ? "ui:w-full" : ""}`} />;
}
