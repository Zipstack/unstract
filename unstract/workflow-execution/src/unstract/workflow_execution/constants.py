class StepExecution:
    CACHE_EXP_START_SEC = 86400  # 1 Day
    WAIT_FOR_NEXT_TRIGGER = 10800  # 3 Hrs


class ToolRuntimeVariable:
    WORKFLOW_EXECUTION_DIR_PREFIX = "WORKFLOW_EXECUTION_DIR_PREFIX"
    API_EXECUTION_DIR_PREFIX = "API_EXECUTION_DIR_PREFIX"


class WorkflowFileType:
    SOURCE = "SOURCE"
    INFILE = "INFILE"
    METADATA_JSON = "METADATA.json"


class MetaDataKey:
    SOURCE_NAME = "source_name"
    SOURCE_HASH = "source_hash"
    WORKFLOW_ID = "workflow_id"
    EXECUTION_ID = "execution_id"
    FILE_EXECUTION_ID = "file_execution_id"
    ORGANIZATION_ID = "organization_id"
    TOOL_METADATA = "tool_metadata"
    TAGS = "tags"
    LLM_PROFILE_ID = "llm_profile_id"
    TOTAL_ELAPSED_TIME = "total_elapsed_time"
    WORKFLOW_START_TIME = "workflow_start_time"
    USER_DATA = "user_data"
    CUSTOM_DATA = "custom_data"


class ToolMetadataKey:
    OUTPUT_TYPE = "output_type"
    TOOL_NAME = "tool_name"
    ELAPSED_TIME = "elapsed_time"


class ToolOutputType:
    TXT = "TXT"
    JSON = "JSON"
