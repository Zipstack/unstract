"""Saving an edited OAuth connector whose sign-in has expired fails, rather than
saving the stored settings in place of the edits and the new account.
"""

from types import SimpleNamespace
from unittest import mock

import pytest
from connector_auth_v2.constants import ConnectorAuthKey
from connector_processor.exceptions import OAuthTimeOut

from connector_v2.views import ConnectorInstanceViewSet

SHAREPOINT_ID = "sharepoint|c8f4a9e2-7b3d-4e5f-a1c6-9d8e7f6b5a4c"
MODULE = "connector_v2.views"


def _update(query_params: dict, cached: dict | None) -> mock.MagicMock:
    view = ConnectorInstanceViewSet()
    view.request = SimpleNamespace(
        query_params=query_params,
        data={
            "connector_id": SHAREPOINT_ID,
            "connector_metadata": {"site_url": "https://contoso/sites/new"},
        },
        user=object(),
    )
    serializer = mock.MagicMock()
    serializer.instance.connector_id = SHAREPOINT_ID
    serializer.instance.connector_metadata = {"site_url": "https://contoso/sites/old"}
    with (
        mock.patch(f"{MODULE}.ConnectorInstance.supportsOAuth", return_value=True),
        mock.patch(
            f"{MODULE}.ConnectorAuthHelper.get_oauth_creds_from_cache",
            return_value=cached,
        ),
    ):
        view.perform_update(serializer)
    return serializer


def test_an_expired_sign_in_fails_the_save():
    with pytest.raises(OAuthTimeOut):
        _update({ConnectorAuthKey.OAUTH_KEY: "oauth:gone"}, None)


def test_a_live_sign_in_saves_the_form_with_its_tokens():
    serializer = _update(
        {ConnectorAuthKey.OAUTH_KEY: "oauth:live"}, {"access_token": "new"}
    )
    assert serializer.save.call_args.kwargs["connector_metadata"] == {
        "site_url": "https://contoso/sites/new",
        "access_token": "new",
    }
