import type { JsonSchema } from "@v1/components/patterns/schema-form";
import type { CapabilityKey } from "@v1/lib/permissions";
import type { AdapterType, TestStatus } from "@v1/services/adapters";
import type { ConnectorMode } from "@v1/services/connectors";

/**
 * What a flow manages: adapter profiles of one type, or connectors. The
 * five settings lists are the five values, so this is the one switch a
 * caller passes.
 */
export type ProfileTarget =
  | Readonly<{ kind: "adapter"; adapterType: AdapterType }>
  | Readonly<{
      kind: "connector";
      /** Which connector kinds to offer; default file systems and databases, as v0. */
      modes?: readonly ConnectorMode[];
    }>;

/** A provider in the step-one grid. */
export type Provider = Readonly<{
  /** The adapter or connector id (`openai|502ecf49-…`). */
  id: string;
  /** Normalised for display. */
  name: string;
  description: string;
  icon: string;
}>;

/** A saved adapter profile or connector, as the flow's views read it. */
export type Profile = Readonly<{
  id: string;
  name: string;
  providerId: string;
  icon: string;
  testStatus: TestStatus;
  testedAt: string | null;
  /** Undefined while unknown (an adapter's detail leaves it out). */
  isOwner?: boolean;
  createdByEmail: string | null;
  createdAt: string;
  modifiedAt: string;
  /** Unstract-provisioned (adapters): no one may open or change it; any member may delete it. */
  provisioned?: boolean;
  /** Its provider is retired (adapters): it can no longer be edited. */
  deprecated?: boolean;
}>;

/** A provider's form: its schema, and how it signs in when it uses OAuth. */
export type ProviderForm = Readonly<{
  schema: JsonSchema | null;
  /** The social-auth backend (`google-oauth2`) of an OAuth connector. */
  oauthBackend: string | null;
}>;

/** A saved profile with the settings the edit form starts from. */
export type ProfileSettings = Readonly<{
  profile: Profile;
  /** The schema form's values, the name included. */
  values: Readonly<Record<string, unknown>>;
}>;

export type ProfileTexts = Readonly<{
  /** "LLM profile", "connector": the noun in titles and buttons. */
  noun: string;
  /** The schema field that holds the name. */
  nameField: string;
  capability: Exclude<CapabilityKey, "delete_workflows_and_deployments">;
}>;
