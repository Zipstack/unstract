import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { CreateNotification } from "./CreateNotification.jsx";

/**
 * The webhook's authorization key is a credential the receiving endpoint
 * trusts. Editing a notification loads it back into the form, so a plain
 * text input would put it on screen every time the form opens.
 */
const TOKEN = "whk_7f3a9c21d84b4e06a5b2c1d0e9f8a7b6";

const renderForm = (editDetails, handleUpdate = vi.fn()) =>
  render(
    <CreateNotification
      setIsForm={vi.fn()}
      type="api"
      id="dep-1"
      isLoading={false}
      handleSubmit={vi.fn()}
      handleUpdate={handleUpdate}
      editDetails={editDetails}
    />,
  );

describe("CreateNotification authorization key", () => {
  it("is masked when an existing notification is edited", () => {
    const { container } = renderForm({
      id: "n-1",
      name: "hook",
      url: "https://example.com/hook",
      authorization_type: "BEARER",
      authorization_key: TOKEN,
      authorization_header: "",
      max_retries: 0,
      platform: "API",
      notification_type: "WEBHOOK",
      is_active: true,
    });

    const input = container.querySelector("#authorization_key");
    expect(input).toHaveAttribute("type", "password");
    expect(input).toHaveAttribute("autocomplete", "new-password");
    // Today's behaviour, not the goal: the API still returns the stored key,
    // so it is the input's value and editing keeps it. Once the API returns
    // a placeholder and treats an unchanged value as "keep existing"
    // (UN-4562), assert the placeholder here instead.
    expect(input).toHaveValue(TOKEN);
  });

  it("can be revealed on request", () => {
    const { container } = renderForm();

    fireEvent.click(screen.getByLabelText("Show password"));

    expect(container.querySelector("#authorization_key")).toHaveAttribute(
      "type",
      "text",
    );
  });
});

describe("CreateNotification with a key the API does not return", () => {
  const SAVED = {
    id: "n-1",
    name: "hook",
    url: "https://example.com/hook",
    authorization_type: "BEARER",
    authorization_key_masked: "****-cret",
    authorization_header: "",
    max_retries: 0,
    platform: "API",
    notification_type: "WEBHOOK",
    is_active: true,
  };
  const submit = () =>
    fireEvent.click(
      screen.getByRole("button", { name: "Update Notification" }),
    );

  it("says one is saved and lets it be kept", async () => {
    const handleUpdate = vi.fn();
    const { container } = renderForm(SAVED, handleUpdate);

    const input = container.querySelector("#authorization_key");
    expect(input).toHaveValue("");
    expect(input).toHaveAttribute(
      "placeholder",
      "****-cret (saved, leave blank to keep it)",
    );
    submit();

    await waitFor(() => expect(handleUpdate).toHaveBeenCalled());
    expect(handleUpdate.mock.calls[0][0].authorization_key).toBeFalsy();
  });

  it("asks for it again once the URL changes", async () => {
    const handleUpdate = vi.fn();
    const { container } = renderForm(SAVED, handleUpdate);

    fireEvent.change(container.querySelector("#url"), {
      target: { value: "https://other.example/hook" },
    });
    expect(
      screen.getByText("The URL changed, so enter the key again."),
    ).toBeInTheDocument();
    submit();

    expect(
      await screen.findByText("Authorization key is required"),
    ).toBeInTheDocument();
    expect(handleUpdate).not.toHaveBeenCalled();

    fireEvent.change(container.querySelector("#authorization_key"), {
      target: { value: "new" },
    });
    submit();
    await waitFor(() => expect(handleUpdate).toHaveBeenCalled());
    expect(handleUpdate.mock.calls[0][0]).toMatchObject({
      url: "https://other.example/hook",
      authorization_key: "new",
    });
  });

  it("keeps it again once the URL is put back", async () => {
    const handleUpdate = vi.fn();
    const { container } = renderForm(SAVED, handleUpdate);
    const url = container.querySelector("#url");

    fireEvent.change(url, { target: { value: "https://other.example/hook" } });
    submit();
    const missing = "Authorization key is required";
    expect(await screen.findByText(missing)).toBeInTheDocument();
    fireEvent.change(url, { target: { value: SAVED.url } });
    await waitFor(() =>
      expect(screen.queryByText(missing)).not.toBeInTheDocument(),
    );
    submit();

    await waitFor(() => expect(handleUpdate).toHaveBeenCalled());
  });
});
