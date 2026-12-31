export class Remover {
  run(confirm: () => boolean) {
    return confirm();
  }
}

export const actions = {
  ask(prompt: () => string) {
    return prompt();
  },
};
