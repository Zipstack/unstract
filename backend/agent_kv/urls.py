from django.urls import path

from agent_kv.hitl_config_views import AgentKVHitlConfigView, AgentKVHitlFieldsView
from agent_kv.views import AgentKVKeyViewSet

urlpatterns = [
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
        "keys/<uuid:pk>/rotate/",
        AgentKVKeyViewSet.as_view({"post": "rotate"}),
        name="agent_kv_key_rotate",
    ),
]
