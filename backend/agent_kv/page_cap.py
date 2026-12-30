"""Platform page caps for Agent-KV jobs that run on Unstract-paid models or OCR."""


def org_page_limit(organization_id) -> int | None:
    """The limit support set for one organisation, or None when it has no row.

    `organization_id` is the Organization primary key (`AgentKVJob.organization_id`),
    not the slug. The lookup filters on that explicit id through the model's
    plain manager: the Agent-KV submit route leaves the organisation
    thread-local unset, so a manager that filtered on it would match nothing.
    """
    from agent_kv.models import AgentKVOrganizationPageLimit

    return (
        AgentKVOrganizationPageLimit.objects.filter(organization_id=organization_id)
        .values_list("platform_page_limit", flat=True)
        .first()
    )
