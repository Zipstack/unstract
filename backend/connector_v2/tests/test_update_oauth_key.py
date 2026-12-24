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


def _update(
    query_params: dict,
    cached: dict | None,
    *,
    oauth: bool = True,
    cache_error: Exception | None = None,
) -> mock.MagicMock:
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
        mock.patch(f"{MODULE}.ConnectorInstance.supportsOAuth", return_value=oauth),
        mock.patch(
            f"{MODULE}.ConnectorAuthHelper.get_oauth_creds_from_cache",
            return_value=cached,
            side_effect=cache_error,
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


def test_without_an_oauth_key_the_form_is_saved_as_sent():
    serializer = _update({}, None)
    assert serializer.save.call_args.kwargs["connector_metadata"] == {
        "site_url": "https://contoso/sites/new"
    }


def test_a_connector_without_oauth_ignores_a_sent_key():
    serializer = _update({ConnectorAuthKey.OAUTH_KEY: "oauth:any"}, None, oauth=False)
    assert serializer.save.call_args.kwargs["connector_metadata"] == {
        "site_url": "https://contoso/sites/new"
    }


def test_another_fault_with_a_key_is_not_reported_as_an_expired_sign_in():
    with pytest.raises(ConnectionError):
        _update(
            {ConnectorAuthKey.OAUTH_KEY: "oauth:live"},
            None,
            cache_error=ConnectionError("cache down"),
        )
