from django.urls import path

from agent_kv.hitl_config_views import AgentKVHitlConfigView, AgentKVHitlFieldsView
from agent_kv.job_views import AgentKVJobLogViewSet, AgentKVJobViewSet
from agent_kv.views import AgentKVKeyViewSet
from agent_kv.webhook_config_views import AgentKVWebhookConfigView

urlpatterns = [
    # The organisation default: every key without a row of its own inherits
    # it. Declared BEFORE the per-key route so neither shadows the other.
    path(
        "hitl-config/",
        AgentKVHitlConfigView.as_view(),
        name="agent_kv_hitl_config_default",
    ),
    path(
        "keys/<uuid:pk>/hitl-config/",
        AgentKVHitlConfigView.as_view(),
        name="agent_kv_hitl_config_key",
    ),
    path(
        "keys/<uuid:pk>/hitl-fields/",
        AgentKVHitlFieldsView.as_view(),
        name="agent_kv_hitl_fields",
    ),
    path(
        "keys/<uuid:pk>/webhook-config/",
        AgentKVWebhookConfigView.as_view(),
        name="agent_kv_webhook_config",
    ),
    path(
        "keys/",
        AgentKVKeyViewSet.as_view({"get": "list", "post": "create"}),
        name="agent_kv_key_list",
    ),
    path(
        "keys/<uuid:pk>/",
        AgentKVKeyViewSet.as_view(
            {"get": "retrieve", "patch": "partial_update", "delete": "destroy"}
        ),
        name="agent_kv_key_detail",
    ),
    path(
        "keys/<uuid:pk>/rotate/",
        AgentKVKeyViewSet.as_view({"post": "rotate"}),
        name="agent_kv_key_rotate",
    ),
    path(
        "keys/<uuid:pk>/postman-collection/",
        AgentKVKeyViewSet.as_view({"get": "download_postman_collection"}),
        name="agent_kv_key_postman_collection",
    ),
    # Read-only, session-authenticated, and NOT the public
    # `/api/v1/agentic-extract/...` surface -- see `job_views` for why the Logs
    # screen cannot call that one.
    path(
        "jobs/",
        AgentKVJobViewSet.as_view({"get": "list"}),
        name="agent_kv_job_list",
    ),
    path(
        "jobs/<uuid:pk>/logs/",
        AgentKVJobLogViewSet.as_view({"get": "list"}),
        name="agent_kv_job_logs",
    ),
]
