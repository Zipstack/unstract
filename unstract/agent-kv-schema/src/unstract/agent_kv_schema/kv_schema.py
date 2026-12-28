"""Compile a user-authored nested key schema into a flat, ordered KeySpec list,
and reassemble flat extracted values back into the nested shape.

Leaf/interior rule (spec §7): a node is INTERIOR iff ALL of its values are objects
(its keys are child nodes); otherwise it is a LEAF defined by its scalar attributes.
A node mixing object and scalar values is a compile-time error. Reserved attribute
words cannot be used as child-node key names.
"""

import contextvars
import logging
from collections.abc import Mapping
from typing import Any

from .dataclasses import ArraySpec, KeySpec

logger = logging.getLogger(__name__)

RESERVED = {
    "description",
    "format",
    "required",
    "aliases",
    "multivalued",
    "correct_from_custom_data",
}
RESERVED_NODE = {
    "_array",
    "description",
    "_key",
    "_dedup",
}  # node-level (distinct from leaf-attr RESERVED)

# Absolute structural-depth ceiling for callers that don't pass an explicit
# max_depth (the public compile/compile_arrays entry points). It only has to
# sit well below Python's ~1000 recursion limit so a hostile keys.json fails
# fast as a clean ValueError (-> SchemaError) instead of a RecursionError;
# compile_schema always passes the real, much smaller cap from SchemaCaps.
_DEFAULT_MAX_DEPTH = 100

# Lists of records nest at most this many list levels (a top-level list plus
# two nested ones), with `nested_rows` on.
MAX_LIST_LEVELS = 3


#: A single alias's length. Aliases reach the extraction prompt verbatim, so an
#: unbounded one is an unbounded prompt insertion; descriptions have carried a
#: cap for that reason since this compiled anything. Deliberately generous --
#: an alias is a label as it appears on the page, and a few of those are long
#: ("Total amount due including applicable taxes") -- and deliberately not the
#: same number as `max_description_len`, because reusing a cap named for one
#: field to bound another is how a later edit to either silently moves both.
MAX_ALIAS_LEN = 100


#: How many nodes may narrate in one compile, per level, before the rest are
#: summarised in a single line.
#:
#: The per-node tally below bounds lines per NODE, which is what the
#: one-line-per-entry defect needed. It does not bound the number of nodes, and
#: nothing does until `_enforce_shape_caps` runs -- which is AFTER this walk, by
#: necessity: the walk is what produces the specs those caps count. So a 256 KiB
#: payload of 1,303 offending leaves emitted 2,606 WARNING records (~100 KB of
#: message text) and was then refused for `max_leaves=200`. At 60 submits/min
#: from one key inside its own quota that is ~156,000 warning lines a minute.
#:
#: Counted SEPARATELY per level -- see `_NarrationBudget`. One shared counter let
#: the cheap INFO notice spend the actionable WARNING's allowance.
_NARRATION_BUDGET = 25


class _NarrationBudget:
    """Per-compile, per-level budget for the lines this module narrates.

    Bounds every per-node line this module narrates during one compile: the
    per-leaf alias WARNINGS and the per-array `_key`/`_dedup` INFO notice.

    **Two counters, not one.** The alias warnings are actionable -- an alias was
    dropped or truncated and the caller's key set is not what they wrote -- while
    the `_dedup` notice is a benign observation emitted for every `_key` array.
    Sharing one counter let a schema whose first 25 arrays declared `_key`
    suppress every alias warning that followed, so the submit returned 202 with
    its aliases silently dropped. It also made `flush()` -- a WARNING -- fire for
    a schema where nothing was wrong, telling the author to "fix the ones above"
    when nothing above had been emitted at WARNING at all.

    Held in a `ContextVar` rather than threaded through `_walk` ->
    `_walk_array` -> `_append_leaf` -> `_parse_aliases`, and rather than kept
    at module scope: a module-level counter is shared by concurrent compiles in
    the same process, while a ContextVar is per-thread and per-task, so
    concurrent compiles cannot see each other's budget.

    It still has to be reset -- `_compile_both` does it in a `finally`. A
    ContextVar is per-CONTEXT, not per-request, and sync Django reuses a worker
    thread's context across requests, so a budget left set would leak a spent
    one into the next compile on that thread and silently suppress its
    warnings.
    """

    __slots__ = ("remaining", "suppressed", "notices_remaining")

    def __init__(self) -> None:
        self.remaining = _NARRATION_BUDGET
        self.suppressed = 0
        self.notices_remaining = _NARRATION_BUDGET

    def take(self) -> bool:
        """True while this node may emit an actionable WARNING."""
        if self.remaining > 0:
            self.remaining -= 1
            return True
        self.suppressed += 1
        return False

    def take_notice(self) -> bool:
        """True while this node may emit a benign INFO notice.

        Its own counter, so it cannot spend `take()`'s. Suppressed notices are
        NOT counted into `flush()`: that line is a WARNING about work the author
        has to do, and a dropped observation is not.
        """
        if self.notices_remaining > 0:
            self.notices_remaining -= 1
            return True
        return False

    def flush(self) -> None:
        if self.suppressed:
            logger.warning(
                "agent-kv schema: %d further node(s) had something to report; "
                "per-node detail suppressed after %d nodes. Fix the ones above "
                "and re-submit to see the rest.",
                self.suppressed,
                _NARRATION_BUDGET,
            )


#: Unset outside a compile, which is what makes `_parse_aliases` usable on its
#: own (the tests call it directly) -- no budget means no suppression.
_narration_budget: "contextvars.ContextVar[_NarrationBudget | None]" = (
    contextvars.ContextVar("agent_kv_narration_budget", default=None)
)


def _parse_aliases(raw: Any, path: str) -> list[str]:
    """Validate and normalise a leaf's `aliases`.

    Strict about the type, like `_dedup` above and `_constraints` in
    `compile.py`, and for a sharper reason than tidiness now that the prompt
    reads the field.

    Normalisation is whitespace-stripping and exact de-duplication, both for
    the prompt's sake: a repeated alias is repeated instruction, and a
    leading-space alias is a different string for no reason an author could
    see.

    **Two shapes that submitted clean are now refused, deliberately: a bare
    string and a mapping.** `"aliases": "Vendor"` returned `202` on the merge
    base -- `list("Vendor")` is six one-character aliases, under the ten-alias
    cap -- so this is a real break for anyone who wrote it, and it is a `400`
    rather than a silent repair because all six of those characters would now
    reach the prompt. There is no reading of `"Vendor"` that is both safe and
    obvious: one alias is a guess at intent, six is the bug. The author has to
    see it. `"aliases": 5` went from a 500 to that same 400.

    Everything else that compiled on the merge base still compiles. `["   "]`,
    a 150-character alias and a non-string ENTRY all submitted fine there
    because nothing read the field, so 400ing any of them would turn a working
    pipeline into a hard failure on upgrade for a field whose type and length
    were never published. Blanks and non-strings are dropped, over-long aliases
    truncated, each with one warning per leaf, and the extraction still runs.
    """
    if not isinstance(raw, list):
        raise ValueError(
            f"'{path}' aliases must be a list of strings " f"(got {type(raw).__name__})"
        )
    # `seen` keeps first-occurrence ORDER, which the prompt depends on; the set
    # answers membership. The list alone made this O(n^2) in a count the caller
    # chooses: `max_aliases` is enforced after the whole schema is walked, so the
    # only bound during the walk is AGENT_KV_MAX_SCHEMA_BYTES, and 256 KiB holds
    # ~29k distinct aliases -- 2.3s of CPU before the 400, against ~2ms to parse
    # the same JSON.
    seen: list[str] = []
    seen_set: set[str] = set()
    # Tallied, not narrated. One line per OFFENDING ENTRY is unbounded by
    # anything a caller cannot choose: `max_aliases` is applied to the
    # survivors, so dropped blanks are counted by nothing, and tens of
    # thousands of them fit inside AGENT_KV_MAX_SCHEMA_BYTES on a submit that
    # is then accepted.
    blanks = 0
    truncated = 0
    dropped_types: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            # `list([...])` kept this as-is on the merge base, so the schema
            # submitted clean -- which makes it the compatibility case above,
            # not one of the already-broken shapes. Dropped, not refused.
            dropped_types.append(type(item).__name__)
            continue
        alias = item.strip()
        if not alias:
            # Nothing to insert into a prompt, and nothing the author can see
            # the loss of. Dropped rather than refused: see the docstring.
            blanks += 1
            continue
        if len(alias) > MAX_ALIAS_LEN:
            truncated += 1
            alias = alias[:MAX_ALIAS_LEN]
        if alias not in seen_set:
            seen_set.add(alias)
            seen.append(alias)
    # One decision per LEAF, so a leaf either narrates all of its problems or
    # none of them -- a leaf that reported its blanks but not its truncations
    # would read as having none.
    budget = _narration_budget.get()
    if (blanks or dropped_types or truncated) and budget is not None:
        if not budget.take():
            return seen
    if blanks:
        logger.warning("'%s': dropped %d blank alias(es)", path, blanks)
    if dropped_types:
        logger.warning(
            "'%s': dropped %d non-string alias(es) (%s)",
            path,
            len(dropped_types),
            ", ".join(sorted(set(dropped_types))),
        )
    if truncated:
        logger.warning(
            "'%s': truncated %d alias(es) to %d characters",
            path,
            truncated,
            MAX_ALIAS_LEN,
        )
    return seen


def _parse_key_column(raw: Any, path: str) -> str:
    """Validate an array's `_key`.

    `str(raw)` accepted anything, and the names it produced for a non-string
    -- `"5"`, `"{'sku': 1}"` -- were then rejected by
    `compile._reject_unknown_key_columns` with a message quoting that
    rendering back at the author, which is a worse error than naming the real
    problem. Row identity for `_dedup` reads this, so a value that is not a
    column name is a schema error here.
    """
    if not isinstance(raw, str):
        raise ValueError(
            f"'{path}' _key must be a column name (got {type(raw).__name__})"
        )
    return raw.strip()


def _parse_dedup(raw: Any, path: str) -> bool:
    """Validate the per-array `_dedup` flag.

    Strict about the type rather than truthy: `"_dedup": "false"` is a string
    and would be TRUE under a truthiness check, silently leaving dedup on for
    an author who explicitly asked for it off -- and silently dropping their
    duplicate rows. A wrong type is a schema error, not a default.
    """
    if isinstance(raw, bool):
        return raw
    raise ValueError(f"'{path}' _dedup must be true or false (got {type(raw).__name__})")


def _parse_correction(node: dict[str, Any], path: str) -> str:
    """Validate a leaf's `correct_from_custom_data` path; "" when unset."""
    raw = node.get("correct_from_custom_data")
    if raw is None:
        return ""
    if not isinstance(raw, str) or not all(raw.strip().split(".")):
        raise ValueError(
            f"'{path}' correct_from_custom_data must be a dotted path into "
            "custom_data, such as 'batch_id'"
        )
    if node.get("multivalued"):
        raise ValueError(
            f"'{path}' correct_from_custom_data is not supported on a multivalued key"
        )
    return raw.strip()


def _parse_format(raw: str):
    """Return (kind, enum_values, regex_pattern) for a declared format string."""
    if raw.startswith("enum:"):
        values = [v.strip() for v in raw[len("enum:") :].split(",") if v.strip()]
        return "enum", values, ""
    if raw.startswith("regex:"):
        return "regex", [], raw[len("regex:") :]
    return raw, [], ""


def _walk(
    node: dict[str, Any],
    path_parts: list[str],
    out: list[KeySpec],
    arrays: list[ArraySpec],
    *,
    max_depth: int = _DEFAULT_MAX_DEPTH,
    depth: int = 0,
    nested_rows: bool = False,
    list_depth: int = 1,
    crumb: tuple[str, ...] = (),
    where: str = "",
) -> None:
    """Walk one schema node into `out` (leaves) and `arrays` (lists).

    `list_depth` is the list level a list found here would sit at (1 = top
    level). `crumb` prefixes leaf breadcrumbs inside nested lists, and `where`
    is the full path of the enclosing list row, for messages only; both stay
    empty outside nested lists.
    """
    # HARD structural-depth ceiling at the TOP of the recursive walk. This is
    # the real backstop the compile.py `_max_depth` pre-check can't provide:
    # that check treats array columns as row-local (not nesting) and is blind
    # to a decoy top-level `_array` field's real nesting, so a schema can pass
    # it yet still recurse arbitrarily deep here. `depth` increments on EVERY
    # recursion (interior children AND array columns), so exceeding the cap
    # raises a clean ValueError -- surfaced as SchemaError by compile_schema --
    # instead of an uncaught RecursionError.
    if depth > max_depth:
        raise ValueError(f"schema exceeds max_depth={max_depth}")
    if not isinstance(node, dict) or not node:
        raise ValueError(
            f"Schema node at {'.'.join(path_parts) or '<root>'} must be a non-empty object"
        )

    if "_array" in node:
        _walk_array(
            node,
            path_parts,
            arrays,
            max_depth=max_depth,
            depth=depth,
            nested_rows=nested_rows,
            list_depth=list_depth,
            crumb=crumb,
            where=where,
        )
        return

    object_values = [v for v in node.values() if isinstance(v, dict)]
    scalar_keys = [k for k, v in node.items() if not isinstance(v, dict)]

    is_interior = len(object_values) == len(node)  # every value is an object
    is_leaf = len(object_values) == 0  # no value is an object

    if not is_interior and not is_leaf:
        raise ValueError(
            f"Schema node at {'.'.join(path_parts) or '<root>'} mixes object children "
            f"and scalar attributes; an interior node's values must all be objects"
        )

    if is_interior:
        for child_name, child_node in node.items():
            _walk(
                child_node,
                path_parts + [child_name],
                out,
                arrays,
                max_depth=max_depth,
                depth=depth + 1,
                nested_rows=nested_rows,
                list_depth=list_depth,
                crumb=crumb,
                where=where,
            )
        return

    _append_leaf(node, path_parts, scalar_keys, out, nested_rows=nested_rows, crumb=crumb)


def _walk_array(
    node: dict[str, Any],
    path_parts: list[str],
    arrays: list[ArraySpec],
    *,
    max_depth: int,
    depth: int,
    nested_rows: bool = False,
    list_depth: int = 1,
    crumb: tuple[str, ...] = (),
    where: str = "",
) -> None:
    """Compile an `_array` node into one ArraySpec.

    Column paths are row-LOCAL: each column walks with its own name as the
    whole path. Without `nested_rows` a list has no place in a row and is
    rejected: a direct `_array` column up front, and one under a group in the
    row once the column's walk has collected it into a local sink. With
    `nested_rows` both become the row's `nested_arrays`, to MAX_LIST_LEVELS.
    """
    path = ".".join(path_parts)
    shown = f"{where}.{path}" if where else path
    extra = set(node.keys()) - RESERVED_NODE
    if extra:
        raise ValueError(
            f"Array node at {shown or '<root>'} has unexpected keys {sorted(extra)}; "
            f"allowed: {sorted(RESERVED_NODE)}"
        )
    nested_list = nested_rows and list_depth > 1
    if nested_list:
        if list_depth > MAX_LIST_LEVELS:
            raise ValueError(
                f"List at {shown} exceeds max_depth: lists nest at most "
                f"{MAX_LIST_LEVELS} levels (a list plus two nested lists)"
            )
        for attr in ("_key", "_dedup"):
            if attr in node:
                raise ValueError(
                    f"Nested list at {shown} declares {attr}, which a nested list "
                    f"does not take: duplicate rows are judged on whole top-level rows"
                )
    item_schema = node["_array"]
    if not isinstance(item_schema, dict) or not item_schema:
        raise ValueError(f"Array item schema at {shown} must be a non-empty object")
    item_specs: list[KeySpec] = []
    nested_arrays: list[ArraySpec] = []
    # Leaves inside a nested list carry the list's name in their breadcrumb, so
    # the model can tell `line_items > amount` from the row's own `amount`.
    col_crumb = (*crumb, *path_parts) if nested_list else ()
    for col_name, col_node in item_schema.items():
        if not nested_rows and isinstance(col_node, dict) and "_array" in col_node:
            raise ValueError(
                f"Nested array at {shown}.{col_name} is P8b (not supported in P8a)"
            )
        nested: list[ArraySpec] = []
        _walk(
            col_node,
            [col_name],
            item_specs,
            nested,
            max_depth=max_depth,
            depth=depth + 1,
            nested_rows=nested_rows,
            list_depth=list_depth + 1,
            crumb=col_crumb,
            where=shown if nested_rows else "",
        )
        if nested and not nested_rows:
            raise ValueError(
                f"Nested array at {shown}.{nested[0].path} is not "
                f"supported: a list inside a list row"
            )
        nested_arrays.extend(nested)
    # A nested list refused `_key` above, so this is "" there; at the top level
    # `shown` is the array's own path.
    key_column = _parse_key_column(node.get("_key", ""), shown or "<root>")
    # `_key` SILENTLY WIDENS what `_dedup` collapses. Without a key, two rows
    # merge only when every column matches; with one, they merge when the key
    # alone matches -- so declaring `_key` on an array that never asked for
    # dedup starts discarding rows that differ in their other columns. `_dedup`
    # defaults to true, so an author who declared `_key` only to name row
    # identity gets the wider behaviour without having chosen it, and the
    # evidence is rows that are missing rather than rows that are wrong. Say so
    # once, at compile, where the schema is in front of whoever wrote it.
    if key_column and "_dedup" not in node:
        # Budgeted, like the alias warnings. `max_arrays` is enforced by
        # `compile._enforce_shape_caps`, which runs AFTER this walk, so during
        # the walk the only bound is AGENT_KV_MAX_SCHEMA_BYTES -- and 256 KiB
        # holds 4,178 minimal `_key`-declaring arrays. Unbudgeted, one submit
        # emitted 4,178 INFO records and then refused the schema anyway, so a
        # request that is otherwise a cheap 400 wrote ~750 KB of log; at the
        # per-key rate limit that is ~250,000 records a minute from one caller
        # inside its own quota. Exactly what `_NarrationBudget` was built for.
        #
        # `take_notice`, NOT `take`: this is a benign observation and it must not
        # spend the alias warnings' allowance. And the level is checked FIRST, so
        # a deployment running at WARNING neither pays for these nor lets them
        # consume a budget whose suppression it could never see.
        budget = _narration_budget.get()
        if logger.isEnabledFor(logging.INFO) and (budget is None or budget.take_notice()):
            logger.info(
                "agent-kv schema: array %r declares _key=%r with no explicit "
                "_dedup, so rows sharing that key will be COLLAPSED (dedup "
                'defaults to true). Set "_dedup": false to keep every row.',
                shown or "<root>",
                key_column,
            )
    # Only this list's own columns: a nested list's columns are checked by its
    # own `_walk_array` call above.
    for spec in item_specs:
        if spec.correct_from_custom_data:
            raise ValueError(
                f"'{shown}.{spec.path}' correct_from_custom_data is "
                "not supported on an array column: one value cannot name a row"
            )
    arrays.append(
        ArraySpec(
            path=path,
            description=str(node.get("description", "")),
            item_specs=item_specs,
            key_column=key_column,
            dedup_rows=_parse_dedup(node.get("_dedup", True), shown),
            nested_arrays=nested_arrays,
        )
    )


def _append_leaf(
    node: dict[str, Any],
    path_parts: list[str],
    scalar_keys: list[str],
    out: list[KeySpec],
    *,
    nested_rows: bool = False,
    crumb: tuple[str, ...] = (),
) -> None:
    """Compile a leaf node (scalar attributes only) into one KeySpec.

    `"multivalued": "list"` is a value list (a JSON list of strings) only with
    `nested_rows` on; otherwise any truthy `multivalued` means comma-joined, which
    is what production has always accepted.
    """
    unknown = [k for k in scalar_keys if k not in RESERVED]
    if unknown:
        raise ValueError(
            f"Leaf at {'.'.join(path_parts)} has unknown attribute(s) {unknown}; "
            f"allowed: {sorted(RESERVED)}"
        )
    if "description" not in node:
        raise ValueError(f"Leaf at {'.'.join(path_parts)} is missing a 'description'")

    kind, enum_values, regex_pattern = _parse_format(str(node.get("format", "string")))
    breadcrumb = " > ".join([*crumb, *path_parts])
    value_list = nested_rows and node.get("multivalued") == "list"
    out.append(
        KeySpec(
            path=".".join(path_parts),
            effective_description=f"{breadcrumb}: {node['description']}",
            format=kind,
            enum_values=enum_values,
            regex_pattern=regex_pattern,
            required=bool(node.get("required", False)),
            aliases=_parse_aliases(node.get("aliases", []), ".".join(path_parts)),
            multivalued=bool(node.get("multivalued", False)) and not value_list,
            value_list=value_list,
            correct_from_custom_data=_parse_correction(node, ".".join(path_parts)),
        )
    )


def _compile_both(
    spec_json: dict[str, Any],
    max_depth: int = _DEFAULT_MAX_DEPTH,
    *,
    nested_rows: bool = False,
):
    budget = _NarrationBudget()
    token = _narration_budget.set(budget)
    try:
        return _compile_both_inner(spec_json, max_depth, nested_rows=nested_rows)
    finally:
        # Flushed even when the walk raises: a schema refused for depth or for
        # a bad format has still already logged whatever it logged, and the
        # suppressed count is only meaningful next to those lines.
        budget.flush()
        _narration_budget.reset(token)


def _compile_both_inner(
    spec_json: dict[str, Any],
    max_depth: int = _DEFAULT_MAX_DEPTH,
    *,
    nested_rows: bool = False,
):
    if not isinstance(spec_json, dict):
        raise ValueError("Top-level key schema must be a JSON object")
    out: list[KeySpec] = []
    arrays: list[ArraySpec] = []
    for top_name, top_node in spec_json.items():
        if top_name == "_constraints":
            continue
        _walk(
            top_node,
            [top_name],
            out,
            arrays,
            max_depth=max_depth,
            nested_rows=nested_rows,
        )
    # v1 has value lists in list rows only: a top-level key takes the scalar
    # engine path (shared call, per-page reconcile, QA re-extraction), which
    # handles one string per key.
    for spec in out:
        if spec.value_list:
            raise ValueError(
                f"Leaf at {spec.path}: value lists outside a list row are not "
                f"supported yet"
            )
    return out, arrays


def compile(
    spec_json: dict[str, Any],
    max_depth: int = _DEFAULT_MAX_DEPTH,
    *,
    nested_rows: bool = False,
) -> list[KeySpec]:
    """Compile to an ordered flat list of SCALAR leaf KeySpecs (array nodes excluded)."""
    return _compile_both(spec_json, max_depth, nested_rows=nested_rows)[0]


def compile_arrays(
    spec_json: dict[str, Any],
    max_depth: int = _DEFAULT_MAX_DEPTH,
    *,
    nested_rows: bool = False,
) -> list[ArraySpec]:
    """Compile the top-level/interior-nested array nodes to an ordered list of ArraySpecs."""
    return _compile_both(spec_json, max_depth, nested_rows=nested_rows)[1]


def compile_all(
    spec_json: dict[str, Any],
    max_depth: int = _DEFAULT_MAX_DEPTH,
    *,
    nested_rows: bool = False,
) -> tuple[list[KeySpec], list[ArraySpec]]:
    """Both halves from ONE walk.

    `compile` and `compile_arrays` each run the full recursive walk and discard
    the half they were not asked for, so calling both parses every leaf twice --
    which doubled the alias warnings and the validation cost of every submit.
    """
    return _compile_both(spec_json, max_depth, nested_rows=nested_rows)


def reassemble(
    values: dict[str, Any],
    specs: list[KeySpec],
    arrays: list[ArraySpec] = None,
    array_values: dict[str, Any] = None,
    *,
    nest_rows: bool = False,
) -> dict[str, Any]:
    """Rebuild the nested dict from flat {dotted_path: value}.

    Iterates `specs` (so output key order follows the schema) and places each
    present value at its dotted path. Multi-valued leaves are comma-separated
    strings and pass through verbatim; value-list leaves are JSON lists and pass
    through as they are. Paths absent from `values` are skipped.

    Arrays (P8a): for each ArraySpec in `arrays`, place its pre-rendered
    list-of-dicts (from `array_values[path]`) at its dotted path. Scalar-only
    callers (arrays/array_values=None) behave identically to before.

    `nest_rows=True` also nests each row's grouped columns (`va.sole` ->
    `{"va": {"sole": ...}}`) with `nest_dotted`. The default keeps rows flat,
    which is what the production API returns.
    """
    out: dict[str, Any] = {}
    for spec in specs:
        if spec.path not in values:
            continue
        parts = spec.path.split(".")
        node = out
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = values[spec.path]
    for aspec in arrays or []:
        rows = (array_values or {}).get(aspec.path)
        if rows is None:
            continue
        parts = aspec.path.split(".")
        node = out
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        if nest_rows:
            rows = [nest_dotted(row) for row in rows]
        node[parts[-1]] = rows  # list-of-dicts
    return out


def nest_dotted(flat: Mapping[str, Any]) -> dict[str, Any]:
    """Nest a flat {dotted_key: value} mapping: {"va.sole": 1} -> {"va": {"sole": 1}}.

    Keys keep their first-seen order at every level. A key that is both a value
    and a group prefix (`a` and `a.b`) has no nested form and raises ValueError;
    compiled specs never produce one, since a node is either a leaf or a group.

    A value that is a non-empty list of mappings is a list of records (a nested
    list's sub-rows): each sub-row is nested the same way. Value lists (lists
    of strings) pass through unchanged.
    """
    out: dict[str, Any] = {}
    groups: set[int] = set()  # ids of the dicts this call created for groups
    for key, value in flat.items():
        parts = key.split(".")
        node = out
        for part in parts[:-1]:
            if part not in node:
                node[part] = {}
                groups.add(id(node[part]))
            elif id(node[part]) not in groups:  # a value (even None or {}), not a group
                raise ValueError(f"{key!r} nests under the value at {part!r}")
            node = node[part]
        if parts[-1] in node:
            raise ValueError(f"{key!r} is both a value and a group")
        if (
            isinstance(value, list)
            and value
            and all(isinstance(v, Mapping) for v in value)
        ):
            value = [nest_dotted(v) for v in value]
        node[parts[-1]] = value
    return out
