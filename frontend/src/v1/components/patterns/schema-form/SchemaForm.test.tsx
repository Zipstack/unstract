import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { Toaster } from "@v1/components/ui/feedback";
import type { FormErrors } from "@v1/services/errors";
import { expectNoA11yViolations, renderV1 } from "@v1/test";
import fixtures from "@v1/test/fixtures/schemas.fixture.json";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { toLocalInput } from "./controls";
import { withDefaults } from "./resolve";
import { SchemaForm, type SchemaFormProps } from "./SchemaForm";
import type { JsonSchema } from "./types";

// Every widget kind the form has, in one schema.
const ALL: JsonSchema = {
  type: "object",
  description: "Connects to **the warehouse**.",
  required: ["name"],
  properties: {
    name: {
      type: "string",
      title: "Name",
      description: "See [the docs](https://docs.unstract.com).",
    },
    key: { type: "string", title: "API key", format: "password" },
    contact: { type: "string", title: "Contact", format: "email" },
    endpoint: { type: "string", title: "Endpoint", format: "uri" },
    retries: { type: "integer", title: "Retries" },
    streaming: { type: "boolean", title: "Streaming" },
    effort: {
      type: "string",
      title: "Effort",
      enum: ["low", "high"],
      enumNames: ["Low", "High"],
    },
    kinds: {
      type: "array",
      title: "File types",
      items: { type: "string", enum: ["PDF", "Images"] },
    },
    days: {
      type: "array",
      title: "Days",
      "ui:widget": "checkboxes",
      items: { type: "integer", enum: [1, 2], enumNames: ["Mon", "Tue"] },
    },
    folders: {
      type: "array",
      title: "Folders",
      items: { type: "string" },
      uniqueItems: true,
    },
    safety: {
      type: "object",
      title: "Safety",
      description: "Safety filters",
      properties: {
        level: { type: "string", title: "Level", enum: ["a", "b"] },
      },
    },
    day: { type: "string", title: "Day", format: "date" },
    at: { type: "string", title: "At", format: "time" },
    when: { type: "string", title: "When", format: "date-time" },
    tint: { type: "string", title: "Tint", format: "color" },
    token: { type: "string", title: "Token", "ui:widget": "hidden" },
    upload: { type: "string", title: "Key file", format: "data-url" },
    cron: { type: "string", title: "Schedule", format: "cron" },
    region: { type: "string", title: "Region", readOnly: true },
  },
};

function Harness({
  schema = ALL,
  initial = {},
  ...props
}: Partial<Omit<SchemaFormProps, "values" | "onChange">> &
  Readonly<{ initial?: Record<string, unknown> }>) {
  const [values, setValues] = useState<Record<string, unknown>>(initial);
  return (
    <>
      <SchemaForm
        schema={schema}
        values={values}
        onChange={setValues}
        {...props}
      />
      <output data-testid="values">{JSON.stringify(values)}</output>
    </>
  );
}

const values = () =>
  JSON.parse(screen.getByTestId("values").textContent ?? "{}");

describe("SchemaForm", () => {
  it("types text, secret, email, URL and number values", async () => {
    const { user } = renderV1(<Harness />);
    await user.type(screen.getByLabelText("Name *"), "n");
    await user.type(screen.getByLabelText("API key"), "sk");
    await user.type(screen.getByLabelText("Contact"), "a@b.co");
    await user.type(screen.getByLabelText("Endpoint"), "https://x");
    await user.type(screen.getByLabelText("Retries"), "3");
    expect(values()).toMatchObject({
      name: "n",
      key: "sk",
      contact: "a@b.co",
      endpoint: "https://x",
      retries: 3,
    });
    expect(screen.getByLabelText("API key")).toHaveAttribute(
      "type",
      "password",
    );
    expect(screen.getByLabelText("Contact")).toHaveAttribute("type", "email");
    expect(screen.getByLabelText("Endpoint")).toHaveAttribute("type", "url");
    await user.clear(screen.getByLabelText("Retries"));
    expect(values().retries).toBe("");
  });

  it("toggles a boolean and picks an enum by its enumNames", async () => {
    const { user } = renderV1(<Harness />);
    await user.click(screen.getByRole("switch", { name: "Streaming" }));
    expect(values().streaming).toBe(true);
    await user.click(screen.getByRole("combobox", { name: "Effort" }));
    await user.click(await screen.findByRole("option", { name: "High" }));
    expect(values().effort).toBe("high");
  });

  it("keeps a numeric enum's value a number", async () => {
    const schema: JsonSchema = {
      properties: {
        workers: { type: "integer", title: "Workers", enum: [1, 2, 4] },
      },
    };
    const { user } = renderV1(
      <Harness schema={schema} initial={{ workers: 2 }} />,
    );
    const select = screen.getByRole("combobox", { name: "Workers" });
    expect(select).toHaveTextContent("2");
    await user.click(select);
    await user.click(await screen.findByRole("option", { name: "4" }));
    expect(values().workers).toBe(4);
  });

  it("picks several enum items, and checkboxes keep the enum's own type", async () => {
    const { user } = renderV1(<Harness />);
    await user.click(screen.getByRole("combobox", { name: "File types" }));
    await user.click(await screen.findByRole("option", { name: "Images" }));
    expect(values().kinds).toEqual(["Images"]);
    const days = screen.getByRole("group", { name: "Days" });
    await user.click(within(days).getByRole("checkbox", { name: "Tue" }));
    await user.click(within(days).getByRole("checkbox", { name: "Mon" }));
    expect(values().days).toEqual([2, 1]);
    await user.click(within(days).getByRole("checkbox", { name: "Tue" }));
    expect(values().days).toEqual([1]);
  });

  it("adds free-text items on Enter and blur, skips repeats, removes with the chip or Backspace", async () => {
    const { user } = renderV1(<Harness />);
    const box = screen.getByLabelText("Folders");
    await user.type(box, "/in{Enter}/out{Enter}/in{Enter}");
    expect(values().folders).toEqual(["/in", "/out"]);
    await user.type(box, "/archive");
    await user.tab();
    expect(values().folders).toEqual(["/in", "/out", "/archive"]);
    await user.click(screen.getByRole("button", { name: "Remove /out" }));
    expect(values().folders).toEqual(["/in", "/archive"]);
    await user.click(box);
    await user.keyboard("{Backspace}");
    expect(values().folders).toEqual(["/in"]);
  });

  it("nests an object's fields and writes them under its key", async () => {
    const { user } = renderV1(
      <Harness errors={{ "safety.level": "Level is required." }} />,
    );
    const group = screen.getByRole("group", { name: "Safety" });
    expect(group).toHaveAccessibleDescription("Safety filters");
    await user.click(within(group).getByRole("combobox", { name: "Level" }));
    await user.click(await screen.findByRole("option", { name: "b" }));
    expect(values().safety).toEqual({ level: "b" });
    expect(within(group).getByText("Level is required.")).toBeInTheDocument();
  });

  it("keeps a date as its day, a time and a colour as typed, and a date-time as ISO", async () => {
    const { user } = renderV1(
      <Harness initial={{ when: "2026-12-09T10:30:00.000Z" }} />,
    );
    await user.click(screen.getByLabelText("Day"));
    await user.click(screen.getByRole("button", { name: /\b9th\b/ }));
    expect(values().day).toMatch(/^\d{4}-\d{2}-09$/);
    fireEvent.change(screen.getByLabelText("At"), {
      target: { value: "09:15" },
    });
    fireEvent.change(screen.getByLabelText("Tint"), {
      target: { value: "#336699" },
    });
    const when = screen.getByLabelText("When");
    expect(when).toHaveAttribute("type", "datetime-local");
    const shown = (when as HTMLInputElement).value;
    expect(new Date(shown).toISOString()).toBe("2026-12-09T10:30:00.000Z");
    fireEvent.change(when, { target: { value: "2027-01-02T03:04" } });
    expect(values()).toMatchObject({
      at: "09:15",
      tint: "#336699",
      when: new Date("2027-01-02T03:04").toISOString(),
    });
    fireEvent.change(when, { target: { value: "" } });
    expect(values().when).toBe("");
  });

  it("keeps a hidden value without showing a control", () => {
    const { container } = renderV1(<Harness initial={{ token: "t-1" }} />);
    expect(screen.queryByLabelText("Token")).not.toBeInTheDocument();
    expect(
      container.querySelector('input[type="hidden"][name="token"]'),
    ).toHaveValue("t-1");
  });

  it("reads a chosen file as a named data URL and removes it", async () => {
    const { user } = renderV1(<Harness />);
    const file = new File(["{}"], "key file.json", {
      type: "application/json",
    });
    await user.upload(screen.getByTestId("schema-form-file"), file);
    await waitFor(() =>
      expect(values().upload).toMatch(
        /^data:application\/json;name=key%20file\.json;base64,/,
      ),
    );
    expect(screen.getByText("key file.json")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Key file" })).toHaveTextContent(
      "Replace file",
    );
    await user.click(
      screen.getByRole("button", { name: "Remove key file.json" }),
    );
    expect(values().upload).toBeUndefined();
    expect(screen.getByRole("button", { name: "Key file" })).toHaveTextContent(
      "Choose file",
    );
  });

  it("opens the file picker from its button", async () => {
    const { user } = renderV1(<Harness />);
    const picker = screen.getByTestId("schema-form-file");
    const click = vi.spyOn(picker, "click");
    await user.click(screen.getByRole("button", { name: "Key file" }));
    expect(click).toHaveBeenCalledOnce();
  });

  it("says what a cron schedule means", async () => {
    const { user } = renderV1(<Harness />);
    const box = screen.getByLabelText("Schedule");
    await user.type(box, "0 9 * * 1-5");
    expect(box).toHaveAccessibleDescription(
      "Runs at 09:00 AM UTC, Monday through Friday.",
    );
    await user.clear(box);
    await user.type(box, "nope");
    expect(screen.queryByText(/^Runs /)).not.toBeInTheDocument();
  });

  it("renders descriptions as Markdown that describes the control", () => {
    renderV1(<Harness showDescription />);
    expect(screen.getByRole("link", { name: "the docs" })).toHaveAttribute(
      "href",
      "https://docs.unstract.com",
    );
    expect(screen.getByLabelText("Name *")).toHaveAccessibleDescription(
      /^See the docs ?\.$/,
    );
    expect(screen.getByText("the warehouse").tagName).toBe("STRONG");
  });

  it("hides the schema's own description unless asked", () => {
    renderV1(<Harness />);
    expect(screen.queryByText("the warehouse")).not.toBeInTheDocument();
  });

  it("shows read-only fields locked, and locks everything while disabled", () => {
    const { rerender } = renderV1(<Harness initial={{ region: "us" }} />);
    expect(screen.getByLabelText("Region")).toHaveAttribute("readonly");
    rerender(<Harness disabled />);
    expect(screen.getByLabelText("Name *")).toBeDisabled();
    expect(screen.getByRole("switch", { name: "Streaming" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Key file" })).toBeDisabled();
    expect(screen.getByRole("group", { name: "Safety" })).toBeDisabled();
  });

  it("shows errors on their fields and marks them invalid", () => {
    renderV1(
      <Harness
        errors={{
          name: "Name is required.",
          streaming: "Streaming must be on.",
        }}
      />,
    );
    expect(screen.getByLabelText("Name *")).toHaveAttribute(
      "aria-invalid",
      "true",
    );
    expect(screen.getByLabelText("Name *")).toHaveAccessibleDescription(
      /Name is required\./,
    );
    expect(
      screen.getByRole("switch", { name: "Streaming" }),
    ).toHaveAccessibleDescription("Streaming must be on.");
  });

  it("switches oneOf variants and shows the chosen one's fields", async () => {
    const schema: JsonSchema = {
      oneOf: [
        { title: "URL", properties: { url: { type: "string", title: "URL" } } },
        {
          title: "Params",
          properties: { host: { type: "string", title: "Host" } },
        },
      ],
    };
    const { user } = renderV1(<Harness schema={schema} />);
    expect(screen.getByLabelText("URL")).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: "Params" }));
    expect(screen.getByLabelText("Host")).toBeInTheDocument();
    expect(screen.queryByLabelText("URL")).not.toBeInTheDocument();
  });

  it("offers many variants as a select, and a field-less variant after the fields", async () => {
    const schema: JsonSchema = {
      properties: { name: { type: "string", title: "Name" } },
      oneOf: [
        { title: "None" },
        { title: "A", properties: { a: { type: "string", title: "A" } } },
        { title: "B" },
        { title: "C" },
        { title: "D" },
        { title: "E" },
      ],
    };
    const { user } = renderV1(<Harness schema={schema} />);
    const chooser = screen.getByRole("combobox", { name: "Connect with" });
    await user.click(chooser);
    await user.click(await screen.findByRole("option", { name: "A" }));
    expect(screen.getByLabelText("A")).toBeInTheDocument();
  });

  it("shows the OAuth button first and signs in through it", async () => {
    const onSignIn = vi.fn();
    const { user, rerender } = renderV1(
      <Harness oauth={{ provider: "Google", onSignIn }} />,
    );
    await user.click(
      screen.getByRole("button", { name: "Sign in with Google" }),
    );
    expect(onSignIn).toHaveBeenCalledOnce();
    rerender(
      <Harness oauth={{ provider: "Google", onSignIn, signedIn: true }} />,
    );
    expect(screen.getByText(/Signed in with Google/)).toBeInTheDocument();
    rerender(<Harness disabled oauth={{ provider: "Google", onSignIn }} />);
    expect(
      screen.getByRole("button", { name: "Sign in with Google" }),
    ).toBeDisabled();
  });

  it("keeps a decimal as typed on the way to its value", async () => {
    const schema: JsonSchema = {
      properties: { tolerance: { type: "number", title: "Tolerance" } },
    };
    const { user } = renderV1(<Harness schema={schema} />);
    const box = screen.getByLabelText("Tolerance");
    // user-event tidies a number box's text itself, so set it as a browser
    // does mid-typing. Rewritten to "1" here, the next keystroke makes "15".
    fireEvent.change(box, { target: { value: "1.0" } });
    expect(values().tolerance).toBe(1);
    expect((box as HTMLInputElement).value).toBe("1.0");
    await user.type(box, "5");
    expect(box).toHaveValue(1.05);
    expect(values().tolerance).toBe(1.05);
  });

  it("marks required controls for assistive technology, not only with an asterisk", () => {
    renderV1(<Harness />);
    expect(screen.getByRole("textbox", { name: "Name" })).toHaveAttribute(
      "aria-required",
      "true",
    );
    expect(screen.getByLabelText("Contact")).not.toHaveAttribute(
      "aria-required",
    );
  });

  it("names a required choice or file control as required to assistive technology", () => {
    renderV1(
      <Harness
        schema={{
          required: ["effort", "upload"],
          properties: {
            effort: { type: "string", title: "Effort", enum: ["low", "high"] },
            upload: { type: "string", title: "Key file", format: "data-url" },
          },
        }}
      />,
    );
    expect(
      screen.getByRole("combobox", { name: "Effort (required)" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Key file (required)" }),
    ).toBeInTheDocument();
  });

  it("keeps edits made while a chosen file is still being read", async () => {
    let finish: () => void = () => undefined;
    vi.spyOn(FileReader.prototype, "readAsDataURL").mockImplementation(
      function (this: FileReader) {
        finish = () => {
          Object.defineProperty(this, "result", {
            value: "data:text/plain;base64,eA==",
          });
          this.onload?.(new ProgressEvent("load") as ProgressEvent<FileReader>);
        };
      },
    );
    const { user } = renderV1(<Harness />);
    await user.upload(
      screen.getByTestId("schema-form-file"),
      new File(["x"], "a.txt", { type: "text/plain" }),
    );
    await user.type(screen.getByRole("textbox", { name: "Name" }), "kept");
    act(() => finish());
    await waitFor(() =>
      expect(values().upload).toMatch(/^data:text\/plain;name=a\.txt;base64,/),
    );
    expect(values().name).toBe("kept");
  });

  it("pads a year below 1000, so the date-time input keeps it", () => {
    const date = new Date(2000, 2, 4, 10, 0);
    date.setFullYear(2);
    expect(toLocalInput(date.toISOString())).toBe("0002-03-04T10:00");
  });

  it("says so when a chosen file cannot be read", async () => {
    vi.spyOn(FileReader.prototype, "readAsDataURL").mockImplementation(
      function (this: FileReader) {
        this.onerror?.(new ProgressEvent("error") as ProgressEvent<FileReader>);
      },
    );
    const { user } = renderV1(
      <>
        <Harness />
        <Toaster />
      </>,
    );
    await user.upload(
      screen.getByTestId("schema-form-file"),
      new File(["x"], "a.txt", { type: "text/plain" }),
    );
    expect(
      await screen.findByText("Could not read the file"),
    ).toBeInTheDocument();
    expect(values().upload).toBeUndefined();
  });

  it("takes the server's field errors in mapFieldErrors' shape", () => {
    const fields: FormErrors<string>["fields"] = { name: "Name is taken." };
    renderV1(
      <SchemaForm
        schema={ALL}
        values={{}}
        onChange={() => undefined}
        errors={fields}
      />,
    );
    expect(screen.getByText("Name is taken.")).toBeInTheDocument();
  });

  it("keeps a number the browser could not read, for validate to reject", () => {
    const { container } = renderV1(<Harness initial={{ retries: 16000 }} />);
    const box = screen.getByLabelText("Retries");
    // The browser reports "" for text such as "12-3", with validity.badInput set.
    Object.defineProperty(box, "validity", { value: { badInput: true } });
    fireEvent.change(box, { target: { value: "" } });
    // JSON has no NaN: the harness shows it as null.
    expect(values().retries).toBeNull();
    expect(container.querySelector("input[type=number]")).toHaveValue(null);
  });

  it("keeps focus on the variant chooser when switching changes the fields after it", async () => {
    const schema: JsonSchema = {
      oneOf: [
        { title: "URL", properties: { url: { type: "string", title: "URL" } } },
        {
          title: "Params",
          properties: { host: { type: "string", title: "Host" } },
        },
      ],
    };
    const { user } = renderV1(<Harness schema={schema} />);
    await user.click(screen.getByRole("radio", { name: "Params" }));
    expect(screen.getByLabelText("Host")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Params" })).toHaveFocus();
  });

  it("removes one tag per Backspace press, not one per key repeat", async () => {
    const { user } = renderV1(
      <Harness initial={{ folders: ["/a", "/b", "/c"] }} />,
    );
    const box = screen.getByLabelText("Folders");
    await user.click(box);
    fireEvent.keyDown(box, { key: "Backspace" });
    fireEvent.keyDown(box, { key: "Backspace", repeat: true });
    fireEvent.keyDown(box, { key: "Backspace", repeat: true });
    expect(values().folders).toEqual(["/a", "/b"]);
  });

  it("keeps the latest file choice when an earlier read ends last", async () => {
    const finishes: Array<() => void> = [];
    vi.spyOn(FileReader.prototype, "readAsDataURL").mockImplementation(
      function (this: FileReader, blob: Blob) {
        const name = (blob as File).name;
        finishes.push(() => {
          Object.defineProperty(this, "result", {
            value: `data:text/plain;base64,${btoa(name)}`,
          });
          this.onload?.(new ProgressEvent("load") as ProgressEvent<FileReader>);
        });
      },
    );
    const { user } = renderV1(<Harness />);
    const picker = screen.getByTestId("schema-form-file");
    await user.upload(picker, new File(["x"], "big.txt"));
    await user.upload(picker, new File(["y"], "small.txt"));
    act(() => finishes[1]());
    await waitFor(() => expect(values().upload).toMatch(/name=small\.txt/));
    act(() => finishes[0]());
    expect(values().upload).toMatch(/name=small\.txt/);

    await user.upload(picker, new File(["z"], "late.txt"));
    await user.click(screen.getByRole("button", { name: "Remove small.txt" }));
    act(() => finishes[2]());
    expect(values().upload).toBeUndefined();
  });

  describe("a saved connection's inferred variant", () => {
    const POSTGRES = fixtures.find((f) => f.id === "databases/postgresql")
      ?.schema as JsonSchema;
    const saved = {
      connectorName: "pg",
      host: "db.internal",
      port: "5432",
      database: "postgres",
      user: "postgres",
      password: "secret",
    };
    const expectParams = () => {
      expect(
        screen.getByRole("radio", { name: "Postgres Params" }),
      ).toBeChecked();
      expect(screen.getByLabelText(/^Host/)).toBeInTheDocument();
      expect(
        screen.queryByLabelText(/^Connection URL/),
      ).not.toBeInTheDocument();
    };

    it("stays Params when host is cleared, seeded with withDefaults", async () => {
      const { user } = renderV1(
        <Harness schema={POSTGRES} initial={withDefaults(POSTGRES, saved)} />,
      );
      expectParams();
      await user.clear(screen.getByLabelText(/^Host/));
      expectParams();
      await user.clear(screen.getByLabelText(/^Password/));
      expectParams();
      // With every Params field blank, only the pinned choice keeps Params.
      for (const label of [/^Port/, /^Database/, /^User/]) {
        await user.clear(screen.getByLabelText(label));
      }
      expectParams();
    });

    it("stays Params when host is cleared, seeded with the saved values as they are", async () => {
      const { user } = renderV1(<Harness schema={POSTGRES} initial={saved} />);
      expectParams();
      await user.clear(screen.getByLabelText(/^Host/));
      expectParams();
      expect(values().host).toBe("");
    });
  });

  it("is accessible with every widget shown, filled and in error", async () => {
    renderV1(
      <Harness
        showDescription
        oauth={{ provider: "Google", onSignIn: () => undefined }}
        initial={withDefaults(ALL, {
          folders: ["/in"],
          upload: "data:text/plain;name=a.txt;base64,eA==",
          cron: "0 9 * * *",
        })}
        errors={{ name: "Name is required.", "safety.level": "Pick one." }}
      />,
    );
    expect(screen.getByText("Name is required.")).toBeInTheDocument();
    await expectNoA11yViolations(document.body);
  });
});
