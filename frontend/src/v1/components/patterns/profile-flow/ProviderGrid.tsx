import { ProviderLogo } from "@v1/components/ui/BrandMark";
import { SearchField } from "@v1/components/ui/form";
import { cn } from "@v1/lib/cn";
import { type JSX, useId, useMemo, useState } from "react";
import { groupProviders } from "./providers";
import type { ProfileTarget, Provider } from "./types";

function ProviderTile({
  provider,
  onSelect,
}: Readonly<{
  provider: Provider;
  onSelect: (p: Provider) => void;
}>): JSX.Element {
  return (
    <li>
      <button
        type="button"
        onClick={() => onSelect(provider)}
        title={provider.description || undefined}
        className={cn(
          "ui:flex ui:h-full ui:w-full ui:flex-col ui:items-center ui:justify-center ui:gap-2 ui:rounded-lg ui:border ui:border-border ui:bg-card ui:px-3 ui:py-4 ui:text-center",
          "ui:hover:bg-accent ui:focus-visible:focus-ring",
        )}
      >
        <ProviderLogo
          provider={provider.id}
          name={provider.name}
          icon={provider.icon}
          size="lg"
          decorative
        />
        <span className="ui:text-body ui:font-medium">{provider.name}</span>
      </button>
    </li>
  );
}

function Group({
  title,
  providers,
  onSelect,
}: Readonly<{
  title: string;
  providers: readonly Provider[];
  onSelect: (p: Provider) => void;
}>): JSX.Element {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className="ui:grid ui:gap-2">
      <h3 id={headingId} className="ui:text-overline ui:text-muted-foreground">
        {title}
      </h3>
      <ul className="ui:grid ui:grid-cols-2 ui:gap-3 ui:sm:grid-cols-4">
        {providers.map((provider) => (
          <ProviderTile
            key={provider.id}
            provider={provider}
            onSelect={onSelect}
          />
        ))}
      </ul>
    </section>
  );
}

export type ProviderGridProps = Readonly<{
  target: ProfileTarget;
  providers: readonly Provider[];
  onSelect: (provider: Provider) => void;
}>;

/** Step one: a logo grid with search, Popular first (L06). */
export function ProviderGrid({
  target,
  providers,
  onSelect,
}: ProviderGridProps): JSX.Element {
  const [query, setQuery] = useState("");
  const groups = useMemo(
    () => groupProviders(providers, target, query),
    [providers, target, query],
  );
  const count = providers.length;
  return (
    <div className="ui:grid ui:gap-4">
      <div className="ui:flex ui:items-center ui:justify-between ui:gap-4">
        <SearchField
          aria-label="Search providers"
          placeholder="Search providers"
          value={query}
          onValueChange={setQuery}
          className="ui:max-w-sm"
          data-autofocus
        />
        <span className="ui:text-body-small ui:text-muted-foreground">
          {count === 1
            ? "1 provider available"
            : `${count} providers available`}
        </span>
      </div>
      {groups.popular.length > 0 && (
        <Group title="Popular" providers={groups.popular} onSelect={onSelect} />
      )}
      {groups.all.length > 0 ? (
        <Group
          title={query.trim() ? "Results" : "All providers"}
          providers={groups.all}
          onSelect={onSelect}
        />
      ) : (
        <output className="ui:text-body-small ui:text-muted-foreground">
          No provider matches “{query.trim()}”.
        </output>
      )}
    </div>
  );
}
