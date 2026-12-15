import PropTypes from "prop-types";
import { useState } from "react";
import { Button } from "@/components/ui/shims/antd-button";
import { Form } from "@/components/ui/shims/antd-form";
import { Checkbox, Input, Select } from "@/components/ui/shims/antd-inputs";
import { Space } from "@/components/ui/shims/antd-layout";
import { getBackendErrorDetail } from "../../../helpers/GetStaticData";

const DEFAULT_FORM_DETAILS = {
  name: "",
  authorization_type: "BEARER",
  notification_type: "WEBHOOK",
  platform: "SLACK",
  authorization_header: "",
  authorization_key: "",
  is_active: false,
  max_retries: 0,
  notify_on_failures: false,
  pipeline: "",
  api: "",
  url: "",
};

const NOTIFICATION_TYPE_ITEMS = [
  {
    value: "WEBHOOK",
    label: "WEBHOOK",
  },
];

const PLATFORM_TYPES = [
  {
    value: "SLACK",
    label: "SLACK",
  },
  {
    value: "API",
    label: "API",
  },
];

const AUTHORIZATION_TYPES = [
  {
    value: "BEARER",
    label: "BEARER",
  },
  {
    value: "API_KEY",
    label: "API_KEY",
  },
  {
    value: "CUSTOM_HEADER",
    label: "CUSTOM_HEADER",
  },
  {
    value: "NONE",
    label: "NONE",
  },
];

function CreateNotification({
  setIsForm,
  type,
  id,
  isLoading,
  handleSubmit,
  handleUpdate,
  editDetails,
}) {
  const [form] = Form.useForm();
  // Lazy init: the Form shim seeds initialValues only on first mount.
  const [formDetails, setFormDetails] = useState(
    () => editDetails ?? DEFAULT_FORM_DETAILS,
  );
  const [backendErrors, setBackendErrors] = useState(null);

  // Set only by an API that never returns the stored key. That key can be left
  // as it is, but only for the URL it was saved with.
  const savedKey = editDetails?.authorization_key_masked;
  const hasSavedKey = Boolean(savedKey);
  const keepsSavedKey = hasSavedKey && formDetails.url === editDetails.url;

  const handleInputChange = (changedValues, allValues) => {
    const nextValues = { ...formDetails, ...allValues };
    setFormDetails(nextValues);
    const changedFieldName = Object.keys(changedValues)[0];
    const fieldsToClear = [changedFieldName];
    if (hasSavedKey && nextValues.url === editDetails.url) {
      // The saved key can be kept again, so it is no longer missing.
      fieldsToClear.push("authorization_key");
    }
    form.setFields(fieldsToClear.map((name) => ({ name, errors: [] })));
    setBackendErrors((prevErrors) => {
      if (prevErrors) {
        const updatedErrors = prevErrors.errors.filter(
          (error) => error.attr !== changedFieldName,
        );
        return { ...prevErrors, errors: updatedErrors };
      }
      return null;
    });
  };

  const triggerSubmit = () => {
    const body = { ...formDetails };
    body[type] = id;

    if (editDetails) {
      handleUpdate(body, editDetails?.id);
    } else {
      handleSubmit(body);
    }
  };

  const handleAuthorizationTypeChange = (value) => {
    setFormDetails((prevDetails) => ({
      ...prevDetails,
      authorization_type: value,
      authorization_key: value === "NONE" ? "" : prevDetails.authorization_key,
      authorization_header:
        value === "CUSTOM_HEADER" ? prevDetails.authorization_header : "",
    }));
  };

  const formItems = [
    {
      label: "Name",
      name: "name",
      rules: [{ required: true, message: "Please enter name" }],
      component: <Input />,
    },
    {
      label: "URL",
      name: "url",
      rules: [{ required: true, message: "Please enter URL" }],
      component: <Input />,
      tooltip:
        "Provide the URL associated with this item. This field is required.",
    },
    {
      label: "Notification Type",
      name: "notification_type",
      component: <Select options={NOTIFICATION_TYPE_ITEMS} />,
      tooltip: "Select the type of notification you want to send.",
    },
    {
      label: "Platform",
      name: "platform",
      component: <Select options={PLATFORM_TYPES} />,
      tooltip: "Choose the platform where the notification will be used.",
    },
    {
      label: "Authorization Type",
      name: "authorization_type",
      component: (
        <Select
          options={AUTHORIZATION_TYPES}
          onChange={handleAuthorizationTypeChange}
        />
      ),
      tooltip:
        "Select the type of authorization required for this notification.",
    },
    {
      label: "Authorization Header",
      name: "authorization_header",
      component: <Input />,
      tooltip: "Enter the custom authorization header needed for requests.",
      rules:
        formDetails.authorization_type === "CUSTOM_HEADER"
          ? [{ required: true, message: "Authorization Header is required" }]
          : [],
      hidden: formDetails.authorization_type !== "CUSTOM_HEADER",
    },
    {
      label: "Authorization Key",
      name: "authorization_key",
      // A credential: masked until revealed. new-password keeps the browser
      // from filling a saved login password into it; the accepted cost is
      // that Chrome may offer to generate a password for the field, which
      // the user can dismiss. The mask is on screen
      // only: the general notifications API returns the stored key, so it is
      // still the input's value (and value attribute) until that API stops
      // sending it (UN-4562).
      component: (
        <Input.Password
          autoComplete="new-password"
          placeholder={
            keepsSavedKey
              ? `${savedKey} (saved, leave blank to keep it)`
              : undefined
          }
        />
      ),
      tooltip:
        "Provide the authorization key used to validate the notification.",
      extra:
        hasSavedKey && !keepsSavedKey
          ? "The URL changed, so enter the key again."
          : undefined,
      rules:
        formDetails.authorization_type !== "NONE" && !keepsSavedKey
          ? [{ required: true, message: "Authorization key is required" }]
          : [],
      hidden: formDetails.authorization_type === "NONE",
    },
    {
      label: "Max Retries",
      name: "max_retries",
      component: <Input type="number" />,
      tooltip:
        "Specify the maximum number of times the notification should be retried if it fails.",
    },
  ];

  return (
    <Form
      form={form}
      layout="vertical"
      initialValues={formDetails}
      onValuesChange={handleInputChange}
      onFinish={triggerSubmit}
    >
      {formItems.map(
        ({ label, name, rules, component, tooltip, extra, hidden }) =>
          !hidden && (
            <Form.Item
              key={name}
              label={label}
              name={name}
              rules={rules}
              tooltip={tooltip || ""}
              extra={extra}
              validateStatus={
                getBackendErrorDetail(name, backendErrors) ? "error" : ""
              }
              help={getBackendErrorDetail(name, backendErrors)}
            >
              {component}
            </Form.Item>
          ),
      )}
      <Form.Item
        name="notify_on_failures"
        valuePropName="checked"
        extra="Notification interval can be configured in Platform settings."
      >
        <Checkbox>Notify on failures only</Checkbox>
      </Form.Item>
      <Form.Item className="display-flex-right">
        <Space>
          <Button onClick={() => setIsForm(false)}>Cancel</Button>
          <Button type="primary" htmlType="submit" loading={isLoading}>
            {editDetails ? "Update" : "Create"} Notification
          </Button>
        </Space>
      </Form.Item>
    </Form>
  );
}

CreateNotification.propTypes = {
  setIsForm: PropTypes.func.isRequired,
  type: PropTypes.string.isRequired,
  id: PropTypes.string.isRequired,
  isLoading: PropTypes.bool.isRequired,
  handleSubmit: PropTypes.func.isRequired,
  handleUpdate: PropTypes.func.isRequired,
  editDetails: PropTypes.object,
};

export { CreateNotification };
