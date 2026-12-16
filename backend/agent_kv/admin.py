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
    # `organization` is editable=False (server-managed), and Django excludes a
    # non-editable field from the form, so listing it here is what makes it
    # VISIBLE on the change form. Either way this screen can change an existing
    # row's limit but cannot create a row -- use `agent_kv_set_org_limit`.
    readonly_fields = ["organization", "created_at", "modified_at"]
