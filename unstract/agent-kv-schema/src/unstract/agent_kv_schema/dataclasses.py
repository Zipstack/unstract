"""Dataclasses for the key-value extractor.

ExecutionResult is intentionally NOT defined here — code execution reuses the
imported src/core code_executor's result type (see spec §4, §10).
"""

from dataclasses import dataclass, field

# Both specs are FROZEN. They are compile output: produced once by
# `kv_schema._walk` and then read by the cloud engine's prompt generator and QA
# pass, and -- for the leaf paths only -- by the constraint evaluator in this
# package. That last clause used to read "the prompt generator, the QA pass and
# the constraint evaluator", of the specs as a whole, which was wrong about
# `aliases` in a way worth stating: constraints address a key by its dotted
# SCHEMA path, while an alias is a label on the PAGE, so the evaluator has no
# use for one and reading the comment the other way would have an author expect
# `_constraints` to accept an alias. Nothing assigns to a field (the one derived variant,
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
    #: The docstring above used to call it "a column used for row identity in
    #: scoring", which named a consumer that does not exist -- nothing scored
    #: by it, and nothing read it at all beyond
    #: `compile._reject_unknown_key_columns` checking the name resolves.
    key_column: str = ""
    required: bool = False
    #: Collapse rows identical in EVERY extracted cell? Declared per array as
    #: `"_dedup": false`.
    #:
    #: Defaults True, which is the pre-existing behaviour and is wanted for the
    #: corpus the extractor was built against: layout-preserving OCR repeats a
    #: label once per replicate column, producing rows identical in every cell.
    #:
    #: But it is NOT lossless, and the docstring that claimed it was has been
    #: corrected. A document that genuinely contains two identical line items
    #: comes back with one, so the row count and any calculation summing or
    #: counting the rows are wrong -- and the codegen path consumes exactly
    #: these rows. Being unable to tell two real records from one OCR artefact
    #: is a reason not to guess, so a schema author who knows their documents
    #: can say so. Default left at True rather than flipped: changing it would
    #: trade a known-wrong case for an untested one on the corpus this was
    #: built for.
    dedup_rows: bool = True
