"""The rule vocabulary both repos must agree on, pinned to literals.

`hitl_rules` validates a caller's metric, operator and status value here, in
``Zipstack/unstract``; the evaluation that gives them meaning is
``agentic_extract_rules`` in the private cloud repo. Nothing enforces that the
two agree, and drift is silent in both directions:

* a metric or operator this side accepts and the engine does not recognise is
  a 202 and a rule that never matches -- the outcome `hitl_rules`'s own module
  docstring says submit-time validation exists to prevent;
* a value the engine starts emitting that this side refuses is a 400 on a rule
  the review screen can legitimately produce.

Each repo stays internally consistent either way, so no test on either side
catches it alone. This is the same guard, and the same reasoning, as
``test_cross_repo_stage_name.py``: the expected values are **literals, not
imports**, because an import would make this pass vacuously wherever the other
side is absent -- which is every OSS checkout.

The cloud half lives beside `agentic_extract_rules`. Change one, change both.
"""

import os

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from agent_kv import hitl  # noqa: E402
from agent_kv.hitl import DECISION_PREFIXES  # noqa: E402
from agent_kv.hitl_rules import METRICS, MATCH_MODES, _STATUSES  # noqa: E402

#: What `agentic_extract_rules._evaluate_condition` reads off a `keys[]` entry.
_CLOUD_METRICS = {
    "confidence",
    "qa_status",
    "challenge_status",
    "found",
    # DERIVED on the cloud side rather than read off the entry: it answers
    # whether `confidence` is present, so the engine computes it instead of
    # subscripting a field of that name. A metric accepted here and not
    # derived there is the silent 202 this lock exists to catch.
    "has_confidence",
}

#: What `agentic_extract_rules._COMPARISONS` maps.
_CLOUD_OPERATORS = {"lt", "lte", "gt", "gte", "eq", "ne"}

#: What the `kv` engine emits for either status
#: (`agentic_kv/src/engine/dataclasses.py`), and what the `qa_passed` /
#: `challenge_passed` section of `docs/agent-kv-api.md` documents.
_CLOUD_STATUSES = {"unchecked", "passed", "failed"}

#: `agentic_extract_rules.should_push` reads `rules.get("match", "any")` and
#: compares against `"all"`.
_CLOUD_MATCH_MODES = {"any", "all"}


def test_every_metric_this_side_accepts_is_one_the_engine_evaluates():
    assert set(METRICS) == _CLOUD_METRICS


def test_no_operator_is_accepted_that_the_engine_cannot_apply():
    accepted = set()
    for operators, _types, _domain, _desc in METRICS.values():
        accepted |= set(operators)
    assert accepted == _CLOUD_OPERATORS


def test_the_status_vocabulary_matches_what_the_engine_emits():
    assert _STATUSES == _CLOUD_STATUSES


def test_the_match_modes_match():
    assert MATCH_MODES == _CLOUD_MATCH_MODES


#: The prefixes `agentic_extract_rules.should_push` puts on every reason it
#: returns: `("matched: " if pushed else "no match: ") + reason`.
#:
#: Pinned because `docs/agent-kv-api.md` §3d publishes them as a decode a
#: caller is told to key off -- "begins `matched: `" -- so a rename on the
#: other side makes the published contract wrong with both suites green.
#: That is the one output value this seam has, and the direction this change
#: made load-bearing; the sets above pin only the inputs.
_CLOUD_DECISION_PREFIXES = {"matched: ", "no match: "}


def test_the_decision_prefixes_this_side_publishes_are_the_ones_emitted():
    assert DECISION_PREFIXES == _CLOUD_DECISION_PREFIXES


def test_the_fallbacks_carry_a_published_prefix():
    """The seam's own fallbacks have to satisfy the table too.

    A review app older than the gate can return a selecting decision with no
    reason, and the fallback that fills it in is this side's -- so it has to
    start with a prefix §3d lists, or a caller decoding by prefix falls
    through every row.
    """
    for fallback in (hitl.MATCHED_NO_REASON, hitl.NO_MATCH_NO_REASON):
        assert any(fallback.startswith(p) for p in DECISION_PREFIXES), fallback


def test_the_packet_reason_is_published_verbatim():
    """A packet push's decision carries NEITHER published prefix, on purpose.

    It is not a rules decision -- no rules were consulted -- so it falls into
    §3d's "anything else" row, whose advice is to treat it as pushed when
    `hitl_queue_class` is present. A packet push has no queue class, so that
    row would read a successful push as unknown. §3d therefore lists this
    string explicitly, and this pins the two together: the constant is the
    caller-facing contract, and a reword here without the doc leaves a caller
    decoding by a string nothing emits.
    """
    import pathlib

    doc = pathlib.Path(__file__).resolve().parents[3] / "docs" / "agent-kv-api.md"
    assert f"`{hitl.PACKET_REASON}`" in doc.read_text(), hitl.PACKET_REASON
    assert not any(hitl.PACKET_REASON.startswith(p) for p in DECISION_PREFIXES)
