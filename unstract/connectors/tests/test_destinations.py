"""Destination guard wiring for connectors.

Two kinds of test:

- Coverage: every connector's JSON schema field whose name looks like a
  destination is either declared in ``DESTINATIONS`` or exempted, with a
  reason, in ``NON_DESTINATION_FIELDS``. Inactive connectors are included:
  switching one on should not need anyone to remember its destinations. It
  only sees schema fields with such names, so a setting the constructor reads
  but the schema omits, or one named like ``database``, needs a review.
- Hook: ``UnstractConnector`` checks the settings before a connector's own
  ``__init__`` runs, so a constructor that connects (SFTP) never gets to.
"""

import importlib
import json
import re
from pathlib import Path
from typing import Any

import pytest

import unstract.connectors.databases as databases
import unstract.connectors.filesystems as filesystems
from unstract.connectors.base import UnstractConnector
from unstract.connectors.connectorkit import Connectorkit
from unstract.connectors.constants import Common
from unstract.connectors.exceptions import ConnectorError, DestinationNotAllowedError
from unstract.core.network import destination
from unstract.core.network.destination import (
    GOOGLE_TOKEN_URI,
    MODE_ENV,
    DestinationKind,
    EmptyMeans,
    ServerPath,
)

# Field names that suggest a host, a URL, or something spliced into one. Broad
# on purpose: a false match costs one NON_DESTINATION_FIELDS line with a
# reason; a miss is an unchecked destination.
_DESTINATION_LIKE = re.compile(
    r"url|uri|host|server|endpoint|dsn|api_base|account|region|location|"
    r"credential|proxy|site|address|domain",
    re.IGNORECASE,
)

# Connectors that take a tenant-chosen destination; each must declare it.
_TAKES_A_DESTINATION = {
    "bigquery", "mariadb", "mssql", "mysql", "oracle_db", "postgresql",
    "redshift", "snowflake", "azure_cloud_storage", "google_cloud_storage",
    "http", "minio", "sftp", "sharepoint", "ucs",
}  # fmt: skip


def _connector_modules() -> list[str]:
    names = []
    for package in (databases, filesystems):
        root = Path(package.__file__).parent
        names += [
            f"{package.__name__}.{d.name}"
            for d in sorted(root.iterdir())
            if d.is_dir() and not d.name.startswith("__") and (d / "__init__.py").exists()
        ]
    return names


def _connector_class(module_name: str) -> type[UnstractConnector]:
    try:
        module = importlib.import_module(module_name)
    except ImportError as e:  # a native driver missing on this machine
        pytest.skip(f"{module_name} does not import here: {e}")
    connector = getattr(module, "metadata", {}).get(Common.CONNECTOR)
    if connector is None:
        pytest.skip(f"{module_name} registers no connector")
    return connector


def _schema_fields(node: Any, out: set[str]) -> set[str]:
    """Every property name anywhere in a JSON schema."""
    if isinstance(node, dict):
        for name, sub in (node.get("properties") or {}).items():
            out.add(name)
            _schema_fields(sub, out)
        for key in ("oneOf", "anyOf", "allOf"):
            for sub in node.get(key) or []:
                _schema_fields(sub, out)
        for sub in (node.get("dependencies") or {}).values():
            _schema_fields(sub, out)
        for key in ("if", "then", "else", "items"):
            if key in node:
                _schema_fields(node[key], out)
    return out


def _fields(connector: type[UnstractConnector]) -> set[str]:
    """Schema fields of the connector and of the connectors it extends."""
    fields: set[str] = set()
    for cls in connector.__mro__:
        if isinstance(cls, type) and issubclass(cls, UnstractConnector):
            if getattr(cls.get_json_schema, "__isabstractmethod__", False):
                continue
            # Not wrapped: a schema that fails to load must fail the test,
            # not pass it with no fields to check.
            schema = cls.get_json_schema()
            if schema:
                _schema_fields(json.loads(schema), fields)
    return fields


MODULES = _connector_modules()
_ids = {"ids": lambda m: m.rsplit(".", 1)[1]}


@pytest.mark.parametrize("module_name", MODULES, **_ids)
def test_every_destination_like_field_is_declared_or_exempted(module_name):
    connector = _connector_class(module_name)
    undecided = sorted(
        f
        for f in _fields(connector)
        if _DESTINATION_LIKE.search(f)
        and f not in connector.DESTINATIONS
        and f not in connector.NON_DESTINATION_FIELDS
    )
    assert not undecided, (
        f"{connector.__name__}: declare {undecided} in DESTINATIONS, or list them "
        "in NON_DESTINATION_FIELDS with the reason they are not dialled."
    )


@pytest.mark.parametrize("module_name", MODULES, **_ids)
def test_declarations_name_real_fields_and_kinds(module_name):
    connector = _connector_class(module_name)
    fields = _fields(connector)
    for field, kind in connector.DESTINATIONS.items():
        assert isinstance(kind, DestinationKind | EmptyMeans | ServerPath), (connector.__name__, field)
        assert field in fields, f"{connector.__name__}.DESTINATIONS names '{field}'"
    for field, reason in connector.NON_DESTINATION_FIELDS.items():
        assert field in fields and reason.strip(), (connector.__name__, field)


@pytest.mark.parametrize(
    "module_name",
    [m for m in MODULES if m.rsplit(".", 1)[1] in _TAKES_A_DESTINATION],
    **_ids,
)
def test_the_connectors_that_take_a_destination_declare_one(module_name):
    assert _connector_class(module_name).DESTINATIONS


def test_every_connector_that_takes_a_destination_was_found():
    found = {m.rsplit(".", 1)[1] for m in MODULES}
    assert _TAKES_A_DESTINATION <= found


# --------------------------------------------------------------------------- #
# The constructor hook
# --------------------------------------------------------------------------- #


@pytest.fixture
def enforce(monkeypatch):
    monkeypatch.setenv(MODE_ENV, "enforce")
    destination._dns_cache.clear()


class _Stub(UnstractConnector):
    """The abstract interface, filled in with inert answers."""

    @staticmethod
    def get_id() -> str:
        return "dialler|test"

    @staticmethod
    def get_name() -> str:
        return "Dialler"

    @staticmethod
    def get_description() -> str:
        return ""

    @staticmethod
    def get_icon() -> str:
        return ""

    @staticmethod
    def get_json_schema() -> str:
        return "{}"

    @staticmethod
    def can_write() -> bool:
        return False

    @staticmethod
    def can_read() -> bool:
        return False

    @staticmethod
    def requires_oauth() -> bool:
        return False

    @staticmethod
    def python_social_auth_backend() -> str:
        return ""

    @staticmethod
    def get_connector_mode():
        return None

    def test_credentials(self) -> bool:
        return True


class _Base(_Stub):
    """An intermediate class, like UnstractDB: takes a name, not settings."""

    def __init__(self, name: str) -> None:
        super().__init__(name)


class _Dialler(_Base):
    DESTINATIONS = {"host": DestinationKind.HOST}
    opened: list[str] = []

    def __init__(self, settings: dict[str, Any]) -> None:
        super().__init__("dialler")
        # Stands in for SFTP, which connects in its constructor.
        _Dialler.opened.append(settings["host"])


def test_a_private_destination_is_refused_before_the_constructor_runs(enforce):
    _Dialler.opened.clear()
    with pytest.raises(DestinationNotAllowedError) as exc:
        _Dialler({"host": "10.0.0.5"})
    assert _Dialler.opened == []
    assert isinstance(exc.value, ConnectorError)
    assert exc.value.status_code == 400 and exc.value.user_message


def test_settings_passed_by_keyword_are_checked_too(enforce):
    with pytest.raises(DestinationNotAllowedError):
        _Dialler(settings={"host": "127.0.0.1"})


def test_a_public_destination_reaches_the_constructor(enforce):
    _Dialler.opened.clear()
    _Dialler({"host": "93.184.216.34"})
    assert _Dialler.opened == ["93.184.216.34"]


def test_off_mode_changes_nothing(monkeypatch):
    monkeypatch.delenv(MODE_ENV, raising=False)
    _Dialler.opened.clear()
    _Dialler({"host": "10.0.0.5"})
    assert _Dialler.opened == ["10.0.0.5"]


@pytest.mark.parametrize("mode", [None, "off", "report"])
@pytest.mark.parametrize(
    "host",
    ["169.254.169.254", "100.100.100.200", "fe80::1", "metadata.google.internal"],
)
def test_link_local_and_metadata_hosts_are_refused_in_every_mode(monkeypatch, mode, host):
    monkeypatch.delenv(MODE_ENV, raising=False)
    if mode is not None:
        monkeypatch.setenv(MODE_ENV, mode)
    _Dialler.opened.clear()
    with pytest.raises(DestinationNotAllowedError) as exc:
        _Dialler({"host": host})
    assert _Dialler.opened == []
    assert exc.value.status_code == 400


def test_report_mode_logs_and_constructs(monkeypatch, caplog):
    monkeypatch.setenv(MODE_ENV, "report")
    _Dialler.opened.clear()
    _Dialler({"host": "10.0.0.5"})
    assert _Dialler.opened == ["10.0.0.5"]
    assert "would refuse" in caplog.text and "connector dialler|test" in caplog.text


def test_sftp_is_refused_before_it_connects(enforce, monkeypatch):
    from unstract.connectors.filesystems.sftp.sftp import SftpFS

    def must_not_connect(*_a, **_k):
        raise AssertionError("SFTP connected before the destination check")

    monkeypatch.setattr(
        "unstract.connectors.filesystems.sftp.sftp.SFTPFileSystem", must_not_connect
    )
    with pytest.raises(DestinationNotAllowedError):
        SftpFS({"host": "169.254.169.254", "port": "22", "user": "u", "password": "p"})


@pytest.mark.parametrize(
    ("connector_id", "settings"),
    [
        ("mysql", {"host": "10.0.0.5", "port": "3306", "user": "u", "password": "p",
                   "database": "d"}),
        ("postgresql", {"connection_url": "postgresql://u:p@127.0.0.1:5432/d"}),
        ("snowflake", {"account": "evil.example/x", "user": "u", "password": "p",
                       "database": "d", "schema": "s", "warehouse": "w", "role": "r"}),
        ("minio", {"endpoint_url": "http://169.254.169.254", "key": "k",
                   "secret": "s", "bucket": "b"}),
    ],
)  # fmt: skip
def test_real_connectors_are_refused_through_the_registry(
    enforce, connector_id, settings
):
    kit = Connectorkit()
    full_id = next(i for i in kit.connectors if i.startswith(f"{connector_id}|"))
    with pytest.raises(DestinationNotAllowedError):
        kit.get_connector_by_id(full_id, settings)


def test_a_dns_failure_is_a_retryable_503_not_a_400(enforce, monkeypatch):
    monkeypatch.setattr(
        destination, "_resolve_name", lambda _host: destination.REFUSED_DNS_FAILURE
    )
    with pytest.raises(DestinationNotAllowedError) as exc:
        _Dialler({"host": "flaky.example"})
    assert exc.value.retryable and exc.value.status_code == 503


@pytest.mark.parametrize("host", ["", "   ", None])
def test_an_empty_mysql_host_is_judged_as_localhost(enforce, host):
    # PyMySQL dials localhost on the tenant's port when host is empty.
    from unstract.connectors.databases.mysql.mysql import MySQL
    from unstract.connectors.destinations import check_connector_destinations

    settings = {"port": "6379", "user": "u", "password": "p"}
    if host is not None:
        settings["host"] = host
    with pytest.raises(DestinationNotAllowedError):
        check_connector_destinations(MySQL, settings)


# --------------------------------------------------------------------------- #
# UN-4717: Google token_uri and Oracle directories
# --------------------------------------------------------------------------- #

_SA_KEY = json.dumps(
    {
        "type": "service_account",
        "client_email": "a@b.c",
        "token_uri": "http://10.0.0.5/token",
    }
)


def test_bigquery_uses_the_pinned_token_uri(enforce):
    from unstract.connectors.databases.bigquery.bigquery import BigQuery

    connector = BigQuery({"json_credentials": _SA_KEY})
    assert connector.json_credentials["token_uri"] == GOOGLE_TOKEN_URI


def test_gcs_uses_the_pinned_token_uri(enforce, monkeypatch):
    import gcsfs

    from unstract.connectors.filesystems.google_cloud_storage.google_cloud_storage import (
        GoogleCloudStorageFS,
    )

    given: dict[str, Any] = {}
    monkeypatch.setattr(gcsfs, "GCSFileSystem", lambda **kwargs: given.update(kwargs))
    GoogleCloudStorageFS(
        {"project_id": "p", "json_credentials": _SA_KEY}
    ).get_fsspec_fs()
    assert given["token"]["token_uri"] == GOOGLE_TOKEN_URI


_ORACLE = {
    "user": "u",
    "password": "p",
    "dsn": "93.184.216.34:1521/ORCL",
    "wallet_password": "w",
}


@pytest.mark.parametrize("field", ["config_dir", "wallet_location"])
def test_oracle_refuses_a_directory_the_tenant_chose(enforce, field):
    from unstract.connectors.databases.oracle_db.oracle_db import OracleDB

    with pytest.raises(DestinationNotAllowedError, match=field):
        OracleDB({**_ORACLE, field: "/var/secrets"})
    OracleDB({**_ORACLE, field: "/opt/OracleCloud/MYDB"})
