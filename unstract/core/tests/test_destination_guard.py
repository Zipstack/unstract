"""Tests for the adapter and connector destination guard.

DNS is stubbed so the suite does not depend on the network. The value formats
are the ones saved adapters and connectors actually use (from the 2026-12-01
staging audit for UN-4686): legacy Snowflake locators, MSSQL ``tcp:host,port``
and named instances, libpq key=value strings, Oracle descriptors.
"""

import json
import logging
import socket
import threading
import time

import pytest

from unstract.core.network import destination
from unstract.core.network.destination import (
    ALLOWED_HOSTS_ENV,
    GOOGLE_TOKEN_URI,
    MAX_HOSTS_PER_FIELD,
    MODE_ENV,
    REFUSED_CREDENTIAL_FORMAT,
    REFUSED_CREDENTIAL_TYPE,
    REFUSED_DNS_FAILURE,
    REFUSED_DNS_TIMEOUT,
    REFUSED_HOST_FRAGMENT,
    REFUSED_LINK_LOCAL_OR_METADATA,
    REFUSED_NONEXISTENT,
    REFUSED_ORACLE_ALIAS,
    REFUSED_SERVER_PATH,
    REFUSED_TOO_MANY_HOSTS,
    REFUSED_UNIX_SOCKET,
    REFUSED_UNSUPPORTED_TRANSPORT,
    DestinationKind,
    DestinationRefusedError,
    EmptyMeans,
    Mode,
    ServerPath,
    current_mode,
    find_refusals,
    guard_destinations,
    pin_google_token_uri,
)
from unstract.core.network.ssrf import (
    REFUSED_EMPTY_HOST,
    REFUSED_INTERNAL_LITERAL,
    REFUSED_NON_PUBLIC,
    REFUSED_PARSER_DISAGREEMENT,
    REFUSED_UNPARSEABLE,
)

K = DestinationKind

_FAKE_DNS = {
    "api.example.com": {"93.184.216.34"},
    "db.example.com": {"93.184.216.35"},
    "admin": {"93.184.216.36"},
    "internal.corp": {"10.0.0.5"},
    "rebind.test": {"93.184.216.34", "127.0.0.1"},
    "v6.example.com": {"2606:4700:4700::1111"},
    "ula.test": {"fd00::5"},
    "mapped.test": {"::ffff:10.0.0.5"},
    "nat64.test": {"64:ff9b::a00:5"},
    "doc6.test": {"2001:db8::1"},
    "platform-db.internal": {"10.20.0.3"},
    "unstract-platform-minio": {"10.30.0.9"},
    "ollama": {"172.18.0.4"},
    "linklocal.test": {"169.254.169.254"},
    "mixed.test": {"93.184.216.34", "169.254.10.1"},
    "linklocal6.test": {"fe80::1%eth0"},
    "host.containers.internal": {"169.254.1.2"},
    "metadata100.test": {"100.100.100.200"},
}


@pytest.fixture(autouse=True)
def stub_dns(monkeypatch):
    calls = []

    def fake_getaddrinfo(host, *_args, **_kwargs):
        calls.append(host)
        if host == "servfail.example":
            raise socket.gaierror(socket.EAI_AGAIN, "Temporary failure")
        if host not in _FAKE_DNS:
            raise socket.gaierror(socket.EAI_NONAME, f"unresolvable in test: {host}")
        return [(None, None, None, "", (addr, 0)) for addr in _FAKE_DNS[host]]

    monkeypatch.setattr("unstract.core.network.ssrf.socket.getaddrinfo", fake_getaddrinfo)
    destination._dns_cache.clear()
    destination._dns_inflight.clear()
    destination._dns_inflight_by_tenant.clear()
    yield calls
    # Slow-DNS tests leave lookup threads running; let them finish before the
    # next test so they cannot write into its cache.
    for pending in list(destination._dns_inflight.values()):
        pending.done.wait(2)
    destination._dns_cache.clear()
    destination._dns_inflight.clear()
    destination._dns_inflight_by_tenant.clear()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for env in (MODE_ENV, ALLOWED_HOSTS_ENV, *destination.PLATFORM_CONFIG_ENVS):
        monkeypatch.delenv(env, raising=False)


def reasons(settings, declarations):
    return [(r.field, r.reason) for r in find_refusals(settings, declarations)]


# --------------------------------------------------------------------------- #
# URL
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "url",
    [
        "https://api.example.com/v1",
        "http://api.example.com:8080",
        # DSN-style credentials are legitimate on adapter URLs.
        "https://user:secret@api.example.com/v1",
        # Any scheme: Milvus tcp://, MinIO s3://.
        "tcp://db.example.com:19530",
        "s3://api.example.com",
        # No scheme: read as host[:port].
        "api.example.com:6333",
    ],
)
def test_url_allowed(url):
    assert reasons({"url": url}, {"url": K.URL}) == []


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("http://10.0.0.5/v1", REFUSED_NON_PUBLIC),
        ("http://169.254.169.254/computeMetadata/v1/", REFUSED_NON_PUBLIC),
        ("http://internal.corp:11434", REFUSED_NON_PUBLIC),
        ("http://rebind.test", REFUSED_NON_PUBLIC),
        ("http://localhost:11434", REFUSED_INTERNAL_LITERAL),
        ("http://api.localhost", REFUSED_INTERNAL_LITERAL),
        ("localhost:6333", REFUSED_INTERNAL_LITERAL),
        ("http://[::1]:8000", REFUSED_NON_PUBLIC),
        ("http://2130706433/", REFUSED_NON_PUBLIC),
        ("file:///etc/passwd", REFUSED_EMPTY_HOST),
        # urlparse and urllib3 disagree on the host: refuse rather than guess.
        (r"https://127.0.0.1:6666\@1.1.1.1", REFUSED_PARSER_DISAGREEMENT),
    ],
)
def test_url_refused(url, reason):
    assert reasons({"api_base": url}, {"api_base": K.URL}) == [("api_base", reason)]


# --------------------------------------------------------------------------- #
# HOST
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "host",
    [
        "db.example.com",
        "db.example.com:5432",
        "93.184.216.35",
        # Not MSSQL: "admin" is a host name here, 3306 its port.
        "admin:3306",
    ],
)
def test_host_allowed(host):
    assert reasons({"host": host}, {"host": K.HOST}) == []


@pytest.mark.parametrize(
    ("host", "reason"),
    [
        ("internal.corp", REFUSED_NON_PUBLIC),
        ("10.0.0.5:5432", REFUSED_NON_PUBLIC),
        ("[::1]:5432", REFUSED_NON_PUBLIC),
        ("localhost", REFUSED_INTERNAL_LITERAL),
        # A URL pasted into a host field is judged by its host.
        ("postgres://internal.corp:5432", REFUSED_NON_PUBLIC),
    ],
)
def test_host_refused(host, reason):
    assert reasons({"server": host}, {"server": K.HOST}) == [("server", reason)]


# --------------------------------------------------------------------------- #
# PG_DSN
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "dsn",
    [
        "postgresql://u:p@db.example.com:5432/app?sslmode=require",
        "postgres://u:p@db.example.com:5432,api.example.com:5433/app",
        "host=db.example.com port=5432 dbname=app user=u password='a b'",
    ],
)
def test_pg_dsn_allowed(dsn):
    assert reasons({"connection_url": dsn}, {"connection_url": K.PG_DSN}) == []


@pytest.mark.parametrize(
    ("dsn", "reason"),
    [
        ("postgresql://u:p@10.1.2.3:5432/db", REFUSED_NON_PUBLIC),
        # One bad host among several is enough.
        ("postgres://u:p@db.example.com:5432,internal.corp:5433/app", REFUSED_NON_PUBLIC),
        # The query string can name the host too.
        ("postgresql://u:p@db.example.com/app?host=internal.corp", REFUSED_NON_PUBLIC),
        # hostaddr is what libpq dials when it is set.
        ("host=db.example.com hostaddr=10.0.0.5 dbname=app", REFUSED_NON_PUBLIC),
        ("host=/var/run/postgresql dbname=app", REFUSED_UNIX_SOCKET),
        ("postgresql://%2Fvar%2Frun%2Fpostgresql/app", REFUSED_UNIX_SOCKET),
        # No host at all: libpq uses the local socket.
        ("dbname=app user=u", REFUSED_EMPTY_HOST),
        ("postgresql://u@/app", REFUSED_EMPTY_HOST),
    ],
)
def test_pg_dsn_refused(dsn, reason):
    assert reasons({"connection_url": dsn}, {"connection_url": K.PG_DSN}) == [
        ("connection_url", reason)
    ]


# --------------------------------------------------------------------------- #
# ORACLE_DSN
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "dsn",
    [
        "db.example.com:1521/ORCL",
        "tcps://db.example.com:1522/svc?ssl_server_dn_match=true",
        "(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST=db.example.com)(PORT=1521))"
        "(CONNECT_DATA=(SERVICE_NAME=x)))",
    ],
)
def test_oracle_dsn_allowed(dsn):
    assert reasons({"dsn": dsn}, {"dsn": K.ORACLE_DSN}) == []


@pytest.mark.parametrize(
    ("dsn", "reason"),
    [
        ("192.168.1.4:1521/ORCL", REFUSED_NON_PUBLIC),
        (
            "(DESCRIPTION=(ADDRESS_LIST=(ADDRESS=(HOST = db.example.com)(PORT=1521))"
            "(ADDRESS=(HOST=internal.corp)(PORT=1521)))(CONNECT_DATA=(SID=x)))",
            REFUSED_NON_PUBLIC,
        ),
        ("PRODDB", REFUSED_ORACLE_ALIAS),
    ],
)
def test_oracle_dsn_refused(dsn, reason):
    assert reasons({"dsn": dsn}, {"dsn": K.ORACLE_DSN}) == [("dsn", reason)]


# --------------------------------------------------------------------------- #
# HOST_FRAGMENT
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "value",
    [
        "us-east-1",
        "us-central1",
        "global",
        "xy12345.us-east-2.aws",  # legacy Snowflake locator
        "MyOrg-My_Account",  # Snowflake org-account, upper case
        "MYSTORAGEACCOUNT",  # Azure Storage, upper case as saved
    ],
)
def test_host_fragment_allowed(value, stub_dns):
    assert reasons({"account": value}, {"account": K.HOST_FRAGMENT}) == []
    assert stub_dns == []  # syntax only, never resolved


@pytest.mark.parametrize(
    "value",
    [
        "evil.com/x",
        "a@evil.com",
        "evil.com:443",
        "a..b",
        ".a",
        "a.",
        "x#",
        "a b",
        "a" * 254,
    ],
)
def test_host_fragment_refused(value):
    assert reasons({"region_name": value}, {"region_name": K.HOST_FRAGMENT}) == [
        ("region_name", REFUSED_HOST_FRAGMENT)
    ]


# --------------------------------------------------------------------------- #
# Fields not judged
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "creds",
    [
        {"type": "external_account", "credential_source": {"url": "http://10.0.0.5"}},
        {"type": "impersonated_service_account"},
        {"type": "authorized_user", "refresh_token": "x"},
    ],
)
def test_gcp_credentials_other_than_a_service_account_key_are_refused(creds):
    for value in (json.dumps(creds), creds):
        assert reasons(
            {"json_credentials": value}, {"json_credentials": K.GCP_CREDENTIALS}
        ) == [("json_credentials", REFUSED_CREDENTIAL_TYPE)]


@pytest.mark.parametrize(
    "value",
    [
        # Not judged: pin_google_token_uri replaces it where the key is used.
        json.dumps({"type": "service_account", "token_uri": "http://10.0.0.5"}),
        {"type": "service_account"},
        "",
        "   ",
    ],
)
def test_service_account_keys_and_empty_values_are_not_refused(value):
    assert (
        reasons({"json_credentials": value}, {"json_credentials": K.GCP_CREDENTIALS})
        == []
    )


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        # LiteLLM opens a string that is not JSON as a file path.
        ("/var/secrets/google/key.json", REFUSED_CREDENTIAL_FORMAT),
        ("not json", REFUSED_CREDENTIAL_FORMAT),
        ('["service_account"]', REFUSED_CREDENTIAL_FORMAT),
        ("42", REFUSED_CREDENTIAL_FORMAT),
        (["service_account"], REFUSED_CREDENTIAL_FORMAT),
        # LiteLLM treats a key with no type as a service account.
        (json.dumps({"client_email": "x"}), REFUSED_CREDENTIAL_TYPE),
        # An unhashable type is refused, not raised as a TypeError.
        (json.dumps({"type": ["service_account"]}), REFUSED_CREDENTIAL_TYPE),
        ({"type": {"a": 1}}, REFUSED_CREDENTIAL_TYPE),
    ],
)
def test_credentials_that_are_not_a_typed_key_are_refused(value, reason):
    assert reasons(
        {"json_credentials": value}, {"json_credentials": K.GCP_CREDENTIALS}
    ) == [("json_credentials", reason)]


def test_a_credentials_path_says_to_use_a_key(monkeypatch):
    monkeypatch.setenv(MODE_ENV, "enforce")
    with pytest.raises(DestinationRefusedError) as exc:
        guard_destinations({"c": "/k.json"}, {"c": K.GCP_CREDENTIALS}, subject="s")
    assert "service account key" in str(exc.value)


def test_a_refused_credential_type_says_so(monkeypatch):
    monkeypatch.setenv(MODE_ENV, "enforce")
    creds = json.dumps({"type": "external_account"})
    with pytest.raises(DestinationRefusedError) as exc:
        guard_destinations({"c": creds}, {"c": K.GCP_CREDENTIALS}, subject="s")
    assert "service account key" in str(exc.value)


@pytest.mark.parametrize("value", [None, "", "   ", False])
def test_unset_values_are_skipped(value):
    assert reasons({"url": value}, {"url": K.URL}) == []


def test_true_where_a_destination_belongs_is_refused():
    assert reasons({"url": True}, {"url": K.URL}) == [("url", REFUSED_UNPARSEABLE)]


def test_false_is_judged_as_the_declared_default():
    # PyMySQL reads host=False as unset and connects to localhost.
    declarations = {"host": EmptyMeans(K.HOST, "localhost")}
    assert reasons({"host": False}, declarations) == [("host", REFUSED_INTERNAL_LITERAL)]


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        # 167772165 is 10.0.0.5 once a driver formats it into a string.
        (167772165, REFUSED_NON_PUBLIC),
        (["10.0.0.5"], REFUSED_UNPARSEABLE),
        ({"url": "http://10.0.0.5"}, REFUSED_UNPARSEABLE),
    ],
)
def test_non_string_destinations_are_judged_not_skipped(value, reason):
    assert reasons({"host": value}, {"host": K.HOST}) == [("host", reason)]


def test_undeclared_fields_are_not_judged():
    assert reasons({"url": "http://10.0.0.5", "x": "http://10.0.0.5"}, {"x": K.URL}) == [
        ("x", REFUSED_NON_PUBLIC)
    ]


# --------------------------------------------------------------------------- #
# Allowlist and platform-provided destinations
# --------------------------------------------------------------------------- #


def test_allowlisted_host_is_exempt_and_not_resolved(monkeypatch, stub_dns):
    monkeypatch.setenv(
        ALLOWED_HOSTS_ENV, " Unstract-Platform-MinIO , unstract-unstructured-io"
    )
    settings = {"endpoint_url": "http://unstract-platform-minio:9000"}
    assert reasons(settings, {"endpoint_url": K.URL}) == []
    assert stub_dns == []


def test_allowlist_is_exact_not_suffix(monkeypatch):
    monkeypatch.setenv(ALLOWED_HOSTS_ENV, "corp")
    assert reasons({"url": "http://internal.corp"}, {"url": K.URL}) == [
        ("url", REFUSED_NON_PUBLIC)
    ]


def _platform_vdb(monkeypatch, port=5432):
    monkeypatch.setenv(
        "FRICTION_LESS_VECTOR_DB_CONF",
        json.dumps(
            {
                "adapter_id": "postgres|70ab6cc2-e86a-4e5a-896f-498a95022d34",
                "adapter_metadata": {"host": "platform-db.internal", "port": port},
            }
        ),
    )


def test_platform_provided_destination_is_trusted(monkeypatch):
    _platform_vdb(monkeypatch)
    settings = {"host": "platform-db.internal", "port": "5432"}
    assert reasons(settings, {"host": K.HOST}) == []


def test_platform_destination_on_another_port_is_not_trusted(monkeypatch):
    _platform_vdb(monkeypatch)
    settings = {"host": "platform-db.internal", "port": "6379"}
    assert reasons(settings, {"host": K.HOST}) == [("host", REFUSED_NON_PUBLIC)]


def test_platform_url_config_is_trusted(monkeypatch):
    monkeypatch.setenv(
        "PUBLIC_X2TEXT_CONFIG",
        json.dumps({"adapter_metadata": {"url": "http://platform-db.internal:3000/api"}}),
    )
    assert reasons({"url": "http://platform-db.internal:3000/x"}, {"url": K.URL}) == []


def test_invalid_platform_config_trusts_nothing(monkeypatch):
    monkeypatch.setenv("PUBLIC_LLM_CONFIG", "{not json")
    assert reasons({"url": "http://10.0.0.5"}, {"url": K.URL}) == [
        ("url", REFUSED_NON_PUBLIC)
    ]


# --------------------------------------------------------------------------- #
# Modes
# --------------------------------------------------------------------------- #

PRIVATE = {"api_base": "http://10.0.0.5/v1"}
DECL = {"api_base": K.URL}


@pytest.mark.parametrize(
    ("raw", "mode"),
    [
        (None, Mode.OFF),
        ("", Mode.OFF),
        ("OFF", Mode.OFF),
        (" report ", Mode.REPORT),
        ("enforce", Mode.ENFORCE),
        ("enforced", Mode.REPORT),
    ],
)
def test_mode_parsing(monkeypatch, raw, mode):
    if raw is not None:
        monkeypatch.setenv(MODE_ENV, raw)
    assert current_mode() is mode


def test_report_logs_and_does_not_raise(monkeypatch, caplog):
    monkeypatch.setenv(MODE_ENV, "report")
    with caplog.at_level(logging.WARNING):
        guard_destinations(
            PRIVATE, DECL, subject="adapter openai|1", context={"org": "o1"}
        )
    assert "would refuse" in caplog.text
    assert "field=api_base" in caplog.text and "org=o1" in caplog.text
    assert "/v1" not in caplog.text  # never the URL, only its host


def test_enforce_raises_a_fixed_message(monkeypatch):
    monkeypatch.setenv(MODE_ENV, "enforce")
    with pytest.raises(DestinationRefusedError) as exc:
        guard_destinations(PRIVATE, DECL, subject="adapter openai|1")
    message = str(exc.value)
    assert "api_base" in message
    assert "10.0.0.5" not in message and "non-public" not in message
    assert exc.value.refusals[0].reason == REFUSED_NON_PUBLIC


def test_enforce_passes_a_clean_config(monkeypatch):
    monkeypatch.setenv(MODE_ENV, "enforce")
    guard_destinations({"api_base": "https://api.example.com"}, DECL, subject="adapter x")


# --------------------------------------------------------------------------- #
# DNS bounds
# --------------------------------------------------------------------------- #


def test_lookup_is_cached(monkeypatch, stub_dns):
    monkeypatch.setenv(MODE_ENV, "report")
    for _ in range(3):
        guard_destinations(
            {"url": "https://api.example.com"}, {"url": K.URL}, subject="s"
        )
    assert stub_dns.count("api.example.com") == 1


def _slow_dns(monkeypatch, delay=0.5):
    monkeypatch.setattr(destination, "DNS_TIMEOUT_SECONDS", 0.05)
    calls = []

    def slow(host):
        calls.append(host)
        time.sleep(delay)
        return ("10.0.0.5",)

    monkeypatch.setattr(destination, "_resolve_name", slow)
    return calls


def test_slow_lookup_is_refused_not_waved_through(monkeypatch):
    # A resolver the tenant can slow down must not be a way to skip the check.
    _slow_dns(monkeypatch)
    assert reasons({"url": "http://slow.example"}, {"url": K.URL}) == [
        ("url", REFUSED_DNS_TIMEOUT)
    ]


def test_literals_never_wait_on_dns(monkeypatch):
    calls = _slow_dns(monkeypatch)
    assert reasons({"url": "http://169.254.169.254/"}, {"url": K.URL}) == [
        ("url", REFUSED_NON_PUBLIC)
    ]
    assert calls == []


def test_concurrent_lookups_for_one_host_share_one_query(monkeypatch):
    calls = _slow_dns(monkeypatch, delay=0.2)
    monkeypatch.setattr(destination, "DNS_TIMEOUT_SECONDS", 1.0)
    threads = [
        threading.Thread(target=destination._lookup, args=("shared.example", 1.0, "t"))
        for _ in range(5)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert calls == ["shared.example"]


def test_lookups_past_the_in_flight_cap_are_refused(monkeypatch):
    _slow_dns(monkeypatch)
    monkeypatch.setattr(destination, "_DNS_MAX_INFLIGHT", 2)
    for name in ("a.example", "b.example"):
        destination._lookup(name, 0.05, "")  # both time out and stay in flight
    assert reasons({"url": "http://api.example.com"}, {"url": K.URL}) == [
        ("url", REFUSED_DNS_TIMEOUT)
    ]


def test_a_waiter_with_a_short_budget_does_not_cache_a_timeout(monkeypatch):
    # Its few milliseconds say nothing about the name; caching them would turn
    # every other tenant away at once until the real answer came in.
    _slow_dns(monkeypatch, delay=0.2)
    monkeypatch.setattr(destination, "DNS_TIMEOUT_SECONDS", 1.0)
    assert destination._lookup("short.example", 0.01, "a") == REFUSED_DNS_TIMEOUT
    assert ("a", "short.example") not in destination._dns_cache
    assert destination._lookup("short.example", 1.0, "b") == ("10.0.0.5",)


def test_a_lookup_past_its_own_timeout_is_cached_as_one(monkeypatch):
    _slow_dns(monkeypatch)
    assert destination._lookup("slow.example", 0.05, "a") == REFUSED_DNS_TIMEOUT
    assert destination._dns_cache[("a", "slow.example")][1] == REFUSED_DNS_TIMEOUT


def test_an_exhausted_check_budget_refuses_without_a_lookup(monkeypatch, stub_dns):
    monkeypatch.setattr(destination, "DNS_CHECK_BUDGET_SECONDS", -1.0)
    assert reasons({"url": "http://api.example.com"}, {"url": K.URL}) == [
        ("url", REFUSED_DNS_TIMEOUT)
    ]
    assert stub_dns == []


def test_one_tenant_filling_its_dns_slots_does_not_block_another(monkeypatch, stub_dns):
    _slow_dns(monkeypatch)
    monkeypatch.setattr(destination, "_DNS_MAX_INFLIGHT_PER_TENANT", 2)
    for name in ("a.example", "b.example"):
        destination._lookup(name, 0.05, "noisy-org")
    # The noisy tenant is turned away without a lookup...
    noisy = find_refusals({"url": "http://c.example"}, {"url": K.URL}, tenant="noisy-org")
    assert [r.reason for r in noisy] == [REFUSED_DNS_TIMEOUT]
    assert "c.example" not in destination._dns_inflight
    # ...while another tenant still gets a lookup of its own.
    find_refusals({"url": "http://d.example"}, {"url": K.URL}, tenant="other-org")
    assert "d.example" in destination._dns_inflight


def test_one_check_waits_on_dns_for_a_bounded_total(monkeypatch):
    # Every lookup answers a public address well inside its own timeout, so
    # only the shared budget can stop the check: 20 x 0.05s is 1s without it.
    def slow_but_public(host):
        time.sleep(0.05)
        return ("93.184.216.34",)

    monkeypatch.setattr(destination, "_resolve_name", slow_but_public)
    monkeypatch.setattr(destination, "DNS_TIMEOUT_SECONDS", 0.5)
    monkeypatch.setattr(destination, "DNS_CHECK_BUDGET_SECONDS", 0.2)
    hosts = ",".join(f"h{i}.example:5432" for i in range(20))
    started = time.monotonic()
    refusals = find_refusals(
        {"connection_url": f"postgres://u@{hosts}/db"}, {"connection_url": K.PG_DSN}
    )
    elapsed = time.monotonic() - started
    assert [r.reason for r in refusals] == [REFUSED_DNS_TIMEOUT]
    assert elapsed < 0.6  # the budget, not 20 lookups


@pytest.mark.parametrize("error", [RuntimeError, MemoryError])
def test_a_thread_that_cannot_start_frees_its_slot(monkeypatch, error):
    def cannot_start(self):
        raise error("can't start new thread")

    # Scoped: undoing the whole monkeypatch would also undo the DNS stub.
    with monkeypatch.context() as patch:
        patch.setattr(threading.Thread, "start", cannot_start)
        assert destination._lookup("a.example", 0.05, "org") == REFUSED_DNS_FAILURE
    assert destination._dns_inflight == {}
    assert destination._dns_inflight_by_tenant == {}
    # Once threads can start again, lookups run normally.
    assert destination._lookup("db.example.com", 1.0, "org") == ("93.184.216.35",)


# --------------------------------------------------------------------------- #
# libpq escapes, local Oracle transports, platform trust and DNS state
# --------------------------------------------------------------------------- #


def test_pg_keyvalue_backslash_escapes_like_libpq():
    # libpq reads one host (10.0.0.5) and password "a host=db.example.com".
    dsn = "host=10.0.0.5 password=a\\ host=db.example.com dbname=x"
    assert reasons({"connection_url": dsn}, {"connection_url": K.PG_DSN}) == [
        ("connection_url", REFUSED_NON_PUBLIC)
    ]


@pytest.mark.parametrize("dsn", ["host=db.example.com password='open", "=x", "host"])
def test_pg_keyvalue_syntax_errors_are_refused(dsn):
    assert reasons({"connection_url": dsn}, {"connection_url": K.PG_DSN}) == [
        ("connection_url", REFUSED_UNPARSEABLE)
    ]


def test_a_nul_in_a_host_is_refused_not_raised(monkeypatch):
    monkeypatch.setenv(MODE_ENV, "enforce")
    with pytest.raises(DestinationRefusedError):
        guard_destinations({"host": "db\x00.example.com"}, {"host": K.HOST}, subject="s")


def test_oracle_local_transports_are_refused():
    dsn = (
        "(DESCRIPTION=(ADDRESS_LIST=(ADDRESS=(PROTOCOL=IPC)(KEY=EXTPROC1))"
        "(ADDRESS=(PROTOCOL=TCP)(HOST=db.example.com)(PORT=1521)))"
        "(CONNECT_DATA=(SID=x)))"
    )
    assert reasons({"dsn": dsn}, {"dsn": K.ORACLE_DSN}) == [
        ("dsn", REFUSED_UNSUPPORTED_TRANSPORT)
    ]


@pytest.mark.parametrize("key", ["HOST", "HTTPS_PROXY", "PROTOCOL"])
def test_a_long_unclosed_oracle_descriptor_is_parsed_in_linear_time(key):
    # Whitespace matched on both sides of a lazy capture made this take
    # seconds per thousand characters, on a value any tenant can save.
    dsn = f"(DESCRIPTION=(ADDRESS=({key}=" + " " * 100_000 + "x"
    start = time.monotonic()
    reasons({"dsn": dsn}, {"dsn": K.ORACLE_DSN})
    assert time.monotonic() - start < 1


@pytest.mark.parametrize(
    "dsn",
    [
        "(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST=\t10.0.0.5\n)(PORT=1521)))",
        "(DESCRIPTION=(ADDRESS=(PROTOCOL= ' tcp ' )(HOST = '10.0.0.5' )))",
    ],
)
def test_oracle_descriptor_values_are_trimmed_of_whitespace_and_quotes(dsn):
    assert reasons({"dsn": dsn}, {"dsn": K.ORACLE_DSN}) == [("dsn", REFUSED_NON_PUBLIC)]


@pytest.mark.parametrize("url", ["mongodb+srv://cluster.example.com/db", "X+SRV://h/x"])
def test_dns_discovery_schemes_are_refused(url):
    assert reasons({"uri": url}, {"uri": K.URL}) == [
        ("uri", REFUSED_UNSUPPORTED_TRANSPORT)
    ]


def test_platform_url_without_a_scheme_is_trusted_with_its_port(monkeypatch):
    monkeypatch.setenv(
        "PUBLIC_VECTOR_DB_CONFIG",
        json.dumps({"adapter_metadata": {"url": "platform-db.internal:6333"}}),
    )
    assert reasons({"url": "platform-db.internal:6333"}, {"url": K.URL}) == []
    assert reasons({"url": "platform-db.internal:6334"}, {"url": K.URL}) == [
        ("url", REFUSED_NON_PUBLIC)
    ]


def test_platform_config_non_destination_fields_are_not_trusted(monkeypatch):
    monkeypatch.setenv(
        "PUBLIC_LLM_CONFIG",
        json.dumps({"adapter_metadata": {"model": "internal.corp:443"}}),
    )
    assert reasons({"url": "https://internal.corp"}, {"url": K.URL}) == [
        ("url", REFUSED_NON_PUBLIC)
    ]


def test_fork_resets_dns_state():
    destination._dns_cache["x"] = (time.monotonic() + 60, ("1.1.1.1",))
    destination._dns_inflight["y"] = destination._Pending("")
    destination._reset_after_fork()
    assert destination._dns_cache == {} and destination._dns_inflight == {}


def test_a_name_with_no_addresses_is_refused_and_cached_briefly(stub_dns):
    # A tenant's zone could answer NXDOMAIN to the guard and an internal
    # address to the driver, and there would be no checked address to pin to.
    for _ in range(2):
        assert reasons({"url": "http://nope.example"}, {"url": K.URL}) == [
            ("url", REFUSED_NONEXISTENT)
        ]
    assert stub_dns.count("nope.example") == 1


def test_a_name_with_no_addresses_says_so(monkeypatch):
    monkeypatch.setenv(MODE_ENV, "enforce")
    with pytest.raises(DestinationRefusedError) as exc:
        guard_destinations({"u": "http://nope.example"}, {"u": K.URL}, subject="s")
    assert "could not be found" in str(exc.value) and not exc.value.retryable


def test_one_tenants_failed_lookup_is_not_served_to_another(monkeypatch, stub_dns):
    destination._lookup("servfail.example", 1.0, "a")
    destination._lookup("servfail.example", 1.0, "a")
    assert stub_dns.count("servfail.example") == 2  # one call and its retry
    destination._lookup("servfail.example", 1.0, "b")
    assert stub_dns.count("servfail.example") == 4


def test_addresses_are_shared_across_tenants(stub_dns):
    destination._lookup("db.example.com", 1.0, "a")
    destination._lookup("db.example.com", 1.0, "b")
    assert stub_dns.count("db.example.com") == 1


def test_a_brief_resolver_error_is_retried_once(monkeypatch):
    answers = iter([socket.gaierror(socket.EAI_AGAIN, "x"), None])

    def flaky(host, *_a, **_k):
        error = next(answers)
        if error:
            raise error
        return [(None, None, None, "", ("93.184.216.34", 0))]

    monkeypatch.setattr("unstract.core.network.ssrf.socket.getaddrinfo", flaky)
    assert reasons({"u": "http://flaky.example"}, {"u": K.URL}) == []


def test_a_slow_resolver_error_is_not_retried(monkeypatch):
    # A slow failure is the OS resolver's own timeout; retrying it would hold
    # the lookup slot that long again after the caller has given up.
    calls = []

    def stalls(host, *_a, **_k):
        calls.append(host)
        time.sleep(0.05)
        raise socket.gaierror(socket.EAI_AGAIN, "x")

    monkeypatch.setattr("unstract.core.network.ssrf.socket.getaddrinfo", stalls)
    monkeypatch.setattr(destination, "_DNS_RETRY_WITHIN_SECONDS", 0.01)
    assert destination._lookup("stall.example", 1.0, "") == REFUSED_DNS_FAILURE
    assert calls == ["stall.example"]


def test_a_failed_lookup_is_cached_for_the_short_ttl():
    destination._cache("servfail.example", "a", REFUSED_DNS_FAILURE)
    expiry, _ = destination._dns_cache[("a", "servfail.example")]
    remaining = expiry - time.monotonic()
    assert destination.DNS_FAILURE_TTL_SECONDS - 1 < remaining
    assert remaining <= destination.DNS_FAILURE_TTL_SECONDS


def test_lookup_answers_keep_the_resolver_order(monkeypatch):
    def ordered(host, *_a, **_k):
        return [
            (None, None, None, "", (a, 0))
            for a in ("93.184.216.36", "93.184.216.34", "93.184.216.36")
        ]

    monkeypatch.setattr("unstract.core.network.ssrf.socket.getaddrinfo", ordered)
    assert destination._lookup("o.example", 1.0, "") == (
        "93.184.216.36",
        "93.184.216.34",
    )


def test_invalid_mode_is_logged_once(monkeypatch, caplog):
    monkeypatch.setenv(MODE_ENV, "enforced-typo")
    destination._warned_modes.discard("enforced-typo")
    with caplog.at_level(logging.ERROR):
        for _ in range(3):
            current_mode()
    assert caplog.text.count("enforced-typo") == 1


# --------------------------------------------------------------------------- #
# Parser confusions: each one is a string the driver reads differently from a
# naive parser, so the guard must read it the driver's way or refuse it.
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "dsn",
    [
        # libpq ends the user part at the FIRST @, urlparse at the last.
        "postgresql://u@10.0.0.5:5432,x@db.example.com/db",
        # libpq does not treat # as a fragment.
        "postgresql://db.example.com#@10.0.0.5/db",
        # A port list in the query string replaces the URL's.
        "postgresql://u@internal.corp/db?port=5432",
    ],
)
def test_pg_url_is_parsed_the_way_libpq_parses_it(dsn):
    assert reasons({"connection_url": dsn}, {"connection_url": K.PG_DSN}) == [
        ("connection_url", REFUSED_NON_PUBLIC)
    ]


def test_pg_encoded_colon_is_part_of_the_host_not_a_port():
    # Decoded before splitting, this would read as host "http"; libpq splits
    # first, so the host is "http://[" and cannot be judged.
    dsn = "postgresql://u@http%3A%2F%2F%5B/db"
    assert reasons({"connection_url": dsn}, {"connection_url": K.PG_DSN}) == [
        ("connection_url", REFUSED_UNPARSEABLE)
    ]


@pytest.mark.parametrize(
    "dsn",
    [
        "db.example.com;10.0.0.5:1521/svc",
        "db.example.com:1521;10.0.0.5:1521/svc",
        '(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST="10.0.0.5")(PORT=1521)))',
        "(DESCRIPTION=(ADDRESS=(PROTOCOL=TCPS)(HTTPS_PROXY=10.0.0.5)"
        "(HTTPS_PROXY_PORT=3128)(HOST=db.example.com)(PORT=1522))"
        "(CONNECT_DATA=(SERVICE_NAME=x)))",
    ],
)
def test_oracle_address_lists_quotes_and_proxies(dsn):
    assert reasons({"dsn": dsn}, {"dsn": K.ORACLE_DSN}) == [("dsn", REFUSED_NON_PUBLIC)]


@pytest.mark.parametrize(
    "dsn",
    [
        "//db.example.com:1521/ORCL",
        "db.example.com/ORCL",
        "scott/tiger@db.example.com:1521/orcl",
        "u/p@(DESCRIPTION=(ADDRESS=(HOST=db.example.com)(PORT=1521)))",
    ],
)
def test_oracle_documented_forms_are_accepted(dsn):
    assert reasons({"dsn": dsn}, {"dsn": K.ORACLE_DSN}) == []


@pytest.mark.parametrize(
    ("dsn", "reason"),
    [
        # Credentials in front of the address must not hide it.
        ("scott/tiger@10.0.0.5:1521/orcl", REFUSED_NON_PUBLIC),
        ("u/p@(DESCRIPTION=(ADDRESS=(HOST=10.0.0.5)(PORT=1521)))", REFUSED_NON_PUBLIC),
        ("a@b@db.example.com:1521/x", REFUSED_UNPARSEABLE),
        # Easy Connect Plus proxy parameter.
        (
            "tcps://db.example.com:1522/svc?https_proxy=10.0.0.5&https_proxy_port=3128",
            REFUSED_NON_PUBLIC,
        ),
        # The connector always passes config_dir, so a dotted bare name can be
        # a tnsnames alias as well as a host.
        ("PRODDB.WORLD", REFUSED_ORACLE_ALIAS),
        ("db.example.com", REFUSED_ORACLE_ALIAS),
    ],
)
def test_oracle_credentials_proxies_and_aliases(dsn, reason):
    assert reasons({"dsn": dsn}, {"dsn": K.ORACLE_DSN}) == [("dsn", reason)]


def test_pg_question_mark_does_not_end_the_user_part():
    # libpq scans to the first @ or / for the user; ? does not stop it.
    dsn = "postgresql://db.example.com?@10.0.0.5/db"
    assert reasons({"connection_url": dsn}, {"connection_url": K.PG_DSN}) == [
        ("connection_url", REFUSED_NON_PUBLIC)
    ]


@pytest.mark.parametrize(
    ("server", "reason"),
    [
        ("np:\\\\10.0.0.5\\pipe\\sql\\query", REFUSED_UNSUPPORTED_TRANSPORT),
        ("lpc:localhost", REFUSED_UNSUPPORTED_TRANSPORT),
        ("admin:internal.corp", REFUSED_NON_PUBLIC),
        ("db.example.com;10.0.0.5", REFUSED_UNPARSEABLE),
    ],
)
def test_mssql_forms_the_guard_cannot_vouch_for(server, reason):
    assert reasons({"server": server}, {"server": K.MSSQL_SERVER}) == [("server", reason)]


@pytest.mark.parametrize(
    "server", ["tcp:db.example.com,1433", "db.example.com\\SQLEXPRESS", "db.example.com"]
)
def test_mssql_server_allowed(server):
    assert reasons({"server": server}, {"server": K.MSSQL_SERVER}) == []


@pytest.mark.parametrize(
    "server", ["tcp:internal.corp,1433", "internal.corp\\SQLEXPRESS", "10.0.0.5,1433"]
)
def test_mssql_server_refused(server):
    assert reasons({"server": server}, {"server": K.MSSQL_SERVER}) == [
        ("server", REFUSED_NON_PUBLIC)
    ]


# --------------------------------------------------------------------------- #
# Platform trust is exact
# --------------------------------------------------------------------------- #


def test_platform_trust_does_not_extend_to_other_ports_in_a_host_list(monkeypatch):
    _platform_vdb(monkeypatch)
    dsn = "postgres://u:p@platform-db.internal:6379,platform-db.internal:5432/x"
    assert reasons({"connection_url": dsn}, {"connection_url": K.PG_DSN}) == [
        ("connection_url", REFUSED_NON_PUBLIC)
    ]


def test_platform_trust_needs_a_port_match_not_a_missing_port(monkeypatch):
    _platform_vdb(monkeypatch)
    descriptor = "(DESCRIPTION=(ADDRESS=(HOST=platform-db.internal)(PORT=6379)))"
    assert reasons({"dsn": descriptor}, {"dsn": K.ORACLE_DSN}) == [
        ("dsn", REFUSED_NON_PUBLIC)
    ]


def test_platform_url_trust_uses_the_scheme_default_port(monkeypatch):
    monkeypatch.setenv(
        "PUBLIC_X2TEXT_CONFIG",
        json.dumps({"adapter_metadata": {"url": "https://platform-db.internal/api"}}),
    )
    assert reasons({"url": "https://platform-db.internal:443/x"}, {"url": K.URL}) == []
    assert reasons({"url": "http://platform-db.internal:8080/x"}, {"url": K.URL}) == [
        ("url", REFUSED_NON_PUBLIC)
    ]


def test_platform_trust_never_matches_a_missing_port(monkeypatch):
    # The platform config names no port; neither does the tenant's descriptor.
    monkeypatch.setenv(
        "PUBLIC_VECTOR_DB_CONFIG",
        json.dumps({"adapter_metadata": {"host": "platform-db.internal"}}),
    )
    descriptor = "(DESCRIPTION=(ADDRESS=(HOST=platform-db.internal)(PORT=6379)))"
    assert reasons({"dsn": descriptor}, {"dsn": K.ORACLE_DSN}) == [
        ("dsn", REFUSED_NON_PUBLIC)
    ]
    assert reasons({"host": "platform-db.internal"}, {"host": K.HOST}) == [
        ("host", REFUSED_NON_PUBLIC)
    ]


def test_report_mode_survives_a_guard_error(monkeypatch, caplog):
    monkeypatch.setenv(MODE_ENV, "report")
    with caplog.at_level(logging.ERROR):
        guard_destinations(PRIVATE, {"api_base": "hostname-typo"}, subject="adapter x")
    assert "blocked nothing" in caplog.text


def test_enforce_mode_does_not_swallow_a_guard_error(monkeypatch):
    monkeypatch.setenv(MODE_ENV, "enforce")
    with pytest.raises(ValueError) as exc:
        guard_destinations(PRIVATE, {"api_base": "hostname-typo"}, subject="adapter x")
    # The guard's own error, not a refusal (which is a ValueError too).
    assert type(exc.value) is ValueError


def test_unreadable_platform_config_does_not_break_the_guard(monkeypatch):
    monkeypatch.setenv(
        "FRICTION_LESS_VECTOR_DB_CONF",
        json.dumps({"adapter_metadata": {"connection_url": "host=/var/run/pg dbname=x"}}),
    )
    monkeypatch.setenv(MODE_ENV, "report")
    guard_destinations(PRIVATE, DECL, subject="adapter x")  # must not raise
    assert reasons(PRIVATE, DECL) == [("api_base", REFUSED_NON_PUBLIC)]


# --------------------------------------------------------------------------- #
# PostgreSQL host lists, failure reporting and the shared DNS bucket
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "dsn",
    [
        # An empty entry in a host list is the default socket directory.
        "host=db.example.com, dbname=app",
        "postgresql://u@db.example.com,/app",
        # An empty host option in the query replaces the URL's hosts.
        "postgresql://u@db.example.com/app?host=",
        "host='' dbname=app",
    ],
)
def test_pg_empty_host_entries_are_the_unix_socket(dsn):
    assert reasons({"connection_url": dsn}, {"connection_url": K.PG_DSN}) == [
        ("connection_url", REFUSED_UNIX_SOCKET)
    ]


def test_pg_query_host_replaces_the_url_hosts():
    dsn = "postgresql://u@10.0.0.5/app?host=db.example.com"
    assert reasons({"connection_url": dsn}, {"connection_url": K.PG_DSN}) == []


def test_pg_hostaddr_fills_an_empty_host_entry():
    dsn = "host=db.example.com, hostaddr=93.184.216.35,93.184.216.34 dbname=x"
    assert reasons({"connection_url": dsn}, {"connection_url": K.PG_DSN}) == []


@pytest.mark.parametrize(
    "dsn",
    [
        "host=nope.example hostaddr=93.184.216.35 sslmode=verify-full",
        "postgresql://u@nope.example/db?hostaddr=93.184.216.35",
    ],
)
def test_pg_hostaddr_is_the_destination_not_the_host_name(dsn):
    # libpq dials hostaddr; host is only matched against the certificate.
    assert reasons({"c": dsn}, {"c": K.PG_DSN}) == []


@pytest.mark.parametrize(
    ("dsn", "reason"),
    [
        ("host=db.example.com hostaddr=10.0.0.5", REFUSED_NON_PUBLIC),
        ("host=db.example.com hostaddr=db.example.com", REFUSED_UNPARSEABLE),
    ],
)
def test_pg_hostaddr_is_checked_and_must_be_numeric(dsn, reason):
    assert reasons({"c": dsn}, {"c": K.PG_DSN}) == [("c", reason)]


def test_pg_mismatched_lists_are_refused():
    dsn = "host=a.example.com,b.example.com port=1,2,3"
    assert reasons({"connection_url": dsn}, {"connection_url": K.PG_DSN}) == [
        ("connection_url", REFUSED_UNPARSEABLE)
    ]


@pytest.mark.parametrize(
    "server", ["db.example.com;Uid=sa;Pwd=S3cret!", "db\nDestination guard refused fake"]
)
def test_an_unparseable_value_is_never_logged(monkeypatch, caplog, server):
    monkeypatch.setenv(MODE_ENV, "report")
    with caplog.at_level(logging.WARNING):
        guard_destinations({"server": server}, {"server": K.MSSQL_SERVER}, subject="s")
    assert "host=- " in caplog.text
    assert "S3cret" not in caplog.text and "fake" not in caplog.text


def test_a_resolver_failure_is_refused_like_a_timeout():
    # SERVFAIL is something a tenant's own name server can answer at will.
    assert reasons({"url": "http://servfail.example"}, {"url": K.URL}) == [
        ("url", REFUSED_DNS_FAILURE)
    ]


def test_a_transient_refusal_tells_the_user_to_retry(monkeypatch):
    monkeypatch.setenv(MODE_ENV, "enforce")
    with pytest.raises(DestinationRefusedError) as exc:
        guard_destinations(
            {"url": "http://servfail.example"}, {"url": K.URL}, subject="s"
        )
    assert exc.value.retryable
    assert "try again" in str(exc.value) and "public address" not in str(exc.value)


def test_a_mix_of_transient_and_real_refusals_is_not_retryable(monkeypatch):
    monkeypatch.setenv(MODE_ENV, "enforce")
    settings = {"url": "http://servfail.example", "api_base": "http://10.0.0.5"}
    with pytest.raises(DestinationRefusedError) as exc:
        guard_destinations(settings, {"url": K.URL, "api_base": K.URL}, subject="s")
    assert not exc.value.retryable


@pytest.mark.parametrize(
    "dsn",
    [
        "ldap://dir.example.com/svc,cn=OracleContext",
        "config-azure://myappconfig?key=/x/",
        "config-file://x.json",
    ],
)
def test_oracle_directory_and_config_provider_dsns_are_refused(dsn):
    assert reasons({"dsn": dsn}, {"dsn": K.ORACLE_DSN}) == [
        ("dsn", REFUSED_UNSUPPORTED_TRANSPORT)
    ]


def test_callers_without_a_tenant_share_a_capped_bucket(monkeypatch):
    _slow_dns(monkeypatch)
    monkeypatch.setattr(destination, "_DNS_MAX_INFLIGHT_PER_TENANT", 1)
    monkeypatch.setattr(destination, "_DNS_MAX_INFLIGHT_UNATTRIBUTED", 2)
    destination._lookup("a.example", 0.05, "")
    destination._lookup("b.example", 0.05, "")
    assert set(destination._dns_inflight) == {"a.example", "b.example"}
    # The bucket is full, so a third unattributed lookup is turned away...
    assert destination._lookup("c.example", 0.05, "") == REFUSED_DNS_TIMEOUT
    assert "c.example" not in destination._dns_inflight
    # ...while a tenant still gets one.
    destination._lookup("d.example", 0.05, "org")
    assert "d.example" in destination._dns_inflight


# --------------------------------------------------------------------------- #
# Resolvers, the DNS cache, messages, ports, proxies, hosts and defaults
# --------------------------------------------------------------------------- #


def test_internal_literals_are_refused_whatever_resolver_is_passed():
    # A test resolver may know nothing of literals; it must not be asked.
    def knows_nothing(_host):
        return set()

    for settings, kind in [
        ({"u": "http://10.0.0.5"}, K.URL),
        ({"u": "10.0.0.5"}, K.HOST),
        ({"u": "host=10.0.0.5"}, K.PG_DSN),
        ({"u": "10.0.0.5,1433"}, K.MSSQL_SERVER),
    ]:
        refusals = find_refusals(settings, {"u": kind}, resolver=knows_nothing)
        assert [r.reason for r in refusals] == [REFUSED_NON_PUBLIC], settings


def test_a_full_dns_cache_evicts_oldest_not_everything(monkeypatch):
    monkeypatch.setattr(destination, "_DNS_CACHE_MAX", 3)
    for name in ("a.example", "b.example", "c.example", "d.example"):
        destination._cache(name, "", ("93.184.216.34",))
    assert list(destination._dns_cache) == ["b.example", "c.example", "d.example"]


def test_expired_entries_are_evicted_before_live_ones(monkeypatch):
    monkeypatch.setattr(destination, "_DNS_CACHE_MAX", 2)
    destination._cache("live.example", "", ("93.184.216.34",))
    destination._dns_cache["stale.example"] = (0.0, ())
    destination._cache("new.example", "", ("93.184.216.34",))
    assert set(destination._dns_cache) == {"live.example", "new.example"}


@pytest.mark.parametrize(
    ("settings", "declarations", "expected"),
    [
        ({"dsn": "PRODDB"}, {"dsn": K.ORACLE_DSN}, "supported form"),
        ({"u": "mongodb+srv://c.example.com"}, {"u": K.URL}, "supported form"),
        (
            {"dsn": "PRODDB", "u": "http://10.0.0.5"},
            {"dsn": K.ORACLE_DSN, "u": K.URL},
            "public address",
        ),
    ],
)
def test_the_message_matches_what_is_wrong(monkeypatch, settings, declarations, expected):
    monkeypatch.setenv(MODE_ENV, "enforce")
    with pytest.raises(DestinationRefusedError) as exc:
        guard_destinations(settings, declarations, subject="s")
    assert expected in str(exc.value)


# --------------------------------------------------------------------------- #
# Text after a host that is not a port
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("settings", "declarations"),
    [
        # libpq reads a host list and connects to 10.0.0.5.
        ({"host": "db.example.com:x,10.0.0.5"}, {"host": K.HOST}),
        # pgvector splices this into its URL, where hostaddr wins.
        ({"host": "db.example.com:5432/db?hostaddr=10.0.0.1&x="}, {"host": K.HOST}),
        ({"host": "[2606:4700:4700::1111]:x"}, {"host": K.HOST}),
        (
            {"server": "tcp:db.example.com,1433;Address=10.0.0.1"},
            {"server": K.MSSQL_SERVER},
        ),
        ({"dsn": "db.example.com:1521/svc?https_proxy_port=x"}, {"dsn": K.ORACLE_DSN}),
        (
            {"connection_url": "host=db.example.com port=5432x"},
            {"connection_url": K.PG_DSN},
        ),
        # A sibling port is spliced into the connection string as it is.
        ({"host": "db.example.com", "port": "5432?hostaddr=10.0.0.1"}, {"host": K.HOST}),
        ({"server": "db.example.com", "port": "1433;x"}, {"server": K.MSSQL_SERVER}),
    ],
)
def test_text_after_a_host_that_is_not_a_port_is_refused(settings, declarations):
    field = next(iter(declarations))
    assert reasons(settings, declarations) == [(field, REFUSED_UNPARSEABLE)]


@pytest.mark.parametrize("port", [5432, "5432", " 5432 ", "", None])
def test_a_valid_or_empty_sibling_port_is_accepted(port):
    assert reasons({"host": "db.example.com", "port": port}, {"host": K.HOST}) == []


def test_a_trusted_platform_host_does_not_carry_trailing_text(monkeypatch):
    _platform_vdb(monkeypatch)
    for host in (
        "platform-db.internal:5432/db?hostaddr=10.0.0.1",
        "platform-db.internal:5432x",
    ):
        assert reasons({"host": host}, {"host": K.HOST}) == [
            ("host", REFUSED_UNPARSEABLE)
        ]


def test_a_query_port_override_is_what_platform_trust_matches(monkeypatch):
    _platform_vdb(monkeypatch)
    trusted = "postgresql://u@platform-db.internal:5432/db"
    assert reasons({"c": trusted}, {"c": K.PG_DSN}) == []
    assert reasons({"c": f"{trusted}?port=6379"}, {"c": K.PG_DSN}) == [
        ("c", REFUSED_NON_PUBLIC)
    ]


def test_the_mssql_comma_port_is_what_platform_trust_matches(monkeypatch):
    _platform_vdb(monkeypatch, port=1433)
    server = "tcp:platform-db.internal,{}"
    assert reasons({"s": server.format(1433)}, {"s": K.MSSQL_SERVER}) == []
    assert reasons({"s": server.format(1434)}, {"s": K.MSSQL_SERVER}) == [
        ("s", REFUSED_NON_PUBLIC)
    ]


# --------------------------------------------------------------------------- #
# Oracle proxies in every spelling python-oracledb accepts
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "dsn",
    [
        "db.example.com:1521/svc?pyo.https_proxy=10.0.0.5&pyo.https_proxy_port=80",
        "db.example.com:1521/svc?PYO.HTTPS_PROXY=10.0.0.5",
        # Two spellings: the driver keeps the last, and each one is checked.
        "db.example.com:1521/svc?https_proxy=api.example.com&pyo.https_proxy=10.0.0.5",
        "db.example.com:1521/svc?pyo.https_proxy=10.0.0.5&https_proxy=api.example.com",
        "db.example.com:1521/svc?https_proxy=10.0.0.5&https_proxy=api.example.com",
    ],
)
def test_oracle_prefixed_proxies_are_checked(dsn):
    assert reasons({"dsn": dsn}, {"dsn": K.ORACLE_DSN}) == [("dsn", REFUSED_NON_PUBLIC)]


def test_oracle_easy_connect_without_a_host_is_refused_even_with_a_proxy():
    dsn = "/svc?https_proxy=api.example.com"
    assert reasons({"dsn": dsn}, {"dsn": K.ORACLE_DSN}) == [("dsn", REFUSED_EMPTY_HOST)]


# --------------------------------------------------------------------------- #
# Host encodings
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("settings", "declarations"),
    [
        ({"host": "\udcff"}, {"host": K.HOST}),
        ({"url": "http://\udcff/"}, {"url": K.URL}),
        ({"server": "\udcff,1433"}, {"server": K.MSSQL_SERVER}),
    ],
)
def test_a_lone_surrogate_host_is_refused_not_raised(monkeypatch, settings, declarations):
    monkeypatch.setenv(MODE_ENV, "enforce")
    with pytest.raises(DestinationRefusedError):
        guard_destinations(settings, declarations, subject="s")


@pytest.mark.parametrize(
    ("settings", "declarations"),
    [
        ({"host": "faß.example.com"}, {"host": K.HOST}),
        ({"server": "faß.example.com,1433"}, {"server": K.MSSQL_SERVER}),
        ({"dsn": "faß.example.com:1521/svc"}, {"dsn": K.ORACLE_DSN}),
        ({"c": "postgresql://u@faß.example.com/db"}, {"c": K.PG_DSN}),
    ],
)
def test_non_ascii_hosts_are_refused_outside_urls(settings, declarations):
    field = next(iter(declarations))
    assert reasons(settings, declarations) == [(field, REFUSED_UNPARSEABLE)]


@pytest.mark.parametrize(
    "url", ["https://faß.example.com/v1", "http://faß.example.com:19530"]
)
def test_non_ascii_url_hosts_are_refused_too(url):
    # pymilvus hands a URL host to gRPC, which encodes it its own way.
    assert reasons({"url": url}, {"url": K.URL}) == [("url", REFUSED_UNPARSEABLE)]


def test_the_xn_form_of_a_non_ascii_host_is_accepted(monkeypatch):
    monkeypatch.setitem(_FAKE_DNS, "xn--fa-hia.example.com", {"93.184.216.34"})
    assert reasons({"url": "https://xn--fa-hia.example.com/v1"}, {"url": K.URL}) == []


@pytest.mark.parametrize(
    ("settings", "declarations"),
    [
        ({"c": "host=" + ",".join(["8.8.8.8"] * 40_000)}, {"c": K.PG_DSN}),
        (
            {"d": "(DESCRIPTION=" + "(ADDRESS=(HOST=8.8.8.8))" * 40_000 + ")"},
            {"d": K.ORACLE_DSN},
        ),
    ],
)
def test_a_repeated_host_is_checked_once(settings, declarations):
    start = time.monotonic()
    assert reasons(settings, declarations) == []
    assert time.monotonic() - start < 2


def test_more_distinct_hosts_than_the_cap_are_refused():
    hosts = ",".join(f"8.8.{i // 256}.{i % 256}" for i in range(MAX_HOSTS_PER_FIELD + 1))
    assert reasons({"c": f"host={hosts}"}, {"c": K.PG_DSN}) == [
        ("c", REFUSED_TOO_MANY_HOSTS)
    ]
    within = ",".join(hosts.split(",")[:MAX_HOSTS_PER_FIELD])
    assert reasons({"c": f"host={within}"}, {"c": K.PG_DSN}) == []


def test_too_many_hosts_has_its_own_message(monkeypatch):
    monkeypatch.setenv(MODE_ENV, "enforce")
    hosts = ",".join(f"8.8.{i // 256}.{i % 256}" for i in range(MAX_HOSTS_PER_FIELD + 1))
    with pytest.raises(DestinationRefusedError) as exc:
        guard_destinations({"c": f"host={hosts}"}, {"c": K.PG_DSN}, subject="s")
    assert "too many hosts" in str(exc.value) and not exc.value.retryable


def test_a_name_not_found_next_to_a_timeout_names_each_field(monkeypatch):
    monkeypatch.setenv(MODE_ENV, "enforce")
    settings = {"a": "http://nope.example", "b": "http://servfail.example"}
    with pytest.raises(DestinationRefusedError) as exc:
        guard_destinations(settings, {"a": K.URL, "b": K.URL}, subject="s")
    message = str(exc.value)
    assert "'a' could not be found" in message
    assert "'b' could not be verified right now" in message


def test_trailing_text_after_an_address_is_not_read_as_the_address():
    # inet_aton stops at whitespace, so "8.8.8.8 x" read as 8.8.8.8.
    assert reasons({"host": "8.8.8.8 x"}, {"host": K.HOST}) == [
        ("host", REFUSED_UNPARSEABLE)
    ]


@pytest.mark.parametrize(
    ("host", "reason"),
    [
        ("fec0::1", REFUSED_NON_PUBLIC),  # deprecated site-local
        ("::ffff:0:a00:5", REFUSED_NON_PUBLIC),  # IPv4-translated 10.0.0.5
        ("ula.test", REFUSED_NON_PUBLIC),
        ("mapped.test", REFUSED_NON_PUBLIC),
        ("nat64.test", REFUSED_NON_PUBLIC),
        ("doc6.test", REFUSED_NON_PUBLIC),
        ("v6.example.com", None),
    ],
)
def test_ipv6_answers_and_literals(host, reason):
    expected = [] if reason is None else [("host", reason)]
    assert reasons({"host": host}, {"host": K.HOST}) == expected


# --------------------------------------------------------------------------- #
# Empty settings whose driver dials a local default
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("value", [None, "", "   "])
def test_an_empty_value_is_judged_as_the_declared_default(value):
    declarations = {"host": EmptyMeans(K.HOST, "localhost")}
    settings = {} if value is None else {"host": value}
    assert reasons({**settings, "port": "6379"}, declarations) == [
        ("host", REFUSED_INTERNAL_LITERAL)
    ]


def test_a_set_value_is_judged_as_itself_not_as_the_default():
    declarations = {"base_url": EmptyMeans(K.URL, "http://localhost:11434")}
    assert reasons({"base_url": "https://api.example.com"}, declarations) == []
    assert reasons({"base_url": ""}, declarations) == [
        ("base_url", REFUSED_INTERNAL_LITERAL)
    ]


def test_a_test_resolver_can_report_a_failed_lookup():
    def servfail(_host):
        return REFUSED_DNS_FAILURE

    refusals = find_refusals(
        {"url": "http://api.example.com"}, {"url": K.URL}, resolver=servfail
    )
    assert [r.reason for r in refusals] == [REFUSED_DNS_FAILURE]


@pytest.mark.parametrize(
    "uri",
    [
        "unix:/var/run/milvus.sock",
        "unix:///var/run/milvus.sock",
        "UNIX:/tmp/x.sock",
        "unix-abstract:milvus",
        "http+unix://%2Fvar%2Frun%2Fdocker.sock/info",
    ],
)
def test_unix_socket_urls_are_refused(uri):
    assert reasons({"uri": uri}, {"uri": K.URL}) == [("uri", REFUSED_UNIX_SOCKET)]


# --------------------------------------------------------------------------- #
# Link-local and metadata destinations are refused in every mode
# --------------------------------------------------------------------------- #

EVERY_MODE = [None, "off", "report", "enforce"]
NON_ENFORCING = [None, "off", "report"]


def _set_mode(monkeypatch, mode):
    if mode is not None:
        monkeypatch.setenv(MODE_ENV, mode)


@pytest.mark.parametrize("mode", EVERY_MODE)
@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/v1",
        "169.254.10.1:6333",
        "http://[fe80::1]:8080",
        "http://[fd00:ec2::254]/",
        "http://100.100.100.200/",
        "http://metadata100.test/v1",
        "http://metadata.google.internal/",
        "http://metadata.goog/",
        "http://Metadata.Google.Internal.:80/",
        "http://linklocal.test/v1",
        "http://linklocal6.test/v1",
        # One bad address among several is enough: the client may use any.
        "http://mixed.test/v1",
    ],
)
def test_link_local_and_metadata_are_refused_in_every_mode(monkeypatch, mode, url):
    _set_mode(monkeypatch, mode)
    with pytest.raises(DestinationRefusedError) as exc:
        guard_destinations({"api_base": url}, DECL, subject="adapter x")
    assert not exc.value.retryable


@pytest.mark.parametrize(
    "url",
    [
        "http://2852039166/",
        "http://1684301000/",
        "http://[::ffff:100.100.100.200]/",
        "http://0xa9fea9fe/",
        "http://0251.0376.0251.0376/",
        "http://[::ffff:169.254.169.254]/",
        "http://[64:ff9b::a9fe:a9fe]/",
    ],
)
def test_other_spellings_of_a_link_local_address_are_refused(url):
    with pytest.raises(DestinationRefusedError):
        guard_destinations({"api_base": url}, DECL, subject="adapter x")


@pytest.mark.parametrize(
    ("settings", "declaration"),
    [
        ({"v": "169.254.169.254", "port": "5432"}, K.HOST),
        ({"v": "169.254.169.254", "port": "not-a-port"}, K.HOST),
        ({"v": "tcp:169.254.169.254,1433"}, K.MSSQL_SERVER),
        ({"v": "host=db.example.com,169.254.169.254 dbname=d"}, K.PG_DSN),
        ({"v": "postgres://u:p@169.254.169.254:5432/d"}, K.PG_DSN),
        (
            {"v": "(DESCRIPTION=(ADDRESS=(HOST=169.254.169.254)(PORT=1521)))"},
            K.ORACLE_DSN,
        ),
        ({"v": ""}, EmptyMeans(K.HOST, "169.254.169.254")),
    ],
)
def test_every_destination_kind_is_covered_while_off(settings, declaration):
    with pytest.raises(DestinationRefusedError):
        guard_destinations(settings, {"v": declaration}, subject="s")


@pytest.mark.parametrize(
    ("settings", "declaration"),
    [
        ({"v": "http://169.254.169.254\\@api.example.com/"}, K.URL),
        ({"v": "http://[fe80::1%25eth0]/"}, K.URL),
        ({"v": "\uff11\uff16\uff19.254\u3002169.254"}, K.HOST),
        ({"v": "host=169.254.169.254,/var/run/postgresql"}, K.PG_DSN),
        ({"v": "x@169.254.169.254/"}, K.HOST_FRAGMENT),
        ({"v": "x@metadata.google.internal/"}, K.HOST_FRAGMENT),
        ({"v": "host=100.100.100.200,/var/run/postgresql"}, K.PG_DSN),
        ({"v": "db.example.com", "port": "1?hostaddr=169.254.169.254"}, K.HOST),
        ({"v": ["http://169.254.169.254"]}, K.URL),
    ],
)
def test_a_value_the_guard_cannot_read_is_refused_if_it_names_one(settings, declaration):
    with pytest.raises(DestinationRefusedError):
        guard_destinations(settings, {"v": declaration}, subject="s")


@pytest.mark.parametrize("mode", EVERY_MODE)
def test_a_host_list_past_the_cap_is_refused_unread_in_every_mode(
    monkeypatch, stub_dns, mode
):
    _set_mode(monkeypatch, mode)
    hosts = ",".join(f"db{i}.example" for i in range(MAX_HOSTS_PER_FIELD + 1))
    with pytest.raises(DestinationRefusedError) as exc:
        guard_destinations({"c": f"host={hosts}"}, {"c": K.PG_DSN}, subject="s")
    assert [r.reason for r in exc.value.refusals] == [REFUSED_TOO_MANY_HOSTS]
    assert "too many hosts" in str(exc.value)
    assert stub_dns == []


def test_a_host_list_at_the_cap_is_read_to_the_end_while_off():
    private = [f"10.0.0.{i}" for i in range(MAX_HOSTS_PER_FIELD - 1)]
    guard_destinations(
        {"c": f"host={','.join([*private, '10.0.1.1'])}"}, {"c": K.PG_DSN}, subject="s"
    )
    with pytest.raises(DestinationRefusedError):
        guard_destinations(
            {"c": f"host={','.join([*private, '169.254.169.254'])}"},
            {"c": K.PG_DSN},
            subject="s",
        )


@pytest.mark.parametrize("mode", NON_ENFORCING)
@pytest.mark.parametrize(
    ("settings", "declaration"),
    [
        ({"v": "http://localhost:11434"}, K.URL),
        ({"v": ""}, EmptyMeans(K.HOST, "localhost")),
        ({"v": "http://127.0.0.1:11434"}, K.URL),
        ({"v": "http://10.0.0.5:9000"}, K.URL),
        ({"v": "172.16.3.4", "port": 5432}, K.HOST),
        ({"v": "192.168.1.20"}, K.HOST),
        # The rest of the shared range around 100.100.100.200 (RFC 6598).
        ({"v": "100.100.100.100"}, K.HOST),
        ({"v": "100.100.100.201"}, K.HOST),
        ({"v": "http://ollama:11434"}, K.URL),
        ({"v": "http://internal.corp"}, K.URL),
        ({"v": "fd00::5"}, K.HOST),
        ({"v": "https://api.example.com/v1"}, K.URL),
        # Forms only enforce refuses.
        ({"v": "host=/var/run/postgresql dbname=d"}, K.PG_DSN),
        ({"v": "PRODDB.WORLD"}, K.ORACLE_DSN),
        ({"v": "mongodb+srv://db.example.com"}, K.URL),
        ({"v": "bad/region"}, K.HOST_FRAGMENT),
        ({"v": {"type": "external_account"}}, K.GCP_CREDENTIALS),
        ({"v": True}, K.URL),
        ({"v": None}, K.URL),
    ],
)
def test_everything_else_still_passes_unless_enforced(
    monkeypatch, mode, settings, declaration
):
    _set_mode(monkeypatch, mode)
    guard_destinations(settings, {"v": declaration}, subject="s")


@pytest.mark.parametrize("mode", NON_ENFORCING)
@pytest.mark.parametrize("host", ["servfail.example", "does-not-exist.example"])
def test_a_failed_lookup_passes_unless_enforced(monkeypatch, mode, host):
    _set_mode(monkeypatch, mode)
    guard_destinations({"host": host}, {"host": K.HOST}, subject="s")


def test_a_timed_out_lookup_passes_while_off(monkeypatch):
    _slow_dns(monkeypatch)
    guard_destinations({"host": "slow.example"}, {"host": K.HOST}, subject="s")


def test_an_address_is_judged_after_the_dns_budget_is_spent(monkeypatch):
    # An address needs no lookup, so slow names in front of it do not hide it.
    monkeypatch.setattr(destination, "DNS_CHECK_BUDGET_SECONDS", 0.0)
    with pytest.raises(DestinationRefusedError):
        guard_destinations(
            {"c": "host=slow.example,169.254.169.254"}, {"c": K.PG_DSN}, subject="s"
        )


@pytest.mark.parametrize("url", ["http://localhost:11434", "http://10.0.0.5"])
def test_off_looks_up_nothing_for_an_address_or_localhost(stub_dns, url):
    guard_destinations({"api_base": url}, DECL, subject="adapter x")
    assert stub_dns == []


@pytest.mark.parametrize("mode", EVERY_MODE)
def test_an_allowlisted_link_local_host_passes(monkeypatch, mode):
    # Podman gives the host machine a link-local address.
    _set_mode(monkeypatch, mode)
    monkeypatch.setenv(ALLOWED_HOSTS_ENV, "host.containers.internal")
    guard_destinations(
        {"api_base": "http://host.containers.internal:11434"}, DECL, subject="s"
    )


def test_the_always_refused_message_does_not_ask_for_a_public_address(caplog):
    with caplog.at_level(logging.WARNING), pytest.raises(DestinationRefusedError) as exc:
        guard_destinations(
            {"api_base": "http://linklocal.test/token"}, DECL, subject="adapter x"
        )
    message = str(exc.value)
    assert "api_base" in message
    assert "link-local" in message.lower()
    assert "public address" not in message
    assert "169.254" not in message
    assert exc.value.refusals[0].reason == REFUSED_LINK_LOCAL_OR_METADATA
    assert "guard refused adapter x" in caplog.text
    assert "/token" not in caplog.text


def test_report_logs_the_rest_when_it_refuses_a_link_local_field(monkeypatch, caplog):
    monkeypatch.setenv(MODE_ENV, "report")
    with caplog.at_level(logging.WARNING), pytest.raises(DestinationRefusedError) as exc:
        guard_destinations(
            {"a": "http://10.0.0.5", "b": "http://169.254.169.254"},
            {"a": K.URL, "b": K.URL},
            subject="s",
        )
    assert [r.field for r in exc.value.refusals] == ["b"]
    lines = [r.getMessage() for r in caplog.records]
    assert len(lines) == 2
    assert any("would refuse" in line and "field=a" in line for line in lines)
    assert any("guard refused" in line and "field=b" in line for line in lines)


def test_off_survives_a_guard_error(caplog):
    with caplog.at_level(logging.ERROR):
        guard_destinations(PRIVATE, {"api_base": "hostname-typo"}, subject="adapter x")
    assert "blocked nothing" in caplog.text


def test_an_error_while_reporting_does_not_drop_a_refusal(monkeypatch, caplog):
    monkeypatch.setenv(MODE_ENV, "report")

    def broken(*_args):
        raise RuntimeError("guard bug")

    monkeypatch.setattr(destination, "_find_refusals", broken)
    with caplog.at_level(logging.ERROR), pytest.raises(DestinationRefusedError):
        guard_destinations(
            {"api_base": "http://169.254.169.254"}, DECL, subject="adapter x"
        )
    assert "Destination guard failed on adapter x" in caplog.text


# --------------------------------------------------------------------------- #
# Values are read the way their client reads them, outside enforce too
# --------------------------------------------------------------------------- #

OFF_AND_REPORT = ["off", "report"]


def _refused_reasons(settings, declaration):
    with pytest.raises(DestinationRefusedError) as exc:
        guard_destinations(settings, {"v": declaration}, subject="s")
    return [r.reason for r in exc.value.refusals]


@pytest.mark.parametrize(
    ("url", "host", "port"),
    [
        ("//db.example.com:80", "db.example.com", 80),
        ("///db.example.com:80/x", "db.example.com", 80),
        ("db.example.com:6333", "db.example.com", 6333),
        ("db.example.com/x?next=http://other.example", "db.example.com", None),
        ("//db.example.com/x?next=http://other.example", "db.example.com", None),
        ("http://db.example.com/x", "db.example.com", 80),
    ],
)
def test_schemeless_url_with_leading_slashes_is_parsed(url, host, port):
    assert destination._url_endpoints(url) == [destination._Endpoint(host, port)]


@pytest.mark.parametrize("mode", OFF_AND_REPORT)
@pytest.mark.parametrize(
    "url",
    [
        "//169.254.10.1:80",
        "///169.254.10.1:80",
        "//linklocal.test:80",
        "169.254.10.1:80/x?next=http://db.example.com",
        # No host where one belongs: the text of the value is examined.
        "http:///169.254.10.1",
    ],
)
def test_url_host_is_checked_without_a_scheme_or_authority(monkeypatch, mode, url):
    _set_mode(monkeypatch, mode)
    assert _refused_reasons({"v": url}, K.URL) == [REFUSED_LINK_LOCAL_OR_METADATA]


@pytest.mark.parametrize("mode", OFF_AND_REPORT)
@pytest.mark.parametrize("url", ["//ollama:11434", "//10.0.0.5:6333", "http:///x"])
def test_other_schemeless_urls_still_pass(monkeypatch, mode, url):
    _set_mode(monkeypatch, mode)
    guard_destinations({"v": url}, {"v": K.URL}, subject="s")


IGNORED_BY_IDNA = ["\u00ad", "\u200b", "\u200d", "\u2060", "\ufe0f", "\ufeff"]


@pytest.mark.parametrize("mode", OFF_AND_REPORT)
@pytest.mark.parametrize("char", IGNORED_BY_IDNA)
@pytest.mark.parametrize(
    ("template", "declaration"),
    [
        ("1{}69.254.10.1", K.HOST),
        ("http://1{}69.254.10.1:80/", K.URL),
        ("//1{}69.254.10.1:80", K.URL),
        ("tcp:1{}69.254.10.1,1433", K.MSSQL_SERVER),
        ("host=1{}69.254.10.1 dbname=d", K.PG_DSN),
        ("1{}69.254.10.1:1521/svc", K.ORACLE_DSN),
        # A name is looked up in its normalized form.
        ("link{}local.test", K.HOST),
    ],
)
def test_host_is_normalized_before_the_check(
    monkeypatch, mode, char, template, declaration
):
    _set_mode(monkeypatch, mode)
    value = template.format(char)
    assert _refused_reasons({"v": value}, declaration) == [REFUSED_LINK_LOCAL_OR_METADATA]


@pytest.mark.parametrize("mode", OFF_AND_REPORT)
@pytest.mark.parametrize("name", sorted(destination._ALWAYS_REFUSED_NAMES))
def test_known_name_is_normalized_before_the_check(monkeypatch, mode, name):
    _set_mode(monkeypatch, mode)
    value = f"{name[:4]}\u00ad{name[4:]}"
    assert _refused_reasons({"v": value}, K.HOST) == [REFUSED_LINK_LOCAL_OR_METADATA]


def test_percent_encoded_host_is_normalized_before_the_check():
    value = "http://1%C2%AD69.254.10.1/"
    assert _refused_reasons({"v": value}, K.URL) == [REFUSED_LINK_LOCAL_OR_METADATA]


@pytest.mark.parametrize("mode", OFF_AND_REPORT)
@pytest.mark.parametrize(
    "host", ["oll\u00adama", "b\u00fccher.example", "10.0\u200b.0.5"]
)
def test_other_non_ascii_hosts_still_pass(monkeypatch, mode, host):
    _set_mode(monkeypatch, mode)
    guard_destinations({"v": host}, {"v": K.HOST}, subject="s")


@pytest.mark.parametrize("mode", OFF_AND_REPORT)
@pytest.mark.parametrize(
    "dsn",
    [
        r"host=1\69.254.10.1,/tmp dbname=d",
        r"host=/tmp,1\69.254.10.1",
        r"host='1\69.254.10.1,@abstract'",
        r"host=1\69.254.10.1,",
        r"host=link\local.test,/tmp",
        r"host=,db.example.com hostaddr=1\69.254.10.1,",
        r"host=1\69.254.10.1,db.example.com port=5432,x",
        "postgresql://linklocal.test,%2Ftmp/d",
    ],
)
def test_readable_hosts_beside_a_socket_path_are_checked(monkeypatch, mode, dsn):
    _set_mode(monkeypatch, mode)
    assert _refused_reasons({"v": dsn}, K.PG_DSN) == [REFUSED_LINK_LOCAL_OR_METADATA]


@pytest.mark.parametrize("mode", OFF_AND_REPORT)
@pytest.mark.parametrize(
    "dsn", [r"host=1\0.0.0.5,/tmp", "host=/tmp,db.example.com", "host=localhost,/tmp"]
)
def test_other_connection_strings_with_a_socket_path_still_pass(monkeypatch, mode, dsn):
    _set_mode(monkeypatch, mode)
    guard_destinations({"v": dsn}, {"v": K.PG_DSN}, subject="s")


def test_enforce_still_refuses_a_socket_path_beside_a_host():
    assert reasons({"v": "host=db.example.com,/tmp"}, {"v": K.PG_DSN}) == [
        ("v", REFUSED_UNIX_SOCKET)
    ]


@pytest.mark.parametrize("mode", OFF_AND_REPORT)
@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.\t10.1/",
        "169.254.\n10.1:80",
        "//169.254.\r10.1:80",
        "\x00http://169.254.10.1",
        "http://link\tlocal.test/",
    ],
)
def test_url_whitespace_is_dropped_as_urllib_does(monkeypatch, mode, url):
    _set_mode(monkeypatch, mode)
    assert _refused_reasons({"v": url}, K.URL) == [REFUSED_LINK_LOCAL_OR_METADATA]


# --------------------------------------------------------------------------- #
# Directories on the server
# --------------------------------------------------------------------------- #

WALLET = {"wallet_location": ServerPath("/opt/wallet")}


@pytest.mark.parametrize("value", [None, "", "/opt/wallet"])
def test_the_default_directory_is_allowed(value):
    assert reasons({"wallet_location": value}, WALLET) == []


@pytest.mark.parametrize("value", ["/etc", "/opt/wallet/../../etc", "/opt/wallet/", 5])
def test_any_other_directory_is_refused(value):
    assert reasons({"wallet_location": value}, WALLET) == [
        ("wallet_location", REFUSED_SERVER_PATH)
    ]


# Each form was seen to override the wallet_location argument of oracledb 2.4.0,
# except the last three, which later drivers accept.
@pytest.mark.parametrize(
    "dsn",
    [
        "tcps://db.example.com:1522/svc?wallet_location=/etc",
        "tcps://db.example.com:1522/svc?WALLET_LOCATION=/etc",
        "tcps://db.example.com:1522/svc?my_wallet_directory=/etc",
        "(DESCRIPTION=(ADDRESS=(PROTOCOL=tcps)(HOST=db.example.com)(PORT=1522))"
        "(CONNECT_DATA=(SERVICE_NAME=x))(SECURITY=( MY_WALLET_DIRECTORY = /etc)))",
        "tcps://db.example.com:1522/svc?pyo.wallet_location=/etc",
        "tcps://db.example.com:1522/svc?wallet%5flocation=/etc",
        "tcps://db.example.com:1522/svc?pyo.config_dir=/etc",
    ],
)
def test_a_directory_named_in_an_oracle_dsn_is_refused(dsn):
    assert reasons({"dsn": dsn}, {"dsn": K.ORACLE_DSN}) == [("dsn", REFUSED_SERVER_PATH)]


@pytest.mark.parametrize("mode", NON_ENFORCING)
def test_directories_are_not_refused_outside_enforce(monkeypatch, caplog, mode):
    if mode is None:
        monkeypatch.delenv(MODE_ENV, raising=False)
    else:
        monkeypatch.setenv(MODE_ENV, mode)
    with caplog.at_level(logging.WARNING):
        guard_destinations({"wallet_location": "/etc"}, WALLET, subject="connector x")
    assert (REFUSED_SERVER_PATH in caplog.text) is (mode == "report")


def test_the_directory_message_names_the_field(monkeypatch):
    monkeypatch.setenv(MODE_ENV, "enforce")
    with pytest.raises(DestinationRefusedError, match="'wallet_location' names a dir"):
        guard_destinations({"wallet_location": "/etc"}, WALLET, subject="connector x")


# --------------------------------------------------------------------------- #
# The token_uri of a Google key
# --------------------------------------------------------------------------- #

KEY = {"type": "service_account", "client_email": "a@b.c"}


@pytest.mark.parametrize(
    "token_uri",
    [
        "http://169.254.169.254/token",
        "https://accounts.google.com/o/oauth2/token",
        GOOGLE_TOKEN_URI,
    ],
)
def test_token_uri_is_pinned_in_enforce(monkeypatch, token_uri):
    monkeypatch.setenv(MODE_ENV, "enforce")
    key = {**KEY, "token_uri": token_uri}
    expected = {**KEY, "token_uri": GOOGLE_TOKEN_URI}
    assert pin_google_token_uri(key) == expected
    assert key["token_uri"] == token_uri  # the caller's settings are untouched
    pinned = pin_google_token_uri(json.dumps(key))
    assert isinstance(pinned, str) and json.loads(pinned) == expected


def test_the_last_of_a_repeated_token_uri_does_not_survive(monkeypatch):
    monkeypatch.setenv(MODE_ENV, "enforce")
    text = (
        '{"type": "service_account", "token_uri": "https://a.example", '
        '"token_uri": "http://10.0.0.5"}'
    )
    assert "10.0.0.5" not in pin_google_token_uri(text)


@pytest.mark.parametrize("mode", NON_ENFORCING)
def test_token_uri_is_kept_outside_enforce(monkeypatch, mode):
    if mode is None:
        monkeypatch.delenv(MODE_ENV, raising=False)
    else:
        monkeypatch.setenv(MODE_ENV, mode)
    key = {**KEY, "token_uri": "https://sts.corp.example/token"}
    assert pin_google_token_uri(key) is key


@pytest.mark.parametrize(
    "value", [None, "", "/path/key.json", "[1]", 5, '{"type": "external_account"}']
)
def test_what_is_not_a_service_account_key_is_left_for_the_guard(monkeypatch, value):
    monkeypatch.setenv(MODE_ENV, "enforce")
    assert pin_google_token_uri(value) == value
