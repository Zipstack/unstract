import { SlidersHorizontal } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/shims/antd-button";
import { Tooltip } from "@/components/ui/shims/antd-overlays";
import { Typography } from "@/components/ui/shims/antd-typography";

import { ApiKeyManager } from "../api-key-manager/ApiKeyManager.jsx";

/**
 * The human-review settings for one key, when this deployment has review.
 *
 * `manual_review_v2` is a cloud app and is absent from an OSS deployment
 * entirely, so the modal is loaded the way every other optional feature in
 * this tree is: a dynamic import that leaves the binding undefined when the
 * plugin is not installed. The settings button is then never rendered, which
 * is the honest state -- there is no queue to route anything to.
 */
let AgentKvHitlSettings;
try {
  const mod = await import(
    "../../../plugins/agent-kv-hitl/AgentKvHitlSettings"
  );
  AgentKvHitlSettings = mod.AgentKvHitlSettings;
} catch {
  // The component stays undefined if the plugin is not available.
}

/**
 * Key management for the Agent-KV extraction API.
 *
 * A thin wrapper over `ApiKeyManager`, like `PlatformApiKeys` and
 * `GlobalApiDeploymentKeys`: the shared screen owns the table and the
 * create/edit/rotate/delete/copy flows, and the only thing that differs here
 * is the resource path and the fact that there is nothing extra to collect —
 * an Agent-KV key carries no permission tier and no deployment scope, so
 * neither `extraColumns` nor the field hooks are passed.
 *
 * `resourcePath` resolves to `/api/v1/unstract/{orgId}/agent-kv/keys/`
 * (`backend/agent_kv/urls.py`, mounted in `urls_v2.py`). That is the
 * tenant-scoped, session-authenticated management surface — NOT the public
 * `/agent-kv/` execution prefix the resulting key is then used against, which
 * is whitelisted out of the session middleware and authenticates with the key
 * itself.
 */
function AgentKvKeys() {
  // Which key's review settings are open, or null. Held here rather than in
  // the modal so the modal unmounts between keys: it loads the configuration
  // for one key on mount, and a kept-alive instance would show the previous
  // key's rules for as long as the fetch took.
  const [settingsFor, setSettingsFor] = useState(null);

  return (
    <>
      <ApiKeyManager
        title="Agent-KV API Keys"
        entityLabel="Agent-KV API Key"
        resourcePath="agent-kv"
        renderRowActions={
          AgentKvHitlSettings
            ? (record) => (
                <Tooltip title="Human review settings">
                  <Button
                    size="small"
                    icon={<SlidersHorizontal />}
                    aria-label={`Human review settings for ${record?.name}`}
                    onClick={() => setSettingsFor(record)}
                  />
                </Tooltip>
              )
            : undefined
        }
        renderCreateFields={() => (
          <Typography.Text type="secondary">
            Send this key as <code>Authorization: Bearer &lt;key&gt;</code> when
            calling the Agent-KV extraction API. It is shown in full once, here
            and on rotate; the list only ever shows the last four characters.
          </Typography.Text>
        )}
      />
      {AgentKvHitlSettings && settingsFor && (
        <AgentKvHitlSettings
          agentKvKey={settingsFor}
          onClose={() => setSettingsFor(null)}
        />
      )}
    </>
  );
}

export { AgentKvKeys };
