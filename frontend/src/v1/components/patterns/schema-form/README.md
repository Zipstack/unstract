# Schema form

Adapter, connector, tool-settings and workflow endpoint forms, built from
their JSON schema with v1 controls (P1-T20, UN-4416). It replaces v0's rjsf
form (`layouts/rjsf-form-layout/` and `components/rjsf-custom-widgets/`).

```tsx
import {
  SchemaForm,
  submitValues,
  validate,
  resolveSchema,
  withDefaults,
} from "@v1/components/patterns/schema-form";

const [values, setValues] = useState(() => withDefaults(schema, saved));
const [errors, setErrors] = useState<Record<string, string>>({});

<SchemaForm
  schema={schema}
  values={values}
  onChange={(next) => setValues(withDefaults(schema, next))}
  errors={errors}
/>;

// On submit:
const found = validate(resolveSchema(schema, values), values);
setErrors(found);
if (Object.keys(found).length === 0) save(submitValues(schema, values));
```

## Props

| Prop | Type | |
| --- | --- | --- |
| `schema` | `JsonSchema` | The endpoint's schema, as returned. |
| `values` | `Record<string, unknown>` | The caller owns them. Seed with `withDefaults`. |
| `onChange` | `(values) => void` | Every change, with the whole next values object. Pass it through `withDefaults` so a revealed branch starts at its defaults. |
| `errors` | `Partial<Record<string, string>>` | One message per field, keyed by its dotted path (`safety_settings.hate_speech`): `validate`'s output, or the server's (`mapFieldErrors(error, [...fieldKeys(schema)]).fields`). |
| `disabled` | `boolean` | Locks every control while a test or save runs. |
| `showDescription` | `boolean` | Shows the schema's own description (Markdown) above the fields, as v0 did. Off by default. |
| `oauth` | `OAuthButtonProps` | A connector's sign-in button, shown first: `provider`, `onSignIn`, `pending`, `signedIn`, `disabled`. The sign-in flow stays the caller's. |
| `className` | `string` | Classes for the grid. |

## Helpers

| Export | Does |
| --- | --- |
| `resolveSchema(schema, values)` | The fields and variant choosers to show for these values. |
| `withDefaults(schema, values)` | Fills each shown field's default, including those a default reveals and inside objects. A required field's blank default is dropped, as v0's `removeBlankDefault` did. Settings the form cannot show still get theirs. |
| `validate(form, values)` | One message per invalid shown field, keyed by its dotted path. It runs `toZod(form)`. |
| `toZod(form)` | The same rules as a zod schema. Unknown keys pass. |
| `submittable(form, values)` | Shown fields only: blanks dropped, numbers typed, objects nested, no variant keys. A cleared optional text field with a default is sent as `""`, so the backend does not apply the default again. |
| `submitValues(schema, values)` | `submittable`, plus every stored key the form does not show (OAuth tokens, `prompt_registry_id`), as v0's `omitExtraData: false` kept them. Fields of hidden branches are dropped. |
| `fieldKeys(schema)` | Every key the form can show, in any branch. |
| `kindOf(property)` | The widget a property renders as, or null when the form cannot show it. |
| `VARIANT_PREFIX` | Values keys that hold a variant choice; never sent. |

The form sits beside `patterns/form` and does not replace it. That one binds
hand-written forms to react-hook-form; this one renders a schema it does not
know in advance, so the caller owns plain values. Messages show through the
same `Field` and `ErrorText`. It does not run under `useAppForm`:
react-hook-form reads a dotted key as a path, and variant keys hold dots.

## Schema keywords

`properties`, `required`, `allOf`, `if`/`then`/`else` (on `const`, `enum`,
`required`, `anyOf`, `allOf`, `oneOf`), `oneOf`/`anyOf` as a "Connect with"
choice, `dependencies` (enum-keyed `oneOf` branches, plain subschemas and
property lists), nested `object`s, `array`s of strings or of an `enum`,
`enum` with `enumNames`, `default`, `readOnly`, `examples` and `placeholder`
(the placeholder), `minimum`, `maximum`, `exclusiveMinimum`,
`exclusiveMaximum`, `multipleOf`, `minLength`, `maxLength`, `pattern` (one
JavaScript cannot compile, such as Python's `(?i)`, is left to the server),
`minItems`, `maxItems`, `uniqueItems`, `format`, `ui:order` (`*` for the
rest) and an inline `ui:widget`. A later declaration of a field (a branch)
merges into the earlier one's schema key by key before the field is built:
a `then` can rewrite a description or narrow the field with an `enum`,
`default` or limits, and what it leaves out (a password `format`, a title)
stays. As JSON Schema reads it, an `if` on `const` or `enum`
holds while the property is absent, and a `dependencies` branch applies only
once its key has a value. An `enum` value that is blank or repeats another's
text still gets its own option (a blank one reads "None"). Text a number
box cannot read (`12-3`) is kept as an invalid number, not dropped as blank,
so `validate` reports it. Descriptions
render as Markdown and describe their control. A required field's control
carries `aria-required`; a select, multi-select, checkbox group, file or
switch, which cannot, says "(required)" in its label to assistive tech.

## Parity with v0

v0's `components/rjsf-custom-widgets/` holds 19 files: 17 widgets and fields,
plus 2 stylesheets. Every one has a v1 counterpart; none is left out.

| v0 file | When rjsf used it | v1 |
| --- | --- | --- |
| `text-widget/TextWidget.jsx` | string, number and integer (rjsf's default for both) | `Input` |
| `password-widget/PasswordWidget.jsx` | `format: password` | `SecretField` (Reveal, Copy) |
| `email-widget/EmailWidget.jsx` | `format: email` | `Input type="email"`, checked as an email |
| `url-widget/URLWidget.jsx` | `format: uri` (the schemas' `format: url` got the text widget, though ajv still checked it) | `Input type="url"` for both, checked as ajv did: `url` an http, https or ftp address with a host, `uri` any scheme (`localhost:19530`); no surrounding spaces |
| `up-down-widget/UpDownWidget.jsx` | registered, but never reached: only `ui:widget: updown`, which no schema sets, picks it | `Input type="number"` for every number, typed, bounded and stepped |
| `checkbox-widget/CheckboxWidget.jsx` | boolean | `Switch`, as v1 settings toggle |
| `checkbox-widget/CheckboxWidget.css` | its layout | tokens on `Switch`, no stylesheet |
| `select-widget/SelectWidget.jsx` | `enum` (`enumNames` as labels) | `Select`, keeping the enum's own type |
| `checkboxes-widget/CheckboxesWidget.jsx` | registered, but never reached: v0's `ArrayField` took every array | `CheckboxGroup` (a `fieldset` of `Checkbox`), reached with `ui:widget: checkboxes` on an array of `enum` |
| `array-field/ArrayField.jsx` | every array: enum items as a restricted tag select, others as free tags | `MultiSelect` for enum items; `TagsInput` (`Chip`s, Enter or blur adds, Backspace removes) for free text |
| `array-field/ArrayField.css` | its layout | tokens, no stylesheet |
| `date-widget/DateWidget.jsx` | `format: date`; sent `toISOString()`, a full date-time | `Input type="date"`, sending the JSON Schema `date` shape (`2026-12-09`) |
| `alt-date-widget/AltDateWidget.jsx` | `format: alt-date`; the same picker and value as DateWidget | `Input type="date"`, as above |
| `time-widget/TimeWidget.jsx` | `format: time`; sent `toISOString()`, a full date-time | `Input type="time"`, sending `HH:mm` |
| `date-time-widget/DateTimeWidget.jsx` | `format: date-time` | `DateTimeInput` (local `datetime-local`, kept as ISO as v0 sent it) |
| `alt-date-time-widget/AltDateTimeWidget.jsx` | `format: alt-datetime` | `DateTimeInput` (v0's was the same picker) |
| `color-widget/ColorWidget.jsx` | `format: color` | `Input type="color"` |
| `file-widget/FileWidget.jsx` | `format: data-url`; kept the antd upload response's `url`, though the upload had no `action` | `FileInput`, a seam until P1-T18: a named data URL, rjsf's own `data-url` shape |
| `hidden-widget/HiddenWidget.jsx` | `ui:widget: hidden` | `<input type="hidden">`, no label; never validated |

And the layout, `layouts/rjsf-form-layout/`:

| v0 | v1 |
| --- | --- |
| `RjsfFormLayout`: schema description as an info alert | `showDescription` (Markdown) |
| `RjsfFormLayout`: `ui:order` | `ui:order`, `*` included |
| `RjsfFormLayout`: `removeBlankDefault` | `withDefaults` drops a required field's blank default |
| `RjsfFormLayout`: `transformErrors` messages | `validate` / `toZod`, one sentence per rule |
| `RjsfFormLayout`: `omitExtraData={false}` | `submitValues` keeps undeclared stored keys |
| `CustomFieldTemplate`: error under the field | `Field` with `ErrorText`, `aria-invalid` and `aria-describedby` |
| `CustomObjectFieldTemplate`: the file source's field order, the delete-after interval and unit last | the same order, now as `ui:order` in `endpoint_v2/static/src/file.json` (v0 reads it too). The interval and unit stack rather than sit side by side |
| Markdown descriptions (`CustomMarkdown`) | `Markdown` from `ui/code`, wired as the control's description |

No adapter, connector, tool or workflow endpoint schema uses the date, time,
colour, file, hidden or checkboxes widgets today, so the value-shape changes
above reach no stored setting.

`format: email` is checked by zod's email rule, which is stricter than ajv's
(it rejects `a/b@example.com`); no schema uses it today.

Beyond v0's set, as the spec lists them: a cron **schedule** (`format: cron`
or `ui:widget: schedule`, said in words under the box) and the connector
**OAuth button** (`oauth` prop).

## Seams

- `FileInput.tsx` is marked `// SEAM: replace with P1-T18`. It keeps its
  props (a data URL in, a data URL out), so the swap stays in that file. No
  adapter, connector or tool schema uses `format: data-url` today.

## Fixtures

`src/v1/test/fixtures/schemas.fixture.json` holds every schema the four
endpoints return, written by `node scripts/v1-schema-fixtures.mjs` from the
backend sources the way each endpoint serves them: LLMWhisperer both as
cloud serves it and with OSS's image mode filtered out; only the connectors
`register.py` registers (`is_active`), less those the endpoint does not
offer (Redis queue, Oracle) or serves as `{}` (Unstract Cloud Storage); and
tool specs with `ToolUtils`' picker per enabled adapter, through the
`dto.Spec` round trip, with adapter enums. The backend code it copies by hand
is pinned by digest (`PINS`). CI's v1 Purity job runs `--check`, which fails
when the fixture is stale or a pinned definition changed, also on a PR that
touches only those backend files.
`fixtures.test.tsx` checks each one: every property has a widget, every shown
field renders, and every branch a user can reach in one step (each variant,
each choice option, each boolean flipped) validates and submits once filled.
The fields each branch shows, with kind and required flag, are held in
`__snapshots__/fields.md`, so a resolver change that alters any
of them fails until the snapshot is reviewed and updated.
