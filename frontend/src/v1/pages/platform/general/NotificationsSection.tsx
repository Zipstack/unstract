import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  applyServerErrors,
  FormField,
  SERVER_ERROR,
  useAppForm,
} from "@v1/components/patterns/form";
import { QueryView } from "@v1/components/patterns/QueryView";
import { ErrorText, Input } from "@v1/components/ui/form";
import { toast } from "@v1/lib/notify";
import { useRegisterLeaveGuard } from "@v1/pages/platform/shared/leaveGuard";
import { SettingsSection } from "@v1/pages/platform/shared/SettingsSection";
import {
  getNotificationSettings,
  type NotificationSettings,
  organizationKeys,
  organizationQueries,
  updateNotificationSettings,
} from "@v1/services/organization";
import { type JSX, useEffect } from "react";
import { get, useFormState } from "react-hook-form";
import { z } from "zod";
import { SaveBar } from "./SaveBar";

const TITLE = "Notifications";
const DESCRIPTION =
  "How often the platform tells you about pipeline and review activity.";
const HELP =
  "Between 1 and 120. Default is 5. Applies to every member of this organisation.";
const RANGE = "Enter a whole number of minutes from 1 to 120.";

export const intervalSchema = z.object({
  minutes: z
    .string()
    .trim()
    .regex(/^\d+$/, RANGE)
    .refine((v) => Number(v) >= 1 && Number(v) <= 120, RANGE),
});

type IntervalInput = z.input<typeof intervalSchema>;
type IntervalFormApi = ReturnType<
  typeof useAppForm<IntervalInput, IntervalInput>
>;

const toMinutes = (seconds: number) => String(Math.round(seconds / 60));

export type NotificationsSectionProps = Readonly<{
  /** May change the interval: admins, or members the capability opens it to. */
  canChange: boolean;
}>;

/**
 * The notification interval (frames P02, P03), with the unsaved-change bar.
 * Its read is limited like its write, so a member who may not change it
 * sees only what it is for.
 */
export function NotificationsSection({
  canChange,
}: NotificationsSectionProps): JSX.Element {
  const settings = useQuery({
    ...organizationQueries.notifications(),
    enabled: canChange,
  });
  if (!canChange) {
    return (
      <SettingsSection
        title={TITLE}
        description={DESCRIPTION}
        data-testid="platform-notifications"
      >
        <p className="ui:m-0 ui:text-body-small ui:text-muted-foreground">
          Only admins can see and change the interval.
        </p>
      </SettingsSection>
    );
  }
  return (
    <QueryView query={settings}>
      {(data) => <IntervalForm saved={data} />}
    </QueryView>
  );
}

function IntervalForm({
  saved,
}: Readonly<{ saved: NotificationSettings }>): JSX.Element {
  const queryClient = useQueryClient();
  const form: IntervalFormApi = useAppForm({
    schema: intervalSchema,
    defaultValues: { minutes: toMinutes(saved.club_interval_seconds) },
  });
  const save = useMutation({
    mutationFn: (input: NotificationSettings) =>
      updateNotificationSettings(input),
    meta: { notify: false },
  });
  const { isDirty } = useFormState({ control: form.control });
  useRegisterLeaveGuard(isDirty);
  // A refetch that brings a newer value replaces an untouched form's.
  const seconds = saved.club_interval_seconds;
  useEffect(() => {
    if (!form.formState.isDirty) {
      form.reset({ minutes: toMinutes(seconds) });
    }
  }, [form, seconds]);

  const onSubmit = form.handleSubmit(async ({ minutes }) => {
    const loaded = form.formState.defaultValues?.minutes;
    try {
      // The later save wins; say so when someone else saved since this loaded.
      // Read past the cache, so a failure is reported once, under the field.
      const current = await getNotificationSettings();
      const next = Number(minutes) * 60;
      await save.mutateAsync({ club_interval_seconds: next });
      queryClient.setQueryData(organizationKeys.notifications(), {
        club_interval_seconds: next,
      });
      form.reset({ minutes: String(Number(minutes)) });
      if (toMinutes(current.club_interval_seconds) !== loaded) {
        toast.warning("This page was updated by someone else", {
          description: `They set the interval to ${toMinutes(current.club_interval_seconds)} minutes; your save replaced it.`,
        });
      } else {
        toast.success("Notification interval saved");
      }
    } catch (error) {
      applyServerErrors(form, error);
    }
  });

  return (
    <form onSubmit={onSubmit} noValidate>
      <SettingsSection
        title={TITLE}
        description={DESCRIPTION}
        data-testid="platform-notifications"
        aside={
          <SaveBar form={form} was={form.formState.defaultValues?.minutes} />
        }
      >
        <div className="ui:flex ui:flex-col ui:gap-1">
          <FormField
            form={form}
            name="minutes"
            label="Interval (minutes)"
            helperText={HELP}
          >
            {(field) => (
              <Input
                {...field}
                inputMode="numeric"
                className="ui:w-30"
                data-testid="platform-notification-interval"
              />
            )}
          </FormField>
          <ServerError form={form} />
        </div>
      </SettingsSection>
    </form>
  );
}

/** A save failure that names no field on screen. */
function ServerError({ form }: Readonly<{ form: IntervalFormApi }>) {
  const { errors } = useFormState({ control: form.control });
  const message = get(errors, SERVER_ERROR)?.message;
  return typeof message === "string" ? <ErrorText>{message}</ErrorText> : null;
}
