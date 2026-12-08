import { screen } from "@testing-library/react";
import { expectNoA11yViolations, renderV1 } from "@v1/test";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import type { JsonSchema } from "./resolve";
import { SchemaForm } from "./SchemaForm";

const SCHEMA: JsonSchema = {
  type: "object",
  properties: {
    name: { type: "string", title: "Name", description: "Shown in pickers" },
    retries: { type: "integer", title: "Retries" },
    streaming: { type: "boolean", title: "Streaming" },
    effort: {
      type: "string",
      title: "Effort",
      enum: ["low", "high"],
      enumNames: ["Low", "High"],
    },
  },
  oneOf: [
    {
      title: "URL",
      properties: { url: { type: "string", title: "URL" } },
    },
    {
      title: "Params",
      properties: { host: { type: "string", title: "Host" } },
    },
  ],
};

function Harness({
  initial = {},
  errors,
}: Readonly<{
  initial?: Record<string, unknown>;
  errors?: Record<string, string>;
}>) {
  const [values, setValues] = useState<Record<string, unknown>>(initial);
  return (
    <>
      <SchemaForm
        schema={SCHEMA}
        values={values}
        onChange={setValues}
        errors={errors}
      />
      <output data-testid="values">{JSON.stringify(values)}</output>
    </>
  );
}

const values = () =>
  JSON.parse(screen.getByTestId("values").textContent ?? "{}");

describe("SchemaForm", () => {
  it("renders each kind and reports typed values", async () => {
    const { user } = renderV1(<Harness />);
    await user.type(screen.getByLabelText("Name"), "n");
    await user.type(screen.getByLabelText("Retries"), "3");
    await user.click(screen.getByRole("switch", { name: "Streaming" }));
    expect(values()).toMatchObject({ name: "n", retries: 3, streaming: true });
    expect(screen.getByText("Shown in pickers")).toBeInTheDocument();
    await user.clear(screen.getByLabelText("Retries"));
    expect(values().retries).toBe("");
  });

  it("picks an enum through the select, by its enumNames", async () => {
    const { user } = renderV1(<Harness />);
    await user.click(screen.getByRole("combobox"));
    await user.click(await screen.findByRole("option", { name: "High" }));
    expect(values().effort).toBe("high");
  });

  it("switches oneOf variants and shows the variant's fields", async () => {
    const { user } = renderV1(<Harness />);
    expect(screen.getByLabelText("URL")).toBeInTheDocument();
    expect(screen.queryByLabelText("Host")).not.toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: "Params" }));
    expect(screen.getByLabelText("Host")).toBeInTheDocument();
    expect(screen.queryByLabelText("URL")).not.toBeInTheDocument();
  });

  it("shows field errors and stays accessible", async () => {
    renderV1(<Harness errors={{ name: "Name is required." }} />);
    expect(screen.getByText("Name is required.")).toBeInTheDocument();
    expect(screen.getByLabelText("Name")).toHaveAttribute(
      "aria-invalid",
      "true",
    );
    await expectNoA11yViolations(document.body);
  });
});
