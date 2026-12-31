# REVIEW.md

Repo-specific review guidance, read by every automated review round and welcome
to human reviewers too. The general review rules stand unchanged; this file adds
the questions this repository has learnt to ask.

## Credential-bearing surfaces

Adapters and connectors store credentials next to the destination they belong
to (an LLM endpoint, a database host, a vector DB URL). The paths that read,
edit, test and dial these records are security surfaces. When a diff touches
adapter or connector models, serializers, views, SDK adapter construction,
test-connection paths, or `unstract.core.network.destination` and its callers,
ask:

- **Read-back.** Does any response, serializer field, log line, error message
  or echoed upstream reply now carry stored secret material? Masking of a
  secret field must be unconditional — masking that depends on a flag, adapter
  kind or plan is a finding. A read returns a sentinel; an update sending the
  sentinel keeps the stored value.
- **Destination binding.** Can a destination field (`url`, `host`, `api_base`,
  DSN, account) change while a stored credential is carried over to the new
  destination? An edit that changes where a record dials and does not re-send
  the credential should drop it.
- **Guarded dialling.** Does every path that connects to a stored or
  user-supplied destination pass the destination guard — save-time validation,
  test-connection and runtime alike? A new exemption from the guard, or trust
  granted by a flag on the record itself rather than by exact host+port from
  deployment config, is a finding.
- **Probe hygiene.** Does a test-connection path return more than pass/fail
  plus a fixed error taxonomy? Upstream response bodies and headers do not
  belong in test output.
- **Default-deny endpoints.** Is a new endpoint reachable without
  authentication? That needs an explicit, recorded decision and a serializer
  that allowlists its fields.

Treat a violation of this section as Important, citing `REVIEW.md § Credential-bearing surfaces`.
