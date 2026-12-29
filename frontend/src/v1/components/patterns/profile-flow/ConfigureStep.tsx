import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  fieldKeys,
  type JsonSchema,
  resolveSchema,
  SchemaForm,
  submitValues,
  validate,
  withDefaults,
} from "@v1/components/patterns/schema-form";
import { Button, Link } from "@v1/components/ui/button";
import {
  DialogBody,
  DialogCancel,
  DialogFooter,
} from "@v1/components/ui/dialog";
import {
  InlineAlert,
  Skeleton,
  SkeletonText,
} from "@v1/components/ui/feedback";
import { toast } from "@v1/lib/notify";
import { ApiError, mapFieldErrors } from "@v1/services/errors";
import { type JSX, useEffect, useMemo, useState } from "react";
import { isSignInExpired, type ProfileApi, type TestOutcome } from "./api";
import type { Profile, Provider } from "./types";
import { type OAuthState, useOAuthSignIn } from "./useOAuthSignIn";

const PROVIDER_LABELS: Readonly<Record<string, string>> = {
  "google-oauth2": "Google",
  "azuread-tenant-oauth2": "Microsoft",
};

/**
 * A sign-in's stored state: the account (provider, uid), its tokens and what
 * social-auth stores beside them for Azure AD (`id_token`, the name,
 * `resource`, the token times). The tokens copy `OAUTH_TOKEN_KEYS` in
 * `backend/connector_auth_v2/constants.py`: change both together.
 */
const OAUTH_KEYS: ReadonlySet<string> = new Set([
  "provider",
  "uid",
  "access_token",
  "refresh_token",
  "token_type",
  "expires",
  "expires_in",
  "auth_time",
  "refresh_after",
  "scope",
  "id_token",
  "expires_on",
  "not_before",
  "first_name",
  "last_name",
  "resource",
]);

/** OAuth applies unless the form chose another way to authenticate (SharePoint's client credentials). */
function usesOAuth(
  backend: string | null,
  values: Readonly<Record<string, unknown>>,
): backend is string {
  return (
    backend !== null &&
    (values.auth_type === undefined || values.auth_type === "oauth")
  );
}

function OAuthPanel({
  backend,
  state,
  onStart,
  signedIn,
  disabled,
}: Readonly<{
  backend: string;
  state: OAuthState;
  onStart: () => void;
  /** The saved connector carries an account already. */
  signedIn: boolean;
  /** True while the in-flight request carries the current account. */
  disabled: boolean;
}>): JSX.Element {
  const provider = PROVIDER_LABELS[backend] ?? "the provider";
  if (state.status === "blocked") {
    return (
      <InlineAlert kind="warning" title="The sign-in window was blocked">
        Allow pop-ups for this site in your browser, then{" "}
        <Link asChild>
          <button type="button" onClick={onStart} disabled={disabled}>
            try again
          </button>
        </Link>
        .
      </InlineAlert>
    );
  }
  if (state.status === "signed-in") {
    return (
      <InlineAlert kind="success" title={`Signed in with ${provider}`}>
        Test the connection, then save.
      </InlineAlert>
    );
  }
  return (
    <div className="ui:grid ui:gap-2">
      {state.status === "failed" && (
        <InlineAlert
          title="Sign-in failed"
          onRetry={disabled ? undefined : onStart}
          retryLabel="Try again"
        >
          {state.message}
        </InlineAlert>
      )}
      <div className="ui:flex ui:items-center ui:justify-between ui:gap-4 ui:rounded-lg ui:border ui:border-border ui:px-4 ui:py-3">
        <p className="ui:text-body-small ui:text-muted-foreground">
          {signedIn
            ? `Signed in already. Sign in with ${provider} again to change the account.`
            : `This connector signs in with ${provider}. A window opens for it.`}
        </p>
        <Button
          variant={signedIn ? "outline" : "primary"}
          onClick={onStart}
          loading={state.status === "pending"}
          disabled={disabled}
        >
          Sign in with {provider}
        </Button>
      </div>
    </div>
  );
}

function TestResultLine({
  result,
}: Readonly<{ result: TestOutcome }>): JSX.Element {
  return result.ok ? (
    <span
      data-testid="test-result"
      className="ui:inline-flex ui:items-center ui:gap-1.5 ui:text-body-small"
    >
      <span aria-hidden className="ui:size-2 ui:rounded-full ui:bg-success" />
      Connected
    </span>
  ) : (
    <span
      data-testid="test-result"
      className="ui:text-body-small ui:text-destructive"
    >
      Connection failed
    </span>
  );
}

export type ConfigureStepProps = Readonly<{
  api: ProfileApi;
  provider: Provider;
  /** The saved profile being edited; absent when creating. */
  editing?: Readonly<{ id: string; values: Readonly<Record<string, unknown>> }>;
  onBack?: () => void;
  onSaved: (profile: Profile) => void;
  onBusyChange: (busy: boolean) => void;
  /** True once the form differs from where it started, or a sign-in happened. */
  onDirtyChange?: (dirty: boolean) => void;
}>;

export function ConfigureStep({
  api,
  provider,
  editing,
  onBack,
  onSaved,
  onBusyChange,
  onDirtyChange,
}: ConfigureStepProps): JSX.Element {
  const form = useQuery(api.form(provider.id));
  const schema = form.data?.schema ?? null;
  return form.isPending ? (
    <DialogBody aria-busy>
      <Skeleton label="Loading the form">
        <SkeletonText lines={6} />
      </Skeleton>
    </DialogBody>
  ) : form.isError ? (
    <>
      <DialogBody>
        <InlineAlert
          title={`Could not load the ${provider.name} form`}
          onRetry={() => void form.refetch()}
        >
          {form.error instanceof ApiError ? form.error.message : null}
        </InlineAlert>
      </DialogBody>
      <DialogFooter>
        {onBack && (
          <Button variant="outline" size="lg" onClick={onBack}>
            Back
          </Button>
        )}
        <DialogCancel />
      </DialogFooter>
    </>
  ) : schema === null ? (
    <>
      <DialogBody>
        <InlineAlert
          kind="info"
          title={`${provider.name} has nothing to configure here`}
        >
          This connector is set up by Unstract.
        </InlineAlert>
      </DialogBody>
      <DialogFooter>
        {onBack && (
          <Button variant="outline" size="lg" onClick={onBack}>
            Back
          </Button>
        )}
        <DialogCancel />
      </DialogFooter>
    </>
  ) : (
    <ConfigureForm
      api={api}
      provider={provider}
      schema={schema}
      oauthBackend={form.data?.oauthBackend ?? null}
      editing={editing}
      onBack={onBack}
      onSaved={onSaved}
      onBusyChange={onBusyChange}
      onDirtyChange={onDirtyChange}
    />
  );
}

function ConfigureForm({
  api,
  provider,
  schema,
  oauthBackend,
  editing,
  onBack,
  onSaved,
  onBusyChange,
  onDirtyChange,
}: ConfigureStepProps &
  Readonly<{ schema: JsonSchema; oauthBackend: string | null }>): JSX.Element {
  const queryClient = useQueryClient();
  const [values, setValues] = useState<Record<string, unknown>>(() =>
    withDefaults(schema, editing?.values ?? {}),
  );
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [result, setResult] = useState<TestOutcome | null>(null);
  const oauth = useOAuthSignIn(provider.id, oauthBackend);
  const resolved = useMemo(
    () => resolveSchema(schema, values),
    [schema, values],
  );
  const needsOAuth = usesOAuth(oauthBackend, values);
  const oauthKey =
    needsOAuth && oauth.state.status === "signed-in"
      ? oauth.state.cacheKey
      : undefined;
  const [initial] = useState(() => JSON.stringify(values));
  const dirty =
    JSON.stringify(values) !== initial || oauth.state.status === "signed-in";
  useEffect(() => {
    onDirtyChange?.(dirty);
  }, [dirty, onDirtyChange]);
  // Leaving the form (Back, a save, a close) leaves nothing to lose.
  useEffect(() => () => onDirtyChange?.(false), [onDirtyChange]);
  // Test and save wait for a sign-in when there are no stored tokens, or one is open.
  const storedTokens = Boolean(
    editing?.values.access_token || editing?.values.refresh_token,
  );
  const blockedOnOAuth =
    needsOAuth &&
    ((!storedTokens && !oauthKey) || oauth.state.status === "pending");

  // Shown fields, plus what the form does not show (OAuth tokens, settings
  // it cannot show). A stored sign-in is dropped once the form authenticates
  // another way.
  const payload = () => {
    const all = submitValues(schema, values);
    if (needsOAuth || oauthBackend === null) {
      return all;
    }
    const fields = fieldKeys(schema);
    return Object.fromEntries(
      Object.entries(all).filter(
        ([key]) => fields.has(key) || !OAUTH_KEYS.has(key),
      ),
    );
  };
  // Only shown fields can show an error; one for any other key goes above the form.
  const fieldNames = () =>
    resolved.fields.filter((f) => f.kind !== "hidden").map((f) => f.name);

  const check = (): boolean => {
    const found = validate(resolved, values);
    setErrors(found);
    return Object.keys(found).length === 0;
  };

  const test = useMutation({
    mutationFn: () =>
      api.test({ providerId: provider.id, values: payload(), oauthKey }),
    onMutate: () => onBusyChange(true),
    onSettled: () => onBusyChange(false),
    onSuccess: (outcome) => {
      setResult(outcome);
      // An expired sign-in is dropped, so the panel offers it again.
      if (!outcome.ok && outcome.signInExpired) {
        oauth.reset();
      }
    },
    meta: { notify: false },
  });

  const save = useMutation({
    mutationFn: () => {
      const input = { providerId: provider.id, values: payload(), oauthKey };
      return editing ? api.update(editing.id, input) : api.create(input);
    },
    onMutate: () => onBusyChange(true),
    onSettled: () => onBusyChange(false),
    onSuccess: async (profile) => {
      await queryClient.invalidateQueries({ queryKey: api.allKey() });
      toast.success(`Saved “${profile.name}”`);
      onSaved(profile);
    },
    onError: (error) => {
      const { fields } = mapFieldErrors(error, fieldNames());
      setErrors(fields as Record<string, string>);
      if (isSignInExpired(error)) {
        oauth.reset();
      }
    },
    meta: { notify: false },
  });

  const formError = save.isError
    ? mapFieldErrors(save.error, fieldNames()).form
    : null;
  const busy = test.isPending || save.isPending;

  const onChange = (next: Record<string, unknown>) => {
    // A field a change reveals starts at its default.
    setValues(withDefaults(schema, next));
    // A result is about the settings it tested.
    setResult(null);
    test.reset();
  };

  return (
    <form
      className="ui:contents"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (check()) {
          save.mutate();
        }
      }}
    >
      <DialogBody>
        {formError && (
          <InlineAlert title="Could not save">{formError}</InlineAlert>
        )}
        {needsOAuth && (
          <OAuthPanel
            backend={oauthBackend}
            state={oauth.state}
            onStart={() => {
              // A result is about the account it tested with.
              setResult(null);
              test.reset();
              oauth.start();
            }}
            signedIn={storedTokens}
            disabled={busy}
          />
        )}
        <SchemaForm
          schema={schema}
          values={values}
          onChange={onChange}
          errors={errors}
          disabled={busy}
        />
        {result && !result.ok && (
          <InlineAlert title="Connection failed">
            {result.cause}
            {result.requestId && (
              <span className="ui:block ui:text-caption ui:text-muted-foreground">
                Request ID {result.requestId}
              </span>
            )}
          </InlineAlert>
        )}
      </DialogBody>
      <DialogFooter>
        <output className="ui:mr-auto ui:flex ui:items-center">
          {result && <TestResultLine result={result} />}
        </output>
        <Button
          type="button"
          variant="outline"
          size="lg"
          loading={test.isPending}
          disabled={save.isPending || blockedOnOAuth}
          onClick={() => {
            if (check()) {
              test.mutate();
            }
          }}
        >
          Test connection
        </Button>
        {onBack && (
          <Button
            type="button"
            variant="outline"
            size="lg"
            onClick={onBack}
            disabled={busy}
          >
            Back
          </Button>
        )}
        <Button
          type="submit"
          size="lg"
          loading={save.isPending}
          disabled={test.isPending || blockedOnOAuth}
        >
          {editing ? "Save changes" : `Save ${api.texts.noun}`}
        </Button>
      </DialogFooter>
    </form>
  );
}
