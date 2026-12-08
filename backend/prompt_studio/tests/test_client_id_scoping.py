"""Run endpoints 404 a prompt_id / document_id / profile_manager from another
project, instead of resolving it org-wide and running it against this tool.
"""

import secrets
from unittest.mock import patch

import pytest
from django.test import TestCase
from permissions.roles import ResourceRole
from rest_framework.test import APIRequestFactory, force_authenticate
from utils.user_context import UserContext

from prompt_studio.prompt_studio_core_v2.models import CustomTool
from prompt_studio.prompt_studio_core_v2.views import PromptStudioCoreView
from prompt_studio.prompt_studio_document_manager_v2.models import DocumentManager
from prompt_studio.prompt_studio_v2.models import ToolStudioPrompt
from prompt_studio.tests.test_cross_org_isolation import OrgFixture, _make_profile
from prompt_studio.tests.test_tool_access_scoping import _grant

_SUBDIR = (
    "prompt_studio.prompt_studio_core_v2.views."
    "PromptStudioFileHelper.get_or_create_prompt_studio_subdirectory"
)


@pytest.mark.django_db
class ClientIdScopingTest(TestCase):
    def setUp(self) -> None:
        self.addCleanup(UserContext.set_organization_identifier, None)
        self.a = OrgFixture(f"org-{secrets.token_hex(3)}")
        _grant(self.a.user, self.a.tool, ResourceRole.OWNER)
        # A second project in the SAME org — its ids are foreign to self.a.tool.
        self.other = CustomTool.objects.create(
            tool_name="other-tool",
            description="sibling project",
            organization=self.a.org,
            created_by=self.a.user,
        )
        self.other_prompt = ToolStudioPrompt.objects.create(
            prompt_key="other_key", prompt="extract", tool_id=self.other
        )
        self.other_doc = DocumentManager.objects.create(
            document_name="other.pdf", tool=self.other, created_by=self.a.user
        )
        self.other_profile = _make_profile(
            "other-profile",
            self.other,
            self.a.adapter,
            is_default=True,
            created_by=self.a.user,
        )

    def _post(self, action, data):
        view = PromptStudioCoreView.as_view({"post": action})
        request = APIRequestFactory().post("/", data, format="json")
        request.session = {}
        force_authenticate(request, user=self.a.user)
        return view(request, pk=str(self.a.tool.tool_id))

    def test_fetch_response_foreign_prompt_is_404(self):
        resp = self._post(
            "fetch_response",
            {"id": str(self.other_prompt.prompt_id), "document_id": "x"},
        )
        assert resp.status_code == 404, resp.data

    def test_fetch_response_foreign_profile_is_404(self):
        resp = self._post(
            "fetch_response",
            {
                "id": str(self.a.prompt.prompt_id),
                "profile_manager": str(self.other_profile.profile_id),
            },
        )
        assert resp.status_code == 404, resp.data

    @patch(_SUBDIR, return_value="/tmp")
    def test_fetch_response_foreign_document_is_404(self, _subdir):
        resp = self._post(
            "fetch_response",
            {
                "id": str(self.a.prompt.prompt_id),
                "document_id": str(self.other_doc.document_id),
            },
        )
        assert resp.status_code == 404, resp.data

    def test_bulk_foreign_prompt_is_404(self):
        resp = self._post(
            "bulk_fetch_response",
            {
                "prompt_ids": [str(self.other_prompt.prompt_id)],
                "document_id": str(self.a.document.document_id),
            },
        )
        assert resp.status_code == 404, resp.data

    def test_bulk_foreign_profile_is_404(self):
        resp = self._post(
            "bulk_fetch_response",
            {
                "prompt_ids": [str(self.a.prompt.prompt_id)],
                "profile_manager": str(self.other_profile.profile_id),
            },
        )
        assert resp.status_code == 404, resp.data
