/*
 * Development-only gallery of the screen states: every entry of
 * SCREEN_STATES_GALLERY, with a switch for each theme. Reachable only with
 * VITE_V1_DEV_ROUTES=true, like the other demo pages.
 */

import { SCREEN_STATES_GALLERY } from "@v1/components/patterns/screen-states/screen-states.gallery";
import { Button } from "@v1/components/ui/button";
import { THEME_MODES } from "@v1/lib/theme";
import { selectThemeMode, useThemeStore } from "@v1/stores/theme";
import type { JSX } from "react";

export function DemoStatesPage(): JSX.Element {
  const mode = useThemeStore(selectThemeMode);
  const setPreference = useThemeStore((s) => s.setPreference);
  return (
    <main
      className="ui:flex ui:flex-col ui:gap-8 ui:p-6"
      data-testid="v1-demo-states"
    >
      <h1 className="ui:text-page-title">Screen states gallery</h1>
      <div className="ui:flex ui:gap-2">
        {THEME_MODES.map((theme) => (
          <Button
            key={theme}
            variant={theme === mode ? "primary" : "secondary"}
            aria-pressed={theme === mode}
            onClick={() => setPreference(theme)}
          >
            {theme}
          </Button>
        ))}
      </div>
      {SCREEN_STATES_GALLERY.map(({ name, element }) => (
        <section
          key={name}
          aria-label={name}
          className="ui:flex ui:flex-col ui:gap-2"
        >
          <h2 className="ui:text-section-title">{name}</h2>
          {element}
        </section>
      ))}
    </main>
  );
}
