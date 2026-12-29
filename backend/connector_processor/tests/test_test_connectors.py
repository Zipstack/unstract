"""Testing an OAuth connector before it is saved: the form's settings are tested
with the signed-in account's tokens, not replaced by them.
"""

from unittest import mock

import pytest
from connector_auth_v2.constants import ConnectorAuthKey

from connector_processor.connector_processor import ConnectorProcessor
from connector_processor.exceptions import OAuthTimeOut

SHAREPOINT_ID = "sharepoint|c8f4a9e2-7b3d-4e5f-a1c6-9d8e7f6b5a4c"
MODULE = "connector_processor.connector_processor"


def _test(credentials: dict, cached: dict | None, oauth: bool = True) -> dict:
    connector = mock.MagicMock()
    connector.test_credentials.return_value = True
    with (
        mock.patch(
            f"{MODULE}.fetch_connectors_by_key_value",
            return_value=[{"id": SHAREPOINT_ID, "oauth": oauth}],
        ),
        mock.patch(
            f"{MODULE}.ConnectorAuthHelper.get_oauth_creds_from_cache",
            return_value=cached,
        ) as from_cache,
        mock.patch(f"{MODULE}.Connectorkit") as kit,
    ):
        kit.return_value.get_connector_by_id.return_value = connector
        assert ConnectorProcessor.test_connectors(SHAREPOINT_ID, credentials)
        if oauth and ConnectorAuthKey.OAUTH_KEY in credentials:
            from_cache.assert_called_once_with(
                cache_key=credentials[ConnectorAuthKey.OAUTH_KEY], delete_key=False
            )
        return kit.return_value.get_connector_by_id.call_args.args[1]


def test_oauth_test_keeps_the_form_settings():
    tested = _test(
        {
            "site_url": "https://contoso.sharepoint.com/sites/finance",
            "drive_id": "b!drive",
            "auth_type": "oauth",
            ConnectorAuthKey.OAUTH_KEY: "oauth:key",
        },
        {"access_token": "tok", "refresh_token": "ref", "provider": "azure"},
    )
    assert tested == {
        "site_url": "https://contoso.sharepoint.com/sites/finance",
        "drive_id": "b!drive",
        "auth_type": "oauth",
        "access_token": "tok",
        "refresh_token": "ref",
        "provider": "azure",
    }


def test_oauth_tokens_win_over_form_values():
    tested = _test(
        {"access_token": "stale", ConnectorAuthKey.OAUTH_KEY: "oauth:key"},
        {"access_token": "fresh"},
    )
    assert tested == {"access_token": "fresh"}


def test_without_a_sign_in_the_form_is_tested_as_sent():
    credentials = {"auth_type": "client_credentials", "client_id": "id"}
    assert _test(credentials, None) == credentials


def test_an_expired_sign_in_is_not_tested_with_stored_tokens():
    with (
        mock.patch(
            f"{MODULE}.fetch_connectors_by_key_value",
            return_value=[{"id": SHAREPOINT_ID, "oauth": True}],
        ),
        mock.patch(
            f"{MODULE}.ConnectorAuthHelper.get_oauth_creds_from_cache",
            return_value=None,
        ),
        mock.patch(f"{MODULE}.Connectorkit") as kit,
        pytest.raises(OAuthTimeOut),
    ):
        ConnectorProcessor.test_connectors(
            SHAREPOINT_ID,
            {"access_token": "other-account", ConnectorAuthKey.OAUTH_KEY: "gone"},
        )
    kit.assert_not_called()


def test_a_failed_cache_read_raises_rather_than_asking_to_sign_in_again():
    # As update does: only a missing cache entry is an expired sign-in.
    with (
        mock.patch(
            f"{MODULE}.fetch_connectors_by_key_value",
            return_value=[{"id": SHAREPOINT_ID, "oauth": True}],
        ),
        mock.patch(
            f"{MODULE}.ConnectorAuthHelper.get_oauth_creds_from_cache",
            side_effect=ConnectionError("cache down"),
        ),
        mock.patch(f"{MODULE}.Connectorkit") as kit,
        pytest.raises(ConnectionError),
    ):
        ConnectorProcessor.test_connectors(
            SHAREPOINT_ID, {ConnectorAuthKey.OAUTH_KEY: "oauth:key"}
        )
    kit.assert_not_called()
