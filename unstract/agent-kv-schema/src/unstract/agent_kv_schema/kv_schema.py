"""Compile a user-authored nested key schema into a flat, ordered KeySpec list,
and reassemble flat extracted values back into the nested shape.

Leaf/interior rule (spec §7): a node is INTERIOR iff ALL of its values are objects
(its keys are child nodes); otherwise it is a LEAF defined by its scalar attributes.
A node mixing object and scalar values is a compile-time error. Reserved attribute
words cannot be used as child-node key names.
"""

from collections.abc import Mapping
from typing import Any

from .dataclasses import ArraySpec, KeySpec

RESERVED = {"description", "format", "required", "aliases", "multivalued"}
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
    arrays.append(
        ArraySpec(
            path=path,
            description=str(node.get("description", "")),
            item_specs=item_specs,
            key_column=str(node.get("_key", "")),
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
            aliases=list(node.get("aliases", [])),
            multivalued=bool(node.get("multivalued", False)) and not value_list,
            value_list=value_list,
        )
    )


def _compile_both(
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
