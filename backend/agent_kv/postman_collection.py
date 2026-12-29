"""Postman collection for the public SuperExtract API, downloaded per key."""

import json
from urllib.parse import urljoin

from api_v2.postman_collection.dto import (
    BodyItem,
    EventItem,
    FormDataItem,
    HeaderItem,
    PostmanCollection,
    PostmanInfo,
    PostmanItem,
    RequestItem,
    ScriptItem,
    VariableItem,
)
from django.conf import settings
from utils.request import HTTPMethod

from agent_kv.constants import TABLE_EXTRACTOR_NAME, V1_EXTRACTOR_NAME
from agent_kv.execution_serializers import enabled_extractors
from agent_kv.models import AgentKVKey

API_KEY_VARIABLE = "api_key"
JOB_ID_VARIABLE = "job_id"
JOB_ID_DEFAULT = "REPLACE_WITH_JOB_ID"
#: Adapter role -> collection variable. Ids are the caller's to choose, so they
#: are placeholders they fill in once rather than per request.
ADAPTER_VARIABLES = {
    "llm": "llm_adapter_id",
    "lite_llm": "lite_llm_adapter_id",
    "x2text": "x2text_adapter_id",
}

#: A starter `keys` per extractor, in that extractor's own grammar.
_SAMPLES = {
    V1_EXTRACTOR_NAME: (
        "Submit document (key-value)",
        {
            "invoice_number": {"description": "The invoice number", "required": True},
            "line_items": {
                "description": "One row per invoice line",
                "_array": {
                    "item": {"description": "Item description"},
                    "total": {"description": "Line total", "format": "currency"},
                },
            },
        },
    ),
    TABLE_EXTRACTOR_NAME: (
        "Submit document (table)",
        {"target_table": "Line items"},
    ),
}


def _ref(variable: str) -> str:
    return f"{{{{{variable}}}}}"


def _request(
    method: HTTPMethod, path: str = "", body: BodyItem | None = None
) -> RequestItem:
    base_url = urljoin(settings.WEB_APP_ORIGIN_URL, f"/{settings.AGENT_KV_PATH_PREFIX}/")
    return RequestItem(
        method=method,
        url=f"{base_url}{path}",
        header=[
            HeaderItem(key="Authorization", value=f"Bearer {_ref(API_KEY_VARIABLE)}")
        ],
        body=body,
    )


def _capture_job_id() -> EventItem:
    """Store the submit's job id so the other requests need no copy-pasting.

    Resets to the placeholder when there is none, so a failed submit never
    leaves the other requests pointing at an earlier job.
    """
    return EventItem(
        listen="test",
        script=ScriptItem(
            exec=[
                "let response = null;",
                "try {",
                "    response = pm.response.json();",
                "} catch (error) {",
                "    // Non-JSON response (e.g. gateway error); nothing to capture",
                "}",
                "if (response && response.job_id) {",
                f'    pm.collectionVariables.set("{JOB_ID_VARIABLE}", response.job_id);',
                "} else {",
                f'    pm.collectionVariables.set("{JOB_ID_VARIABLE}", "{JOB_ID_DEFAULT}");',
                '    console.warn("No job_id in submit response. Status:", pm.response.code);',
                "}",
            ]
        ),
    )


def _submit_item(names: list[str], platform_models: bool = False) -> PostmanItem:
    """One submit request: a single extractor, or all of ``names`` in one job.

    ``platform_models`` makes it the `kv` sample that names no `adapters`, so
    every role runs on Unstract's models.
    """
    if platform_models:
        name = "Submit document (key-value, Unstract models)"
    elif len(names) == 1:
        name = _SAMPLES[names[0]][0]
    else:
        name = f"Submit document ({' and '.join(names)} in one job)"
    # The same adapter variables in every entry: one job's extractors must
    # name the same x2text adapter, which this makes true by construction.
    extractors = [
        {
            "name": extractor,
            "keys": _SAMPLES[extractor][1],
            **(
                {}
                if platform_models
                else {
                    "adapters": {
                        role: _ref(variable)
                        for role, variable in ADAPTER_VARIABLES.items()
                    }
                }
            ),
            "options": {},
        }
        for extractor in names
    ]
    body = BodyItem(
        formdata=[
            FormDataItem(key="file", type="file", src="/path_to_file"),
            FormDataItem(
                key="extractors",
                type="text",
                value=json.dumps(extractors, indent=2),
                description=(
                    "Edit `keys` to describe what to extract. "
                    + (
                        "There is no `adapters` object, so the models and the OCR "
                        "are Unstract's; add one to use your own."
                        if platform_models
                        else "Set the adapter ids in the collection's variables; "
                        "copy them from Settings."
                    )
                ),
            ),
            FormDataItem(
                key="timeout",
                type="text",
                value="0",
                description=(
                    "0 returns a job id at once. Above 0, waits up to that many "
                    f"seconds (max {settings.AGENT_KV_MAX_TIMEOUT_SECONDS}) for the "
                    "result."
                ),
            ),
            FormDataItem(
                key="extraction_priority",
                type="text",
                value="text",
                description=(
                    "Which source is authoritative for values, for every extractor "
                    "in the job: `text` (the OCR text; the page image is for layout) "
                    "or `image` (the page image; the OCR text is a cross-reference, "
                    "for handwriting, rotated text or dense grids)."
                ),
            ),
        ]
    )
    return PostmanItem(
        name=name,
        request=_request(HTTPMethod.POST, body=body),
        event=[_capture_job_id()],
    )


def _submit_items() -> list[PostmanItem]:
    """A submit per enabled extractor, then one running them all, if there are several.

    Where platform models are on, `kv` also gets a sample that names no adapter.
    """
    names = list(enabled_extractors())
    items = [_submit_item([name]) for name in names]
    if V1_EXTRACTOR_NAME in names and settings.AGENT_KV_PLATFORM_MODELS_ENABLED:
        items.append(_submit_item([V1_EXTRACTOR_NAME], platform_models=True))
    if len(names) > 1:
        items.append(_submit_item(names))
    return items


def build_postman_collection(key: AgentKVKey) -> PostmanCollection:
    job = _ref(JOB_ID_VARIABLE)
    return PostmanCollection(
        info=PostmanInfo(
            name=f"SuperExtract API - {key.name}",
            description=(
                "Extract data from documents with the SuperExtract API. Before the "
                "first request that names adapters, set their ids in the "
                "collection's variables. Submitting a document fills in the job id that the "
                "other requests use. To be told when a job finishes, set up "
                "notifications for this key on the SuperExtract API Keys screen, "
                "which can send an authorization header, or add a `webhook_url` "
                "field to the submit request, which sends none."
            ),
        ),
        item=[
            *_submit_items(),
            PostmanItem(name="Job status", request=_request(HTTPMethod.GET, job)),
            PostmanItem(
                name="Job result", request=_request(HTTPMethod.GET, f"{job}/result")
            ),
            PostmanItem(name="Job logs", request=_request(HTTPMethod.GET, f"{job}/logs")),
            PostmanItem(
                name="Cancel job", request=_request(HTTPMethod.POST, f"{job}/cancel")
            ),
            PostmanItem(name="Delete job data", request=_request(HTTPMethod.DELETE, job)),
        ],
        variable=[
            VariableItem(key=API_KEY_VARIABLE, value=str(key.key)),
            VariableItem(key=JOB_ID_VARIABLE, value=JOB_ID_DEFAULT),
            *(
                VariableItem(key=variable, value=f"REPLACE_WITH_{variable.upper()}")
                for variable in ADAPTER_VARIABLES.values()
            ),
        ],
    )
