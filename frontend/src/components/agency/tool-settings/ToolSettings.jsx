import PropTypes from "prop-types";
import { createRef, useEffect, useState } from "react";
import { Empty } from "@/components/ui/shims/antd-leaves";
import { Typography } from "@/components/ui/shims/antd-typography";

import { useAxiosPrivate } from "../../../hooks/useAxiosPrivate";
import { useWorkflowCanEdit } from "../../../hooks/useWorkflowCanEdit";
import { RjsfFormLayout } from "../../../layouts/rjsf-form-layout/RjsfFormLayout.jsx";
import { useAlertStore } from "../../../store/alert-store";
import { useSessionStore } from "../../../store/session-store";
import { useToolSettingsStore } from "../../../store/tool-settings";
import { useWorkflowStore } from "../../../store/workflow-store";
import { CustomButton } from "../../widgets/custom-button/CustomButton.jsx";
import { ReadOnlyNotice } from "../../widgets/read-only-notice/ReadOnlyNotice";
import "./ToolSettings.css";
import { useExceptionHandler } from "../../../hooks/useExceptionHandler.jsx";

const DEPRECATED_TOOL_NOTICE =
  "This tool is deprecated and no longer supported, so its settings can't be changed. Remove it and add a tool exported from Prompt Studio instead.";

function ToolSettings({ spec, isSpecLoading }) {
  const formRef = createRef(null);
  const [formData, setFormData] = useState({});
  const { sessionDetails } = useSessionStore();
  const { setAlertDetails } = useAlertStore();
  const { toolSettings } = useToolSettingsStore();
  const { updateMetadata, getMetadata, isLoading, details } =
    useWorkflowStore();
  const axiosPrivate = useAxiosPrivate();
  const handleException = useExceptionHandler();
  // The backend refuses edits to a deprecated tool's instance; it can only be removed.
  const isDeprecated = Boolean(
    details?.tool_instances?.find((tool) => tool?.id === toolSettings?.id)
      ?.deprecated,
  );
  const canEdit = useWorkflowCanEdit() && !isDeprecated;

  // Transform adapter names to IDs for validation compatibility
  const transformAdapterNamesToIds = (metadata, schema) => {
    if (!metadata || !schema?.properties) {
      return metadata || {};
    }

    const transformedMetadata = { ...metadata };

    // Find all fields that have enum and enumNames (these are adapter fields)
    Object.keys(schema.properties).forEach((fieldName) => {
      const fieldSchema = schema.properties[fieldName];
      if (
        fieldSchema?.enum &&
        fieldSchema?.enumNames &&
        transformedMetadata[fieldName]
      ) {
        const currentValue = transformedMetadata[fieldName];

        // Find the index of the current name in enumNames
        const nameIndex = fieldSchema.enumNames.indexOf(currentValue);
        if (nameIndex !== -1 && fieldSchema.enum[nameIndex]) {
          // Replace name with corresponding ID from enum array
          transformedMetadata[fieldName] = fieldSchema.enum[nameIndex];
        }
      }
    });

    return transformedMetadata;
  };

  useEffect(() => {
    // Set existing metadata
    const toolInstanceId = toolSettings?.id;
    const metadata = getMetadata(toolInstanceId);
    const transformedMetadata = transformAdapterNamesToIds(metadata, spec);
    setFormData(transformedMetadata);
  }, [toolSettings, spec]);

  const isObjectEmpty = (obj) => {
    return obj && Object.keys(obj).length === 0;
  };

  const validateAndSubmit = (updatedFormData) => {
    // The read-only styling stops the mouse but not the keyboard, so refuse
    // here too rather than let Enter fire a request the backend will reject.
    if (!canEdit) {
      return;
    }
    if (formRef && !formRef.current?.validateForm()) {
      return;
    }
    handleSubmit(updatedFormData);
  };

  const handleSubmit = (updatedFormData) => {
    setFormData(updatedFormData);
    const metadata = { ...updatedFormData };

    const requestOptions = {
      method: "PATCH",
      url: `/api/v1/unstract/${sessionDetails?.orgId}/tool_instance/${toolSettings?.id}/`,
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": sessionDetails?.csrfToken,
      },
      data: { metadata },
    };
    axiosPrivate(requestOptions)
      .then(() => {
        updateMetadata(toolSettings?.id, formData);
        setAlertDetails({
          type: "success",
          content: "Updated tool settings.",
        });
      })
      .catch((err) => {
        setAlertDetails(handleException(err));
      });
  };

  const hasNoSettings =
    !isSpecLoading && (isObjectEmpty(spec) || isObjectEmpty(spec?.properties));

  if (hasNoSettings && isDeprecated) {
    return (
      <div className="tool-settings-layout">
        <ReadOnlyNotice message={DEPRECATED_TOOL_NOTICE} />
      </div>
    );
  }

  // Show empty state for Prompt Studio tools that don't have configurable settings
  if (hasNoSettings) {
    return (
      <div className="tool-settings-layout">
        <Empty
          description={
            <div style={{ textAlign: "center" }}>
              <Typography.Text type="secondary">
                This Prompt Studio tool doesn&apos;t have configurable settings.
              </Typography.Text>
              <br />
              <Typography.Text type="secondary" style={{ fontSize: "12px" }}>
                Tool configuration is managed within the Prompt Studio
                interface.
              </Typography.Text>
            </div>
          }
        />
      </div>
    );
  }

  return (
    <div className="tool-settings-layout">
      {isDeprecated && <ReadOnlyNotice message={DEPRECATED_TOOL_NOTICE} />}
      {!canEdit && !isDeprecated && <ReadOnlyNotice />}
      <div className={canEdit ? undefined : "uneditable"}>
        <RjsfFormLayout
          schema={spec}
          formData={formData}
          setFormData={setFormData}
          isLoading={isSpecLoading}
          validateAndSubmit={validateAndSubmit}
          formRef={formRef}
          isStateUpdateRequired={true}
        >
          {canEdit && (
            <div className="display-flex-right tool-settings-submit-btn">
              <CustomButton
                type="primary"
                block
                htmlType="submit"
                disabled={isLoading}
              >
                Save
              </CustomButton>
            </div>
          )}
        </RjsfFormLayout>
      </div>
    </div>
  );
}

ToolSettings.propTypes = {
  spec: PropTypes.object,
  isSpecLoading: PropTypes.bool,
};

export { ToolSettings };
