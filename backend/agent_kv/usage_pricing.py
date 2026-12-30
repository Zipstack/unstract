"""What a job's reported cost is, once the deployment's price is applied.

On a job that runs on the service's own models, the figure the engine reports
as ``usage_summary["total_cost"]`` is the deployment's own spend, not something
its customer should see. A deployment that prices its service installs a
``usage_pricer`` (``get_plugin("agent_kv")``): ``usage_pricer(job, usage_summary)
-> dict`` whose ``total_cost`` is the customer's charge, or None. This module
knows no prices; it only asks.

A job on the customer's own model keys keeps the engine's figure. A deployment
with no pricer hides the figure (``total_cost`` None) on a platform-funded job.
"""

import logging
import math

from plugins import get_plugin

from agent_kv.models import AgentKVJob, Funding

logger = logging.getLogger(__name__)


def _price_of(priced: object) -> float | int | None:
    cost = priced.get("total_cost") if isinstance(priced, dict) else None
    if isinstance(cost, bool) or not isinstance(cost, (int, float)):
        return None
    return cost if math.isfinite(cost) else None


def priced_usage(job: AgentKVJob, usage_summary: dict | None) -> dict | None:
    """``usage_summary`` with the deployment's price as its ``total_cost``.

    A summary that is not a dict, or a job on its own model, is returned as is
    (the same object). Otherwise a COPY comes back in which only ``total_cost``
    differs: the pricer's, or None when there is no pricer, it raised, or its
    figure is missing or not a number. Every other key, ``pages`` above all,
    stays the executor's, because ``pages_billable`` is derived from it in the
    same UPDATE and a pricer must not change what is billed.

    Never raises.
    """
    if not isinstance(usage_summary, dict):
        return usage_summary
    if job.llm_funding == Funding.OWN:
        return usage_summary
    cost = None
    try:
        pricer = (get_plugin("agent_kv") or {}).get("usage_pricer")
        if pricer is not None:
            cost = _price_of(pricer(job, dict(usage_summary)))
    except Exception:
        logger.warning(
            "agent-kv: could not price the usage of job %s; its cost is hidden",
            getattr(job, "id", None),
            exc_info=True,
        )
    return {**usage_summary, "total_cost": cost}
