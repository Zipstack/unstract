import { confirm } from "@v1/components/ui/dialog";
import { toast } from "@v1/lib/notify";
import { ApiError } from "@v1/services/errors";
import type { ResourceDelete } from "./types";

/** The default refusal: the server said no because the resource is in use (409). */
export function inUseRefusal(error: unknown): string | null {
  return error instanceof ApiError && error.status === 409
    ? error.message
    : null;
}

/**
 * Deletes `row` after the destructive confirm. When the server refuses, the
 * blocked confirm shows its reason. Resolves true once the row is gone.
 */
export async function deleteResource<TRow>(
  remove: ResourceDelete<TRow>,
  row: TRow,
  label: string,
  noun: string,
): Promise<boolean> {
  const text = remove.confirm(row);
  const refusalOf = remove.refusal ?? inUseRefusal;
  let refusal: string | null = null;
  const confirmed = await confirm({
    tone: "destructive",
    title: text.title ?? `Delete “${label}”?`,
    description: text.description,
    consequence: text.consequence ?? "This cannot be undone.",
    confirmLabel: remove.label ?? `Delete ${noun}`,
    action: async () => {
      try {
        await remove.run(row);
      } catch (error) {
        refusal = refusalOf(error, row);
        if (refusal === null) {
          throw error;
        }
        // Answered with the blocked confirm once this one closes.
      }
    },
  });
  if (!confirmed) {
    return false;
  }
  if (refusal !== null) {
    await confirm({
      tone: "blocked",
      title: `“${label}” can't be deleted`,
      reason: refusal,
      link: remove.blockedLink?.(row),
    });
    return false;
  }
  toast.success(`Deleted “${label}”`);
  return true;
}
