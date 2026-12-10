from platform_api.permissions import IsOrganizationAdmin as PlatformIsOrganizationAdmin


class IsOrganizationAdmin(PlatformIsOrganizationAdmin):
    message = "Only organization admins can manage SuperExtract API keys."


__all__ = ["IsOrganizationAdmin"]
