export function remove({ confirm }: { confirm: () => boolean }) {
  return confirm();
}

export function retry([prompt]: [() => string], alert = () => undefined) {
  return [prompt(), alert()];
}
