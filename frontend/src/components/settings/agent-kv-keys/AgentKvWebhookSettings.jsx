import PropTypes from "prop-types";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/shims/antd-button";
import { Form } from "@/components/ui/shims/antd-form";
import { Input, Select } from "@/components/ui/shims/antd-inputs";
import { Alert } from "@/components/ui/shims/antd-leaves";
import { Modal } from "@/components/ui/shims/antd-overlays";
import { Typography } from "@/components/ui/shims/antd-typography";

import { getBackendErrorDetail } from "../../../helpers/GetStaticData";
import { useAxiosPrivate } from "../../../hooks/useAxiosPrivate";
import { useExceptionHandler } from "../../../hooks/useExceptionHandler.jsx";
import { useAlertStore } from "../../../store/alert-store";
import { useSessionStore } from "../../../store/session-store";
import { ConfirmModal } from "../../widgets/confirm-modal/ConfirmModal.jsx";

const AUTHORIZATION_TYPES = [
  { value: "BEARER", label: "Bearer token" },
  { value: "API_KEY", label: "API key" },
  { value: "CUSTOM_HEADER", label: "Custom header" },
  { value: "NONE", label: "None" },
];

const KEY_FIELD = {
  BEARER: {
    label: "Bearer token",
    help: "Sent as “Authorization: Bearer <token>”. Enter the token alone.",
  },
  API_KEY: {
    label: "API key",
    help: "Sent as the whole value of the Authorization header.",
  },
  CUSTOM_HEADER: {
    label: "Header value",
    help: "Sent as the value of the header above.",
  },
};

/**
 * Where one SuperExtract API key's jobs send their completion webhook.
 *
 * The API never returns the saved token, only `authorization_key_set`. So the
 * token field always opens empty, and leaving it empty keeps the saved one.
 * Changing the URL makes it required again; the backend enforces that too.
 */
function AgentKvWebhookSettings({ agentKvKey, onClose }) {
  const axiosPrivate = useAxiosPrivate();
  const handleException = useExceptionHandler();
  const { setAlertDetails } = useAlertStore();
  const { sessionDetails } = useSessionStore();

  const endpoint =
    `/api/v1/unstract/${encodeURIComponent(sessionDetails?.orgId ?? "")}` +
    `/agent-kv/keys/${encodeURIComponent(agentKvKey?.id ?? "")}/webhook-config/`;

  const [loading, setLoading] = useState(true);
  // The setting as saved. Null until it was read, and Save is disabled until
  // then: saving over a setting this dialog never saw would replace it.
  const [saved, setSaved] = useState(null);
  const [busy, setBusy] = useState(false);
  const [url, setUrl] = useState("");
  const [type, setType] = useState("BEARER");
  const [header, setHeader] = useState("");
  const [secret, setSecret] = useState("");
  const [errors, setErrors] = useState(null);

  // The axios hook and the store handles are recreated on every render, so
  // listing them would refetch in a loop. The modal is unmounted between
  // keys, so `endpoint` cannot change under a mounted instance.
  // biome-ignore lint/correctness/useExhaustiveDependencies: see above
  useEffect(() => {
    let cancelled = false;
    axiosPrivate({ method: "GET", url: endpoint })
      .then(({ data }) => {
        if (cancelled) {
          return;
        }
        setSaved(data);
        setUrl(data?.url || "");
        setType(data?.authorization_type || "BEARER");
        setHeader(data?.authorization_header || "");
      })
      .catch((err) => {
        if (!cancelled) {
          setAlertDetails(
            handleException(err, "Failed to load webhook settings"),
          );
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [endpoint]);

  const needsKey = type !== "NONE";
  const urlChanged = url.trim() !== (saved?.url || "");
  const keepsSavedKey = Boolean(saved?.authorization_key_set) && !urlChanged;

  const send = async (request, success, failure) => {
    setBusy(true);
    setErrors(null);
    try {
      await axiosPrivate({
        url: endpoint,
        headers: { "X-CSRFToken": sessionDetails?.csrfToken },
        ...request,
      });
      setAlertDetails({ type: "success", content: success });
      onClose();
    } catch (err) {
      // Null when every error is shown beside its field.
      const alert = handleException(err, failure, setErrors);
      if (alert) {
        setAlertDetails(alert);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleSave = () =>
    send(
      {
        method: "PUT",
        data: {
          url: url.trim(),
          authorization_type: type,
          authorization_header: type === "CUSTOM_HEADER" ? header.trim() : "",
          // Left out, not sent empty, when the saved one is to be kept.
          ...(needsKey && secret ? { authorization_key: secret } : {}),
        },
      },
      "Webhook settings saved",
      "Failed to save webhook settings",
    );

  const handleRemove = () =>
    send(
      { method: "DELETE" },
      "Webhook removed",
      "Failed to remove the webhook",
    );

  const complete =
    Boolean(url.trim()) &&
    (!needsKey || Boolean(secret) || keepsSavedKey) &&
    (type !== "CUSTOM_HEADER" || Boolean(header.trim()));

  const errorProps = (field) => {
    const detail = getBackendErrorDetail(field, errors);
    return detail ? { validateStatus: "error", help: detail } : {};
  };

  let keyHint = KEY_FIELD[type]?.help;
  if (keepsSavedKey) {
    keyHint = `${keyHint} One is saved; leave this empty to keep it.`;
  } else if (saved?.authorization_key_set) {
    keyHint =
      "Enter it again: the URL changed, and the saved one is never sent to a different URL.";
  }

  let body;
  if (loading) {
    body = <Typography.Text type="secondary">Loading…</Typography.Text>;
  } else if (!saved) {
    body = (
      <Alert
        type="error"
        showIcon
        message="These settings could not be read"
        description="Saving is disabled so that the current settings are not replaced. Close this and open it again."
      />
    );
  } else {
    body = (
      <Form layout="vertical">
        <Typography.Paragraph type="secondary">
          Each job submitted with this key sends one POST here when it
          completes, fails or is cancelled. A request that sets its own{" "}
          <code>webhook_url</code> uses that URL instead, without this
          authorization.
        </Typography.Paragraph>
        <Form.Item
          label="Webhook URL"
          extra="An https URL on a public host."
          {...errorProps("url")}
        >
          <Input
            aria-label="Webhook URL"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://example.com/hooks/superextract"
            maxLength={1024}
          />
        </Form.Item>
        <Form.Item label="Authorization" {...errorProps("authorization_type")}>
          <Select
            aria-label="Authorization"
            value={type}
            onChange={setType}
            options={AUTHORIZATION_TYPES}
          />
        </Form.Item>
        {type === "CUSTOM_HEADER" && (
          <Form.Item
            label="Header name"
            {...errorProps("authorization_header")}
          >
            <Input
              aria-label="Header name"
              value={header}
              onChange={(e) => setHeader(e.target.value)}
              placeholder="X-Webhook-Key"
              maxLength={128}
            />
          </Form.Item>
        )}
        {needsKey && (
          <Form.Item
            label={KEY_FIELD[type].label}
            extra={keyHint}
            {...errorProps("authorization_key")}
          >
            <Input.Password
              aria-label={KEY_FIELD[type].label}
              // Keeps the browser from filling in a saved login password.
              autoComplete="new-password"
              value={secret}
              onChange={(e) => setSecret(e.target.value)}
              placeholder={keepsSavedKey ? "Saved" : ""}
            />
          </Form.Item>
        )}
      </Form>
    );
  }

  return (
    <Modal
      open
      width={600}
      title={`Webhook settings — ${agentKvKey?.name}`}
      onCancel={onClose}
      footer={
        <>
          {saved?.url && (
            <div className="mr-auto">
              <ConfirmModal
                title="Remove this webhook?"
                content="Jobs submitted with this key will stop sending notifications, unless the request sets its own webhook_url. The saved token is deleted."
                okText="Remove"
                handleConfirm={handleRemove}
              >
                <Button danger disabled={busy}>
                  Remove
                </Button>
              </ConfirmModal>
            </div>
          )}
          <Button onClick={onClose}>Cancel</Button>
          <Button
            type="primary"
            loading={busy}
            disabled={!saved || !complete}
            onClick={handleSave}
          >
            Save
          </Button>
        </>
      }
      destroyOnClose
    >
      {body}
    </Modal>
  );
}

AgentKvWebhookSettings.propTypes = {
  agentKvKey: PropTypes.object.isRequired,
  onClose: PropTypes.func.isRequired,
};

export { AgentKvWebhookSettings };
