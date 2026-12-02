"""Same-organization access to Prompt Studio child endpoints.

Org scoping on the managers stops another organization, but not a member of
the same organization who was never given the project. These endpoints must
follow ``CustomTool.objects.for_user``: the owner, a shared user and an org
admin see the project's rows; any other member sees none of them.
"""

import secrets
import uuid
from unittest.mock import patch

import pytest
from account_v2.models import User
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from permissions.roles import ResourceRole
from rest_framework.test import APIRequestFactory, force_authenticate
from tenant_account_v2.models import ResourceMembership
from utils.user_context import UserContext

from prompt_studio.prompt_studio_core_v2.models import CustomTool
from prompt_studio.prompt_studio_document_manager_v2.models import DocumentManager
from prompt_studio.prompt_studio_document_manager_v2.views import (
    PromptStudioDocumentManagerView,
)
from prompt_studio.prompt_studio_index_manager_v2.views import IndexManagerView
from prompt_studio.prompt_studio_output_manager_v2.views import PromptStudioOutputView
from prompt_studio.prompt_studio_v2.views import ToolStudioPromptView
from prompt_studio.tests.test_cross_org_isolation import OrgFixture


def _grant(user, tool, role) -> None:
    ResourceMembership.objects.create(
        user=user,
        role=role,
        content_type=ContentType.objects.get_for_model(CustomTool),
        object_id=str(tool.tool_id),
    )


@pytest.mark.django_db
class ToolAccessScopingTest(TestCase):
    def setUp(self) -> None:
        self.addCleanup(UserContext.set_organization_identifier, None)
        self.a = OrgFixture(f"org-{secrets.token_hex(3)}")
        self.owner = self.a.user
        self.outsider = self._member("outsider")
        self.shared = self._member("shared")
        _grant(self.owner, self.a.tool, ResourceRole.OWNER)
        _grant(self.shared, self.a.tool, ResourceRole.VIEWER)

    def _member(self, name: str) -> User:
        return User.objects.create_user(
            username=f"{name}-{secrets.token_hex(3)}@example.com",
            email=f"{name}-{secrets.token_hex(3)}@example.com",
            password=secrets.token_urlsafe(),
        )

    def _call(self, view_cls, actions, method, user, data=None):
        view = view_cls.as_view(actions)
        factory = APIRequestFactory()
        if method == "get":
            request = factory.get("/", data or {})
        else:
            request = factory.post("/", data or {}, format="json")
        force_authenticate(request, user=user)
        return view(request)

    def _ids(self, response, key):
        assert response.status_code == 200, response.data
        return {str(row[key]) for row in response.data}

    # --- list endpoints ---------------------------------------------------

    def _outputs(self, user, params):
        return self._ids(
            self._call(PromptStudioOutputView, {"get": "list"}, "get", user, params),
            "prompt_output_id",
        )

    def _prompts(self, user, params):
        return self._ids(
            self._call(ToolStudioPromptView, {"get": "list"}, "get", user, params),
            "prompt_id",
        )

    def _documents(self, user):
        return self._ids(
            self._call(
                PromptStudioDocumentManagerView,
                {"get": "list"},
                "get",
                user,
                {"tool_id": str(self.a.tool.tool_id)},
            ),
            "document_id",
        )

    def _indexes(self, user):
        return self._ids(
            self._call(
                IndexManagerView,
                {"get": "list"},
                "get",
                user,
                {"document_manager": str(self.a.document.document_id)},
            ),
            "index_manager_id",
        )

    def _all_lists(self, user):
        tool = {"tool_id": str(self.a.tool.tool_id)}
        return {
            "outputs": self._outputs(user, tool),
            "outputs_unfiltered": self._outputs(user, {}),
            "prompts": self._prompts(user, tool),
            "prompts_unfiltered": self._prompts(user, {}),
            "documents": self._documents(user),
            "indexes": self._indexes(user),
        }

    def test_outsider_lists_nothing(self):
        assert all(not rows for rows in self._all_lists(self.outsider).values())

    def _assert_sees_project(self, user):
        lists = self._all_lists(user)
        output_id = str(self.a.output.prompt_output_id)
        prompt_id = str(self.a.prompt.prompt_id)
        assert output_id in lists["outputs"]
        assert output_id in lists["outputs_unfiltered"]
        assert prompt_id in lists["prompts"]
        assert prompt_id in lists["prompts_unfiltered"]
        assert str(self.a.document.document_id) in lists["documents"]
        assert str(self.a.index.index_manager_id) in lists["indexes"]

    def test_owner_lists_project_rows(self):
        self._assert_sees_project(self.owner)

    def test_shared_user_lists_project_rows(self):
        self._assert_sees_project(self.shared)

    def test_org_admin_lists_project_rows(self):
        with patch(
            "prompt_studio.prompt_studio_core_v2.models."
            "OrganizationMemberService.is_user_organization_admin",
            return_value=True,
        ):
            self._assert_sees_project(self.outsider)

    # --- output actions keyed by tool_id ----------------------------------

    def _default_profile_output(self, user):
        return self._call(
            PromptStudioOutputView,
            {"get": "get_output_for_tool_default"},
            "get",
            user,
            {
                "tool_id": str(self.a.tool.tool_id),
                "document_manager": str(self.a.document.document_id),
            },
        )

    def _latest_by_keys(self, user):
        return self._call(
            PromptStudioOutputView,
            {"get": "latest_outputs_by_keys"},
            "get",
            user,
            {
                "tool_id": str(self.a.tool.tool_id),
                "prompt_keys": self.a.prompt.prompt_key,
            },
        )

    def test_outsider_is_refused_output_actions(self):
        assert self._default_profile_output(self.outsider).status_code == 404
        assert self._latest_by_keys(self.outsider).status_code == 404

    def test_shared_user_gets_output_actions(self):
        assert self._default_profile_output(self.shared).status_code == 200
        response = self._latest_by_keys(self.shared)
        assert response.status_code == 200, response.data
        assert response.data == {self.a.prompt.prompt_key: "secret"}

    # --- document create --------------------------------------------------

    def _create_document(self, user, tool_id=None):
        return self._call(
            PromptStudioDocumentManagerView,
            {"post": "create"},
            "post",
            user,
            {"tool": str(tool_id or self.a.tool.tool_id)},
        )

    def test_outsider_cannot_create_document_in_project(self):
        response = self._create_document(self.outsider)

        assert response.status_code == 404, response.data
        assert DocumentManager.objects.filter(tool=self.a.tool).count() == 1

    def test_unshared_and_nonexistent_tools_answer_alike(self):
        unshared = self._create_document(self.outsider)
        missing = self._create_document(self.outsider, tool_id=uuid.uuid4())

        assert missing.status_code == unshared.status_code == 404
        assert missing.data == unshared.data

    def test_shared_user_can_create_document(self):
        response = self._create_document(self.shared)

        assert response.status_code == 201, response.data
        assert DocumentManager.objects.filter(
            pk=response.data["document_id"], tool=self.a.tool
        ).exists()
