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
    # `organization` is editable=False (server-managed), so it MUST be
    # read-only here or building the admin form raises FieldError at page
    # load. The consequence is that this screen can change an existing row's
    # limit but cannot create a row for an organisation -- use
    # `agent_kv_set_org_limit` for that.
    readonly_fields = ["organization", "created_at", "modified_at"]
