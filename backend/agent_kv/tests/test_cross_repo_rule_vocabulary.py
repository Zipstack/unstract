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

from agent_kv.hitl_rules import METRICS, MATCH_MODES, _STATUSES  # noqa: E402

#: What `agentic_extract_rules._evaluate_condition` reads off a `keys[]` entry.
_CLOUD_METRICS = {"confidence", "qa_status", "challenge_status", "found"}

#: What `agentic_extract_rules._COMPARISONS` maps.
_CLOUD_OPERATORS = {"lt", "lte", "gt", "gte", "eq", "ne"}

#: What the `kv` engine emits for either status
#: (`agentic_kv/src/engine/dataclasses.py`), and what §5a documents.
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
