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
| `errors` | `Record<string, string>` | One message per field, keyed by its dotted path (`safety_settings.hate_speech`): `validate`'s output, or the server's from `mapFieldErrors`. |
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
| `toZod(form)` | The same rules as a zod schema, for a react-hook-form resolver (`useAppForm` in `patterns/form`). Unknown keys pass. |
| `submittable(form, values)` | Shown fields only: blanks dropped, numbers typed, objects nested, no variant keys. |
| `submitValues(schema, values)` | `submittable`, plus every stored key the form does not show (OAuth tokens, `prompt_registry_id`), as v0's `omitExtraData: false` kept them. Fields of hidden branches are dropped. |
| `fieldKeys(schema)` | Every key the form can show, in any branch. |
| `kindOf(property)` | The widget a property renders as, or null when the form cannot show it. |
| `VARIANT_PREFIX` | Values keys that hold a variant choice; never sent. |

The form sits beside `patterns/form` and does not replace it. That one binds
hand-written forms to react-hook-form; this one renders a schema it does not
know in advance, so the caller owns plain values. Messages show through the
same `Field` and `ErrorText`, and `toZod` lets a caller hand the rules to
`useAppForm` if it wants react-hook-form's state.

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
merges into the earlier one key by key, so a `then` can rewrite a
description. Descriptions render as Markdown and describe their control.

## Parity with v0

v0's `components/rjsf-custom-widgets/` holds 19 files: 17 widgets and fields,
plus 2 stylesheets. Every one has a v1 counterpart; none is left out.

| v0 file | When rjsf used it | v1 |
| --- | --- | --- |
| `text-widget/TextWidget.jsx` | string | `Input` |
| `password-widget/PasswordWidget.jsx` | `format: password` | `SecretField` (Reveal, Copy) |
| `email-widget/EmailWidget.jsx` | `format: email` | `Input type="email"`, checked as an email |
| `url-widget/URLWidget.jsx` | `format: uri` (and the schemas' `url`) | `Input type="url"`, checked as a URL |
| `up-down-widget/UpDownWidget.jsx` | number, integer, `ui:widget: updown` | `Input type="number"`, typed, bounded and stepped |
| `checkbox-widget/CheckboxWidget.jsx` | boolean | `Switch`, as v1 settings toggle |
| `checkbox-widget/CheckboxWidget.css` | its layout | tokens on `Switch`, no stylesheet |
| `select-widget/SelectWidget.jsx` | `enum` (`enumNames` as labels) | `Select`, keeping the enum's own type |
| `checkboxes-widget/CheckboxesWidget.jsx` | array of `enum`, `ui:widget: checkboxes` | `CheckboxGroup` (a `fieldset` of `Checkbox`) |
| `array-field/ArrayField.jsx` | every array: enum items as a restricted tag select, others as free tags | `MultiSelect` for enum items; `TagsInput` (`Chip`s, Enter or blur adds, Backspace removes) for free text |
| `array-field/ArrayField.css` | its layout | tokens, no stylesheet |
| `date-widget/DateWidget.jsx` | `format: date` | `Input type="date"` |
| `alt-date-widget/AltDateWidget.jsx` | `format: alt-date` | `Input type="date"` (v0's was the same picker) |
| `time-widget/TimeWidget.jsx` | `format: time` | `Input type="time"` |
| `date-time-widget/DateTimeWidget.jsx` | `format: date-time` | `DateTimeInput` (local `datetime-local`, kept as ISO as v0 sent it) |
| `alt-date-time-widget/AltDateTimeWidget.jsx` | `format: alt-datetime` | `DateTimeInput` (v0's was the same picker) |
| `color-widget/ColorWidget.jsx` | `format: color` | `Input type="color"` |
| `file-widget/FileWidget.jsx` | `format: data-url` | `FileInput`, a seam until P1-T18: a named data URL, as rjsf keeps it |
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
backend sources (`--check` fails when it is stale). `fixtures.test.tsx`
checks each one: every property has a widget, every shown field renders, and
every branch a user can reach in one step (each variant, each choice option,
each boolean flipped) validates and submits once filled.
