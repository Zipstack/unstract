from django.contrib import admin

from .models import AgentKVOrganizationRateLimit


@admin.register(AgentKVOrganizationRateLimit)
class AgentKVOrganizationRateLimitAdmin(admin.ModelAdmin):
    list_display = [
        "organization",
        "concurrent_job_limit",
        "created_at",
        "modified_at",
    ]
    list_filter = ["created_at", "modified_at"]
    search_fields = ["organization__name", "organization__organization_id"]
    # `organization` is editable=False (server-managed). Listing it here is
    # what makes it VISIBLE on the change form -- Django excludes a
    # non-editable field from the form itself, so omitting it raises nothing
    # and simply hides which organisation the row belongs to. (An earlier
    # comment claimed a FieldError at page load; building the form without it
    # raises none.)
    #
    # The consequence either way is that this screen can change an existing
    # row's limit but cannot create a row for an organisation -- use
    # `agent_kv_set_org_limit` for that.
    readonly_fields = ["organization", "created_at", "modified_at"]
