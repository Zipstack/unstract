import { Bell, Download, SlidersHorizontal } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/shims/antd-button";
import { Tooltip } from "@/components/ui/shims/antd-overlays";
import { Typography } from "@/components/ui/shims/antd-typography";

import { useAxiosPrivate } from "../../../hooks/useAxiosPrivate";
import usePipelineHelper from "../../../hooks/usePipelineHelper";
import { useSessionStore } from "../../../store/session-store";
import { NotificationModal } from "../../pipelines-or-deployments/notification-modal/NotificationModal.jsx";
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
 * create/edit/rotate/delete/copy flows. An Agent-KV key carries no permission
 * tier and no deployment scope, so neither `extraColumns` nor the field hooks
 * are passed — `renderRowActions` is, for the Postman download, the
 * notifications and the review-settings action.
 *
 * `resourcePath` resolves to `/api/v1/unstract/{orgId}/agent-kv/keys/`
 * (`backend/agent_kv/urls.py`, mounted in `urls_v2.py`). That is the
 * tenant-scoped, session-authenticated management surface — NOT the public
 * `/api/v1/agentic-extract/` execution prefix the key is then used against,
 * which is whitelisted out of the session middleware and authenticates with
 * the key itself.
 */
function AgentKvKeys() {
  // Which key's review settings or notifications are open, or null. Held here
  // rather than in the modal so the modal unmounts between keys: it loads one
  // key's data on mount, and a kept-alive instance would show the previous
  // key's for as long as the fetch took.
  const [settingsFor, setSettingsFor] = useState(null);
  const [notificationsFor, setNotificationsFor] = useState(null);

  const { sessionDetails } = useSessionStore();
  const axiosPrivate = useAxiosPrivate();
  const { downloadPostmanCollection } = usePipelineHelper();
  const notificationsUrl = `/api/v1/unstract/${sessionDetails?.orgId}/agent-kv/keys/${notificationsFor?.id}/notifications/`;
  const requestHeaders = {
    "Content-Type": "application/json",
    "X-CSRFToken": sessionDetails?.csrfToken,
  };
  const notificationService = {
    getNotifications: () =>
      axiosPrivate({ method: "GET", url: notificationsUrl }),
    createNotification: (body) =>
      axiosPrivate({
        method: "POST",
        url: notificationsUrl,
        headers: requestHeaders,
        data: body,
      }),
    updateNotification: (body, id) =>
      axiosPrivate({
        method: "PUT",
        url: `${notificationsUrl}${id}/`,
        headers: requestHeaders,
        data: body,
      }),
    deleteNotification: (id) =>
      axiosPrivate({
        method: "DELETE",
        url: `${notificationsUrl}${id}/`,
        headers: requestHeaders,
      }),
  };
  const postmanService = {
    downloadPostmanCollection: (id) =>
      axiosPrivate({
        method: "GET",
        url: `/api/v1/unstract/${sessionDetails?.orgId}/agent-kv/keys/${id}/postman-collection/`,
        responseType: "blob",
      }),
  };

  return (
    <>
      <ApiKeyManager
        title="SuperExtract API Keys"
        entityLabel="SuperExtract API Key"
        resourcePath="agent-kv"
        renderRowActions={(record) => (
          <>
            <Tooltip
              title={
                record?.is_active
                  ? "Download Postman collection"
                  : "Activate this key to download its Postman collection"
              }
            >
              <Button
                size="small"
                icon={<Download />}
                aria-label={`Download Postman collection for ${record?.name}`}
                disabled={!record?.is_active}
                onClick={() =>
                  downloadPostmanCollection(postmanService, record?.id)
                }
              />
            </Tooltip>
            <Tooltip title="Notifications">
              <Button
                size="small"
                icon={<Bell />}
                aria-label={`Notifications for ${record?.name}`}
                onClick={() => setNotificationsFor(record)}
              />
            </Tooltip>
            {AgentKvHitlSettings && (
              <Tooltip title="Human review settings">
                <Button
                  size="small"
                  icon={<SlidersHorizontal />}
                  aria-label={`Human review settings for ${record?.name}`}
                  onClick={() => setSettingsFor(record)}
                />
              </Tooltip>
            )}
          </>
        )}
        renderCreateFields={() => (
          <Typography.Text type="secondary">
            Send this key as <code>Authorization: Bearer &lt;key&gt;</code> when
            calling the SuperExtract API. It is shown in full once, here and on
            rotate; the list only ever shows the last four characters.
          </Typography.Text>
        )}
      />
      {notificationsFor && (
        <NotificationModal
          open
          setOpen={() => setNotificationsFor(null)}
          type="agent_kv_key"
          id={notificationsFor.id}
          service={notificationService}
        />
      )}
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
