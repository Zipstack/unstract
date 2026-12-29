import functools
import hmac
import json
import uuid
from datetime import datetime
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from flask import Blueprint, Request, jsonify, make_response, request
from flask import current_app as app

from unstract.core.flask import PluginManager
from unstract.core.flask.exceptions import APIError
from unstract.platform_service.constants import DBTable
from unstract.platform_service.env import Env
from unstract.platform_service.extensions import db, get_redis_client, safe_cursor
from unstract.platform_service.helper.adapter_instance import (
    AdapterInstanceRequestHelper,
)
from unstract.platform_service.helper.prompt_studio import PromptStudioRequestHelper

platform_bp = Blueprint("platform", __name__)

PLATFORM_MODEL_ROLES = ("llm", "lite_llm", "ink_llm", "x2text")
PLATFORM_MODELS_CALLER_HEADER = "X-Platform-Models-Key"
PLATFORM_MODELS_NOT_CONFIGURED = "platform models are not configured"


def get_token_from_auth_header(request: Request) -> Any:
    try:
        bearer_token = request.headers.get("Authorization")
        if not bearer_token:
            return None
        token = bearer_token.strip().replace("Bearer ", "")
        return token
    except Exception as e:
        app.logger.info(f"Exception while getting token {e}")
        return None


def authentication_middleware(func: Any) -> Any:
    # Flask names endpoints after the view's __name__; without wraps every
    # decorated route registers as "wrapper" and collides.
    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        token = get_token_from_auth_header(request)
        # Check if bearer token exists and validate it
        if not token or not validate_bearer_token(token):
            return "Unauthorized", 401

        return func(*args, **kwargs)

    return wrapper


def get_organization_from_bearer_token(token: str) -> tuple[int | None, str]:
    """Fetch organization by platform key.

    Args:
        token (str): platform key

    Returns:
        tuple[int, str]: organization uid and organization identifier
    """
    query = f"""
        SELECT organization_id FROM "{Env.DB_SCHEMA}".{DBTable.PLATFORM_KEY}
        WHERE key=%s
    """
    organization_uid: int = execute_query(query, (token,))
    query_org = f"""
        SELECT organization_id FROM "{Env.DB_SCHEMA}".{DBTable.ORGANIZATION}
        WHERE id=%s
    """
    organization_identifier: str = execute_query(query_org, (organization_uid,))
    return organization_uid, organization_identifier


def execute_query(query: str, params: tuple = ()) -> Any:
    with safe_cursor(query, params) as cursor:
        result_row = cursor.fetchone()
        if not result_row or len(result_row) == 0:
            return None
        return result_row[0]


def _mask_token(token: str) -> str:
    """Return a short prefix of a token that is safe to log."""
    return f"{token[:4]}..."


def _canonical_uuid(token: str) -> str | None:
    """Return the token as a canonical UUID string, or None if it is not one.

    Platform keys are stored in a UUID column. Querying with a non-UUID value
    makes Postgres raise an error that quotes the value, and that error would
    then be logged with the token in full.
    """
    try:
        return str(uuid.UUID(token))
    except ValueError:
        return None


def validate_bearer_token(token: str | None) -> bool:
    if token is None:
        app.logger.error("Authentication failed. Empty bearer token")
        return False
    key_param = _canonical_uuid(token)
    if key_param is None:
        app.logger.error("Authentication failed. Malformed bearer token")
        return False

    platform_key_table = DBTable.PLATFORM_KEY
    query = f"""
        SELECT * FROM \"{Env.DB_SCHEMA}\".{platform_key_table}
        WHERE key = %s
    """

    try:
        with safe_cursor(query, (key_param,)) as cursor:
            result_row = cursor.fetchone()
            if not result_row or len(result_row) == 0:
                app.logger.error(
                    "Authentication failed. bearer token not found %s",
                    _mask_token(key_param),
                )
                return False
            platform_key = str(result_row[1])
            is_active = bool(result_row[2])
            if not is_active:
                app.logger.error(
                    "Token is not active. Activate before using it. token %s",
                    _mask_token(key_param),
                )
                return False
            if platform_key != token:
                app.logger.error(
                    "Authentication failed. Invalid bearer token: %s",
                    _mask_token(key_param),
                )
                return False
            return True
    except Exception as e:
        app.logger.error(
            f"Error while validating bearer token: {e}",
            stack_info=True,
            exc_info=True,
        )
        return False


@platform_bp.route("/page-usage", methods=["POST"])
@authentication_middleware
def page_usage() -> Any:
    """Usage endpoint."""
    result: dict[str, Any] = {
        "status": "ERROR",
        "error": "",
        "unique_id": "",
    }
    payload: dict[Any, Any] | None = request.json
    if not payload:
        result["error"] = Env.INVALID_PAYLOAD
        return make_response(result, 400)

    bearer_token = get_token_from_auth_header(request)
    _, org_id = get_organization_from_bearer_token(bearer_token)

    page_count = payload.get("page_count", "")
    file_name = payload.get("file_name", "")
    file_size = payload.get("file_size", "")
    file_type = payload.get("file_type", "")
    run_id = payload.get("run_id", "")

    query = f"""
        INSERT INTO \"{Env.DB_SCHEMA}\".{DBTable.PAGE_USAGE} (id, organization_id,
        pages_processed, file_name, file_size, file_type, run_id, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    """
    usage_id = uuid.uuid4()
    current_time = datetime.now()
    params = (
        usage_id,
        org_id,
        page_count,
        file_name,
        file_size,
        file_type,
        run_id,
        current_time,
    )

    try:
        with db.atomic():
            db.execute_sql(query, params)
            app.logger.info("Page usage recorded with id %s for %s", usage_id, org_id)
            result["status"] = "OK"
            result["unique_id"] = usage_id

            # Cloud-only: Handle subscription usage via plugin
            usage_plugin = PluginManager().get_plugin("subscription_usage")
            if usage_plugin:
                try:
                    handler = usage_plugin["entrypoint_cls"]()
                    handler.handle_subscription_usage(
                        org_id=org_id,
                        page_count=page_count,
                        run_id=run_id,
                        current_time=current_time,
                    )
                except Exception as e:
                    app.logger.exception(f"Error from subscription usage plugin: {e}")

            return make_response(result, 200)
    except Exception as e:
        app.logger.exception(f"Error while creating page usage entry: {e}")
        result["error"] = "Internal Server Error"
        return make_response(result, 500)


@platform_bp.route("/usage", methods=["POST"])
@authentication_middleware
def usage() -> Any:
    """Usage endpoint.
    Sample Usage:
    curl -X POST  http://localhost:3001/usage \
    -H "Authorization: 0xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx" \
    -H "Content-Type: application/json" \
    -d '{
            "workflow_id": "test",
            "execution_id": "test",
            ....
        }'
    """
    result: dict[str, Any] = {
        "status": "ERROR",
        "error": "",
        "unique_id": "",
    }
    payload: dict[Any, Any] | None = request.json
    if not payload:
        result["error"] = Env.INVALID_PAYLOAD
        return make_response(result, 400)
    bearer_token = get_token_from_auth_header(request)
    organization_uid, org_id = get_organization_from_bearer_token(bearer_token)
    workflow_id = payload.get("workflow_id")
    execution_id = payload.get("execution_id", "")
    adapter_instance_id = payload.get("adapter_instance_id", "")
    run_id = payload.get("run_id")
    usage_type = payload.get("usage_type", "")
    llm_usage_reason = payload.get("llm_usage_reason", "")
    model_name = payload.get("model_name", "")
    embedding_tokens = payload.get("embedding_tokens", 0)
    prompt_tokens = payload.get("prompt_tokens", 0)
    completion_tokens = payload.get("completion_tokens", 0)
    total_tokens = payload.get("total_tokens", 0)
    cost_in_dollars = payload.get("cost_in_dollars", 0.0)
    usage_id = uuid.uuid4()
    current_time = datetime.now()
    query = f"""
        INSERT INTO \"{Env.DB_SCHEMA}\".{DBTable.TOKEN_USAGE} (
        id, organization_id, workflow_id,
        execution_id, adapter_instance_id, run_id, usage_type,
        llm_usage_reason, model_name, embedding_tokens, prompt_tokens,
        completion_tokens, total_tokens, cost_in_dollars, created_at, modified_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """
    usage_id = uuid.uuid4()
    current_time = datetime.now()
    params = (
        usage_id,
        organization_uid,
        workflow_id,
        execution_id,
        adapter_instance_id,
        run_id,
        usage_type,
        llm_usage_reason,
        model_name,
        embedding_tokens,
        prompt_tokens,
        completion_tokens,
        total_tokens,
        cost_in_dollars,
        current_time,
        current_time,
    )

    try:
        with db.atomic() as transaction:
            db.execute_sql(query, params)
            transaction.commit()
            app.logger.info("Adapter usage recorded with id %s for %s", usage_id, org_id)
            result["status"] = "OK"
            result["unique_id"] = usage_id
            return make_response(result, 200)
    except Exception as e:
        app.logger.exception(f"Error while creating usage entry: {e}")
        result["error"] = "Internal Server Error"
        return make_response(result, 500)


@platform_bp.route("/platform_details", methods=["GET"])
@authentication_middleware
def platform_details() -> Any:
    """Fetch details associated with the platform. This uses the authenticated
    request to obtain details related to the platform key.

    Sample Usage:
    curl -X GET
    -H "Authorization: 0xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
    http://localhost:3001/platform_details
    """
    result: dict[str, Any] = {"status": "ERROR", "error": ""}
    bearer_token = get_token_from_auth_header(request)
    _, organization_id = get_organization_from_bearer_token(bearer_token)
    if not organization_id:
        result["error"] = Env.INVALID_ORGANIZATOIN
        return result, 403
    platform_details = {"organization_id": organization_id}
    result = {"status": "OK", "details": platform_details}
    return result, 200


@platform_bp.route("/cache", methods=["POST", "GET", "DELETE"])
@authentication_middleware
def cache() -> Any:
    """Cache endpoint.

    Sample Usage:
    curl -X POST  http://localhost:3001/cache \
    -H "Authorization: 0xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx" \
    -H "Content-Type: application/json" \
    -d '{"key": "key1", "value": "value1"}'

    curl -X GET
    -H "Authorization: 0xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
    http://localhost:3001/cache?key=key1
    """
    bearer_token = get_token_from_auth_header(request)
    _, account_id = get_organization_from_bearer_token(bearer_token)

    # Use shared Redis connection pool
    r = get_redis_client()

    if request.method == "POST":
        payload: dict[Any, Any] | None = request.json
        if not payload:
            return Env.BAD_REQUEST, 400
        key = payload.get("key")
        value = payload.get("value")
        if key is None or value is None:
            return Env.BAD_REQUEST, 400
        try:
            redis_key = f"{account_id}:{key}"
            r.set(redis_key, value)
        except Exception as e:
            raise APIError(message=f"Error while caching data: {e}") from e
    elif request.method == "GET":
        key = request.args.get("key")
        try:
            redis_key = f"{account_id}:{key}"
            app.logger.info(f"Getting cached data for key: {redis_key}")
            value = r.get(redis_key)
            if value is None:
                return "Not Found", 404
            return value, 200
        except Exception as e:
            raise APIError(message=f"Error while getting cached data: {e}") from e
    elif request.method == "DELETE":
        key = request.args.get("key")
        try:
            redis_key = f"{account_id}:{key}"
            app.logger.info(f"Deleting cached data for key: {redis_key}")
            r.delete(redis_key)
            return "OK", 200
        except Exception as e:
            raise APIError(message=f"Error while deleting cached data: {e}") from e
    else:
        raise APIError(message="Method Not Allowed", code=405)

    return "OK", 200


@platform_bp.route("/adapter_instance", methods=["GET"])
@authentication_middleware
def adapter_instance() -> Any:
    """Fetch Adapter instance.

    Sample Usage:
    curl -X GET
    -H "Authorization: 0xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
    http://localhost:3001/db/adapter_instance/adapter_instance_id=id1
    """
    bearer_token = get_token_from_auth_header(request)
    organization_uid, organization_id = get_organization_from_bearer_token(bearer_token)
    if not organization_id:
        return Env.INVALID_ORGANIZATOIN, 403

    adapter_instance_id = request.args.get("adapter_instance_id")

    try:
        data_dict = AdapterInstanceRequestHelper.get_adapter_instance_from_db(
            organization_id=organization_id,
            adapter_instance_id=adapter_instance_id,
            organization_uid=organization_uid,
        )

        f: Fernet = Fernet(Env.ENCRYPTION_KEY.encode("utf-8"))

        data_dict["adapter_metadata"] = json.loads(
            f.decrypt(bytes(data_dict.pop("adapter_metadata_b")).decode("utf-8"))
        )

        return jsonify(data_dict)
    except InvalidToken:
        msg = (
            "Platform encryption key for storing adapter credentials has "
            "changed! All adapters are inaccessible. Please inform "
            "the platform admin immediately."
        )
        app.logger.error(
            f"Error while getting db adapter settings for: "
            f"{adapter_instance_id}, Error: {msg}"
        )
        raise APIError(message=msg, code=403)
    except APIError:
        # Already carries its own status and user-facing message (adapter not
        # found, adapter deprecated); re-wrapping would report it as a 500 and
        # log a traceback for what is a client-side condition.
        raise
    except Exception as e:
        msg = f"Error while getting db adapter settings for {adapter_instance_id}: {e}"
        raise APIError(message=msg)


@platform_bp.route("/platform_model", methods=["GET"])
@authentication_middleware
def platform_model() -> Any:
    """Serve one Unstract-funded model config by role.

    Needs the org bearer (as for /adapter_instance) and the caller key header, so
    an org platform key, which customers can see, never unlocks these configs.
    """
    bearer_token = get_token_from_auth_header(request)
    _, organization_id = get_organization_from_bearer_token(bearer_token)
    if not organization_id:
        return Env.INVALID_ORGANIZATOIN, 403

    not_configured = (jsonify({"error": PLATFORM_MODELS_NOT_CONFIGURED}), 404)
    if not Env.PLATFORM_MODELS or not Env.PLATFORM_MODELS_CALLER_KEY:
        return not_configured

    supplied = request.headers.get(PLATFORM_MODELS_CALLER_HEADER, "")
    if not hmac.compare_digest(
        supplied.encode("utf-8"), Env.PLATFORM_MODELS_CALLER_KEY.encode("utf-8")
    ):
        return (
            jsonify({"error": f"Missing or invalid {PLATFORM_MODELS_CALLER_HEADER}"}),
            403,
        )

    role = request.args.get("role", "")
    if role not in PLATFORM_MODEL_ROLES:
        return jsonify({"error": "Unknown platform model role"}), 400

    try:
        config = json.loads(Env.PLATFORM_MODELS)
    except ValueError:
        app.logger.error("PLATFORM_MODELS is not valid JSON")
        return not_configured
    role_config = config.get(role) if isinstance(config, dict) else None
    if not role_config:
        app.logger.info(f"Platform model role '{role}' not configured")
        return not_configured

    app.logger.info(f"Serving platform model role '{role}' to org {organization_id}")
    return jsonify(role_config)


@platform_bp.route("/custom_tool_instance", methods=["GET"])
@authentication_middleware
def custom_tool_instance() -> Any:
    """Fetching exported custom tool instance.

    Sample Usage:
    curl -X GET
    -H "Authorization: 0xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
    http://localhost:3001/db/custom_tool_instance/prompt_registry_id=id1
    """
    bearer_token = get_token_from_auth_header(request)
    _, organization_id = get_organization_from_bearer_token(bearer_token)
    if not organization_id:
        return Env.INVALID_ORGANIZATOIN, 403

    prompt_registry_id = request.args.get("prompt_registry_id")

    try:
        data_dict = PromptStudioRequestHelper.get_prompt_instance_from_db(
            organization_id=organization_id,
            prompt_registry_id=prompt_registry_id,
        )
        return jsonify(data_dict)
    except APIError:
        # Let APIError propagate naturally
        raise
    except Exception as e:
        # Wrap other exceptions
        msg = (
            f"Error while getting data for Prompt Studio project "
            f"{prompt_registry_id}: {e}"
        )
        raise APIError(message=msg) from e


@platform_bp.route("/agentic_tool_instance", methods=["GET"])
@authentication_middleware
def agentic_tool_instance() -> Any:
    """Fetching exported agentic tool instance.

    Sample Usage:
    curl -X GET
    -H "Authorization: 0xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
    http://localhost:3001/db/agentic_tool_instance/agentic_registry_id=id1
    """
    bearer_token = get_token_from_auth_header(request)
    _, organization_id = get_organization_from_bearer_token(bearer_token)
    if not organization_id:
        return Env.INVALID_ORGANIZATOIN, 403

    agentic_registry_id = request.args.get("agentic_registry_id")
    if not agentic_registry_id:
        raise APIError(message="agentic_registry_id is required", code=400)

    try:
        data_dict = PromptStudioRequestHelper.get_agentic_instance_from_db(
            organization_id=organization_id,
            agentic_registry_id=agentic_registry_id,
        )
        return jsonify(data_dict)
    except APIError:
        # Let APIError propagate naturally
        raise
    except Exception as e:
        # Wrap other exceptions
        msg = (
            f"Error while getting data for Agentic Studio project "
            f"{agentic_registry_id}: {e}"
        )
        raise APIError(message=msg) from e


@platform_bp.route("/llm_profile_instance", methods=["GET"])
@authentication_middleware
def llm_profile_instance() -> Any:
    """Fetching llm profile instance."""
    bearer_token = get_token_from_auth_header(request)
    _, organization_id = get_organization_from_bearer_token(bearer_token)
    if not organization_id:
        return Env.INVALID_ORGANIZATOIN, 403
    llm_profile_id = request.args.get("llm_profile_id")
    if not llm_profile_id:
        raise APIError(message="llm_profile_id is required", code=400)
    try:
        data_dict = PromptStudioRequestHelper.get_llm_profile_instance_from_db(
            organization_id=organization_id,
            llm_profile_id=llm_profile_id,
        )
        return jsonify(data_dict)
    except APIError:
        # Let APIError propagate naturally
        raise
    except Exception as e:
        # Wrap other exceptions
        msg = f"Error while getting data for LLM profile {llm_profile_id}: {e}"
        raise APIError(message=msg) from e
