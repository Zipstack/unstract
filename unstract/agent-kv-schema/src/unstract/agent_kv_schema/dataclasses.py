"""Dataclasses for the key-value extractor.

ExecutionResult is intentionally NOT defined here — code execution reuses the
imported src/core code_executor's result type (see spec §4, §10).
"""

from dataclasses import dataclass, field

# Both specs are FROZEN. They are compile output: produced once by
# `kv_schema._walk` and then read by the cloud engine's prompt generator and QA
# pass, and -- for the leaf paths only -- by the constraint evaluator in this
# package. `aliases` is NOT among what the evaluator reads: constraints address
# a key by its dotted SCHEMA path, while an alias is a label on the PAGE, so
# `_constraints` does not accept one. Nothing assigns to a field (the one derived variant,
# `normalizers`' scalar view of a multivalued leaf, already goes through
# `dataclasses.replace`), so freezing costs nothing and makes a stray mutation
# in a later stage a loud AttributeError instead of a spec that disagrees with
# the schema the caller submitted.


@dataclass(frozen=True)
class KeySpec:
    """One compiled leaf key from the user's nested key schema."""

    path: str  # dotted path, e.g. "vendor.address.city"
    effective_description: str  # breadcrumb + leaf description
    format: str = "string"  # kind: string|number|date|currency|enum|regex|<freetext>
    enum_values: list[str] = field(default_factory=list)  # set when format == "enum"
    regex_pattern: str = ""  # set when format == "regex"
    required: bool = False
    aliases: list[str] = field(default_factory=list)
    multivalued: bool = False  # value is a comma-separated string
    #: Dotted path into the request's `custom_data` holding this key's known
    #: value. The engine uses it only for characters OCR confuses; "" = off.
    correct_from_custom_data: str = ""


@dataclass(frozen=True)
class ArraySpec:
    """One compiled FLAT-array node (P8a). `path` = dotted array location (e.g. 'line_items',
    'invoice.lines'). `item_specs` = the declared columns as row-LOCAL scalar KeySpecs (their
    `path` is the bare column name). Nested arrays inside an item are P8b and rejected at compile.
    """

    path: str
    description: str = ""
    item_specs: list[KeySpec] = field(default_factory=list)
    #: The column that identifies a row, declared per array as `"_key": "sku"`.
    #: `""` means positional, which is the default.
    #:
    #: What it is FOR is `dedup_rows` below: with a key column declared, two
    #: rows agreeing on it are the same row, so the later one is dropped even
    #: where the other cells differ. Without one, only rows identical in every
    #: extracted cell collapse. The author saying "`sku` identifies a line"
    #: is the only thing that can distinguish a genuine repeat from an OCR
    #: artefact, which is why it is declared rather than inferred.
    #:
    #: Read by the cloud engine's array extractor, which builds a row's dedup
    #: signature from this column alone when it is declared. Before that it was
    #: read by nothing beyond `compile._reject_unknown_key_columns` checking
    #: the name resolves -- so declaring it on a stored schema now CHANGES
    #: extraction output: rows agreeing on the key column collapse even where
    #: other cells differ. See `docs/agent-kv-api.md` 6.2.
    key_column: str = ""
    required: bool = False
    #: Collapse rows identical in EVERY extracted cell? Declared per array as
    #: `"_dedup": false`.
    #:
    #: Defaults True, which is the pre-existing behaviour and is wanted for the
    #: corpus the extractor was built against: layout-preserving OCR repeats a
    #: label once per replicate column, producing rows identical in every cell.
    #:
    #: It is NOT lossless. A document that genuinely contains two identical line items
    #: comes back with one, so the row count and any calculation summing or
    #: counting the rows are wrong -- and the codegen path consumes exactly
    #: these rows. Being unable to tell two real records from one OCR artefact
    #: is a reason not to guess, so a schema author who knows their documents
    #: can say so. Default left at True rather than flipped: changing it would
    #: trade a known-wrong case for an untested one on the corpus this was
    #: built for.
    dedup_rows: bool = True
