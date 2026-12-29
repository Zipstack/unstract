import { useQuery } from "@tanstack/react-query";
import { ProviderLogo } from "@v1/components/ui/BrandMark";
import {
  confirm,
  Dialog,
  DialogBody,
  DialogCancel,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from "@v1/components/ui/dialog";
import {
  InlineAlert,
  Skeleton,
  SkeletonText,
} from "@v1/components/ui/feedback";
import { ApiError } from "@v1/services/errors";
import { type JSX, useMemo, useState } from "react";
import { profileApi } from "./api";
import { ConfigureStep } from "./ConfigureStep";
import { ProviderGrid } from "./ProviderGrid";
import { normaliseProviderName } from "./providers";
import type { Profile, ProfileTarget, Provider } from "./types";

export type ProfileFlowDialogProps = Readonly<{
  target: ProfileTarget;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Edit this saved profile; leave out to add one. */
  editId?: string;
  /** Start at step two with this provider (a picker that already knows it). */
  providerId?: string;
  /** After a save, with the saved profile; the dialog closes itself. */
  onSaved?: (profile: Profile) => void;
}>;

const capitalise = (text: string) =>
  text.charAt(0).toUpperCase() + text.slice(1);

/**
 * Add or edit an adapter profile or connector: choose a provider, configure
 * it, test it, save it. Render it only while needed, or keep it mounted and
 * drive `open`; it starts over each time it opens.
 */
export function ProfileFlowDialog(props: ProfileFlowDialogProps): JSX.Element {
  const { open, onOpenChange, target } = props;
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const noun = useMemo(() => profileApi(target).texts.noun, [target]);
  // Escape, an outside click, × and Cancel would drop typed credentials.
  const beforeClose = dirty
    ? () =>
        confirm({
          title: "Discard your changes?",
          description: `The settings you entered for this ${noun} are not saved.`,
          confirmLabel: "Discard",
          cancelLabel: "Keep editing",
        })
    : undefined;
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      busy={busy}
      beforeClose={beforeClose}
    >
      {open && (
        <FlowContent
          {...props}
          onBusyChange={setBusy}
          onDirtyChange={setDirty}
        />
      )}
    </Dialog>
  );
}

function FlowContent({
  target,
  onOpenChange,
  editId,
  providerId,
  onSaved,
  onBusyChange,
  onDirtyChange,
}: ProfileFlowDialogProps &
  Readonly<{
    onBusyChange: (busy: boolean) => void;
    onDirtyChange: (dirty: boolean) => void;
  }>): JSX.Element {
  const api = useMemo(() => profileApi(target), [target]);
  const providers = useQuery(api.providers());
  const settings = useQuery({
    ...api.settings(editId ?? ""),
    enabled: Boolean(editId),
  });
  const [chosen, setChosen] = useState<Provider | null>(null);
  const noun = api.texts.noun;

  const finish = (profile: Profile) => {
    onOpenChange(false);
    onSaved?.(profile);
  };

  const fixedId = editId ? settings.data?.profile.providerId : providerId;
  const fixed: Provider | null = fixedId
    ? (providers.data?.find((p) => p.id === fixedId) ?? {
        id: fixedId,
        name: normaliseProviderName(fixedId, fixedId.split("|")[0] ?? fixedId),
        description: "",
        icon: settings.data?.profile.icon ?? "",
      })
    : null;
  const provider = chosen ?? fixed;

  const loading =
    (editId && settings.isPending) || (!provider && providers.isPending);
  const failed = editId ? settings.error : provider ? null : providers.error;

  if (loading || failed) {
    return (
      <DialogContent size="lg" aria-describedby={undefined}>
        <DialogHeader title={editId ? `Edit ${noun}` : `New ${noun}`} />
        <DialogBody>
          {failed ? (
            <InlineAlert
              title={
                editId
                  ? `Could not load the ${noun}`
                  : "Could not load the providers"
              }
              onRetry={() =>
                void (editId ? settings.refetch() : providers.refetch())
              }
            >
              {failed instanceof ApiError ? failed.message : null}
            </InlineAlert>
          ) : (
            <Skeleton label="Loading">
              <SkeletonText lines={4} />
            </Skeleton>
          )}
        </DialogBody>
        <DialogFooter>
          <DialogCancel />
        </DialogFooter>
      </DialogContent>
    );
  }

  if (!provider) {
    return (
      <DialogContent size="lg">
        <DialogHeader
          title={`New ${noun}`}
          description="Step 1 of 2 · choose a provider"
        />
        <DialogBody>
          <ProviderGrid
            target={target}
            providers={providers.data ?? []}
            onSelect={setChosen}
          />
        </DialogBody>
        <DialogFooter>
          <p className="ui:mr-auto ui:text-caption ui:text-muted-foreground">
            Credentials are encrypted at rest.
          </p>
          <DialogCancel />
        </DialogFooter>
      </DialogContent>
    );
  }

  const title = editId
    ? `Edit ${settings.data?.profile.name ?? noun}`
    : `New ${provider.name} ${noun}`;
  return (
    <DialogContent size="md">
      <DialogHeader
        title={editId ? title : capitalise(title)}
        description={
          editId
            ? `${provider.name} · credentials are encrypted at rest`
            : "Step 2 of 2 · credentials are encrypted at rest"
        }
        leading={
          <ProviderLogo
            provider={provider.id}
            name={provider.name}
            icon={provider.icon}
            decorative
          />
        }
      />
      <ConfigureStep
        key={provider.id}
        api={api}
        provider={provider}
        editing={
          editId && settings.data
            ? { id: editId, values: settings.data.values }
            : undefined
        }
        onBack={editId || providerId ? undefined : () => setChosen(null)}
        onSaved={finish}
        onBusyChange={onBusyChange}
        onDirtyChange={onDirtyChange}
      />
    </DialogContent>
  );
}
