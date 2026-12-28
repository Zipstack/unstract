# Fields each schema fixture shows

## adapter embedding1/azure

### defaults

- adapter_name: text *
- model: text *
- deployment_name: text *
- api_key: secret *
- api_version: text *
- azure_endpoint: url *
- dimensions: number
- max_retries: number
- timeout: number

## adapter embedding1/bedrock

### defaults

- adapter_name: text *
- model: text *
- region_name: text *
- max_retries: number
- timeout: number
- auth_type: choice
- aws_access_key_id: secret *
- aws_secret_access_key: secret *

### auth_type = access_keys

- adapter_name: text *
- model: text *
- region_name: text *
- max_retries: number
- timeout: number
- auth_type: choice
- aws_access_key_id: secret *
- aws_secret_access_key: secret *

### auth_type = iam_role

- adapter_name: text *
- model: text *
- region_name: text *
- max_retries: number
- timeout: number
- auth_type: choice

### auth_type = bearer_token

- adapter_name: text *
- model: text *
- region_name: text *
- max_retries: number
- timeout: number
- auth_type: choice
- aws_bearer_token: secret *

## adapter embedding1/custom_openai

### defaults

- adapter_name: text *
- model: text *
- api_key: secret
- api_base: url *
- max_retries: number
- timeout: number

## adapter embedding1/gemini

### defaults

- adapter_name: text *
- model: text *
- api_key: secret *
- timeout: number

## adapter embedding1/mistral

### defaults

- adapter_name: text *
- model: text *
- api_key: secret *
- timeout: number

## adapter embedding1/nvidia_build

### defaults

- adapter_name: text *
- model: text *
- api_key: secret *
- api_base: url
- max_retries: number
- timeout: number

## adapter embedding1/ollama

### defaults

- adapter_name: text *
- model_name: text *
- base_url: text *
- max_retries: number

## adapter embedding1/openai

### defaults

- adapter_name: text *
- model: text
- api_key: secret *
- api_base: url
- dimensions: number
- max_retries: number
- timeout: number

## adapter embedding1/vertexai

### defaults

- adapter_name: text *
- json_credentials: text *
- model: text *
- project: text *
- location: text
- embed_mode: choice
- max_retries: number

### embed_mode = default

- adapter_name: text *
- json_credentials: text *
- model: text *
- project: text *
- location: text
- embed_mode: choice
- max_retries: number

### embed_mode = classification

- adapter_name: text *
- json_credentials: text *
- model: text *
- project: text *
- location: text
- embed_mode: choice
- max_retries: number

### embed_mode = clustering

- adapter_name: text *
- json_credentials: text *
- model: text *
- project: text *
- location: text
- embed_mode: choice
- max_retries: number

### embed_mode = similarity

- adapter_name: text *
- json_credentials: text *
- model: text *
- project: text *
- location: text
- embed_mode: choice
- max_retries: number

### embed_mode = retrieval

- adapter_name: text *
- json_credentials: text *
- model: text *
- project: text *
- location: text
- embed_mode: choice
- max_retries: number

## adapter llm1/anthropic

### defaults

- adapter_name: text *
- model: text *
- api_key: secret *
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_thinking: boolean
- enable_extended_context: boolean

### enable_streaming = false

- adapter_name: text *
- model: text *
- api_key: secret *
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_thinking: boolean
- enable_extended_context: boolean

### enable_thinking = true

- adapter_name: text *
- model: text *
- api_key: secret *
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_thinking: boolean
- enable_extended_context: boolean
- budget_tokens: number *

### enable_extended_context = true

- adapter_name: text *
- model: text *
- api_key: secret *
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_thinking: boolean
- enable_extended_context: boolean

## adapter llm1/anyscale

### defaults

- adapter_name: text *
- model: text
- additional_kwargs: text
- api_base: url
- api_key: secret *
- max_tokens: number
- max_retries: number
- enable_streaming: boolean

### enable_streaming = false

- adapter_name: text *
- model: text
- additional_kwargs: text
- api_base: url
- api_key: secret *
- max_tokens: number
- max_retries: number
- enable_streaming: boolean

## adapter llm1/azure

### defaults

- adapter_name: text *
- model: text
- deployment_name: text *
- api_key: secret *
- api_version: text
- azure_endpoint: url *
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean

### enable_streaming = false

- adapter_name: text *
- model: text
- deployment_name: text *
- api_key: secret *
- api_version: text
- azure_endpoint: url *
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean

### enable_reasoning = true

- adapter_name: text *
- model: text
- deployment_name: text *
- api_key: secret *
- api_version: text
- azure_endpoint: url *
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean
- reasoning_effort: choice *

## adapter llm1/azure_ai

### defaults

- adapter_name: text *
- api_key: secret *
- api_base: url *
- model: text
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean

### enable_streaming = false

- adapter_name: text *
- api_key: secret *
- api_base: url *
- model: text
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean

## adapter llm1/bedrock

### defaults

- adapter_name: text *
- model: text *
- model_id: text
- auth_type: choice
- aws_access_key_id: secret *
- aws_secret_access_key: secret *
- aws_profile_name: text
- region_name: text *
- enable_thinking: boolean
- guardrail_identifier: text
- guardrail_version: text
- guardrail_trace: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean

Once filled:

- adapter_name: text *
- model: text *
- model_id: text
- auth_type: choice
- aws_access_key_id: secret *
- aws_secret_access_key: secret *
- aws_profile_name: text
- region_name: text *
- enable_thinking: boolean
- guardrail_identifier: text
- guardrail_version: text *
- guardrail_trace: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean

### auth_type = access_keys

- adapter_name: text *
- model: text *
- model_id: text
- auth_type: choice
- aws_access_key_id: secret *
- aws_secret_access_key: secret *
- aws_profile_name: text
- region_name: text *
- enable_thinking: boolean
- guardrail_identifier: text
- guardrail_version: text
- guardrail_trace: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean

Once filled:

- adapter_name: text *
- model: text *
- model_id: text
- auth_type: choice
- aws_access_key_id: secret *
- aws_secret_access_key: secret *
- aws_profile_name: text
- region_name: text *
- enable_thinking: boolean
- guardrail_identifier: text
- guardrail_version: text *
- guardrail_trace: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean

### auth_type = iam_role

- adapter_name: text *
- model: text *
- model_id: text
- auth_type: choice
- aws_profile_name: text
- region_name: text *
- enable_thinking: boolean
- guardrail_identifier: text
- guardrail_version: text
- guardrail_trace: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean

Once filled:

- adapter_name: text *
- model: text *
- model_id: text
- auth_type: choice
- aws_profile_name: text
- region_name: text *
- enable_thinking: boolean
- guardrail_identifier: text
- guardrail_version: text *
- guardrail_trace: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean

### auth_type = bearer_token

- adapter_name: text *
- model: text *
- model_id: text
- auth_type: choice
- aws_bearer_token: secret *
- aws_profile_name: text
- region_name: text *
- enable_thinking: boolean
- guardrail_identifier: text
- guardrail_version: text
- guardrail_trace: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean

Once filled:

- adapter_name: text *
- model: text *
- model_id: text
- auth_type: choice
- aws_bearer_token: secret *
- aws_profile_name: text
- region_name: text *
- enable_thinking: boolean
- guardrail_identifier: text
- guardrail_version: text *
- guardrail_trace: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean

### enable_thinking = true

- adapter_name: text *
- model: text *
- model_id: text
- auth_type: choice
- aws_access_key_id: secret *
- aws_secret_access_key: secret *
- aws_profile_name: text
- region_name: text *
- enable_thinking: boolean
- guardrail_identifier: text
- guardrail_version: text
- guardrail_trace: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- budget_tokens: number

Once filled:

- adapter_name: text *
- model: text *
- model_id: text
- auth_type: choice
- aws_access_key_id: secret *
- aws_secret_access_key: secret *
- aws_profile_name: text
- region_name: text *
- enable_thinking: boolean
- guardrail_identifier: text
- guardrail_version: text *
- guardrail_trace: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- budget_tokens: number

### guardrail_trace = enabled

- adapter_name: text *
- model: text *
- model_id: text
- auth_type: choice
- aws_access_key_id: secret *
- aws_secret_access_key: secret *
- aws_profile_name: text
- region_name: text *
- enable_thinking: boolean
- guardrail_identifier: text
- guardrail_version: text
- guardrail_trace: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean

Once filled:

- adapter_name: text *
- model: text *
- model_id: text
- auth_type: choice
- aws_access_key_id: secret *
- aws_secret_access_key: secret *
- aws_profile_name: text
- region_name: text *
- enable_thinking: boolean
- guardrail_identifier: text
- guardrail_version: text *
- guardrail_trace: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean

### guardrail_trace = disabled

- adapter_name: text *
- model: text *
- model_id: text
- auth_type: choice
- aws_access_key_id: secret *
- aws_secret_access_key: secret *
- aws_profile_name: text
- region_name: text *
- enable_thinking: boolean
- guardrail_identifier: text
- guardrail_version: text
- guardrail_trace: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean

Once filled:

- adapter_name: text *
- model: text *
- model_id: text
- auth_type: choice
- aws_access_key_id: secret *
- aws_secret_access_key: secret *
- aws_profile_name: text
- region_name: text *
- enable_thinking: boolean
- guardrail_identifier: text
- guardrail_version: text *
- guardrail_trace: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean

### enable_streaming = false

- adapter_name: text *
- model: text *
- model_id: text
- auth_type: choice
- aws_access_key_id: secret *
- aws_secret_access_key: secret *
- aws_profile_name: text
- region_name: text *
- enable_thinking: boolean
- guardrail_identifier: text
- guardrail_version: text
- guardrail_trace: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean

Once filled:

- adapter_name: text *
- model: text *
- model_id: text
- auth_type: choice
- aws_access_key_id: secret *
- aws_secret_access_key: secret *
- aws_profile_name: text
- region_name: text *
- enable_thinking: boolean
- guardrail_identifier: text
- guardrail_version: text *
- guardrail_trace: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean

## adapter llm1/custom_openai

### defaults

- adapter_name: text *
- api_key: secret
- model: text
- api_base: url *
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean

### enable_streaming = false

- adapter_name: text *
- api_key: secret
- model: text
- api_base: url *
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean

### enable_reasoning = true

- adapter_name: text *
- api_key: secret
- model: text
- api_base: url *
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean
- reasoning_effort: choice *

## adapter llm1/gemini

### defaults

- adapter_name: text *
- api_key: secret *
- model: text *
- temperature: number
- max_tokens: number
- timeout: number
- enable_streaming: boolean
- max_retries: number
- enable_thinking: boolean

### enable_streaming = false

- adapter_name: text *
- api_key: secret *
- model: text *
- temperature: number
- max_tokens: number
- timeout: number
- enable_streaming: boolean
- max_retries: number
- enable_thinking: boolean

### enable_thinking = true

- adapter_name: text *
- api_key: secret *
- model: text *
- temperature: number
- max_tokens: number
- timeout: number
- enable_streaming: boolean
- max_retries: number
- enable_thinking: boolean
- budget_tokens: number *

## adapter llm1/minimax

### defaults

- adapter_name: text *
- api_key: secret *
- model: text *
- api_base: url
- service_tier: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_thinking: boolean

### service_tier = standard

- adapter_name: text *
- api_key: secret *
- model: text *
- api_base: url
- service_tier: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_thinking: boolean

### service_tier = priority

- adapter_name: text *
- api_key: secret *
- model: text *
- api_base: url
- service_tier: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_thinking: boolean

### enable_streaming = false

- adapter_name: text *
- api_key: secret *
- model: text *
- api_base: url
- service_tier: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_thinking: boolean

### enable_thinking = true

- adapter_name: text *
- api_key: secret *
- model: text *
- api_base: url
- service_tier: choice
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_thinking: boolean

## adapter llm1/mistral

### defaults

- adapter_name: text *
- model: text *
- api_key: secret *
- max_retries: number
- max_tokens: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean

### enable_streaming = false

- adapter_name: text *
- model: text *
- api_key: secret *
- max_retries: number
- max_tokens: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean

### enable_reasoning = true

- adapter_name: text *
- model: text *
- api_key: secret *
- max_retries: number
- max_tokens: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean
- reasoning_effort: choice *

## adapter llm1/nvidia_build

### defaults

- adapter_name: text *
- api_key: secret *
- model: text *
- api_base: url
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean

### enable_streaming = false

- adapter_name: text *
- api_key: secret *
- model: text *
- api_base: url
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean

### enable_reasoning = true

- adapter_name: text *
- api_key: secret *
- model: text *
- api_base: url
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean
- reasoning_effort: choice *

## adapter llm1/ollama

### defaults

- adapter_name: text *
- model: text *
- base_url: text *
- max_tokens: number
- temperature: number
- context_window: number
- max_retries: number
- enable_streaming: boolean
- request_timeout: number
- json_mode: boolean

### enable_streaming = false

- adapter_name: text *
- model: text *
- base_url: text *
- max_tokens: number
- temperature: number
- context_window: number
- max_retries: number
- enable_streaming: boolean
- request_timeout: number
- json_mode: boolean

### json_mode = true

- adapter_name: text *
- model: text *
- base_url: text *
- max_tokens: number
- temperature: number
- context_window: number
- max_retries: number
- enable_streaming: boolean
- request_timeout: number
- json_mode: boolean

## adapter llm1/openai

### defaults

- adapter_name: text *
- api_key: secret *
- model: text
- api_base: url *
- api_version: text
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean

### enable_streaming = false

- adapter_name: text *
- api_key: secret *
- model: text
- api_base: url *
- api_version: text
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean

### enable_reasoning = true

- adapter_name: text *
- api_key: secret *
- model: text
- api_base: url *
- api_version: text
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean
- reasoning_effort: choice *

## adapter llm1/openrouter

### defaults

- adapter_name: text *
- api_key: secret *
- model: text *
- api_base: url
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean

### enable_streaming = false

- adapter_name: text *
- api_key: secret *
- model: text *
- api_base: url
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean

### enable_reasoning = true

- adapter_name: text *
- api_key: secret *
- model: text *
- api_base: url
- max_tokens: number
- max_retries: number
- timeout: number
- enable_streaming: boolean
- enable_reasoning: boolean
- reasoning_effort: choice *

## adapter llm1/vertex_ai

### defaults

- adapter_name: text *
- json_credentials: text *
- model: text *
- project: text *
- location: text
- max_retries: number
- enable_streaming: boolean
- max_tokens: number
- safety_settings: object
- safety_settings.dangerous_content: choice
- safety_settings.hate_speech: choice
- safety_settings.harassment: choice
- safety_settings.sexual_content: choice
- safety_settings.other: choice
- enable_thinking: boolean

### enable_streaming = false

- adapter_name: text *
- json_credentials: text *
- model: text *
- project: text *
- location: text
- max_retries: number
- enable_streaming: boolean
- max_tokens: number
- safety_settings: object
- safety_settings.dangerous_content: choice
- safety_settings.hate_speech: choice
- safety_settings.harassment: choice
- safety_settings.sexual_content: choice
- safety_settings.other: choice
- enable_thinking: boolean

### enable_thinking = true

- adapter_name: text *
- json_credentials: text *
- model: text *
- project: text *
- location: text
- max_retries: number
- enable_streaming: boolean
- max_tokens: number
- safety_settings: object
- safety_settings.dangerous_content: choice
- safety_settings.hate_speech: choice
- safety_settings.harassment: choice
- safety_settings.sexual_content: choice
- safety_settings.other: choice
- enable_thinking: boolean
- budget_tokens: number *

## adapter ocr/google_document_ai

### defaults

- adapter_name: text *
- url: url *
- credentials: text *

## adapter vectordb/milvus

### defaults

- adapter_name: text *
- uri: url *
- token: secret

## adapter vectordb/no_op

### defaults

- adapter_name: text *
- wait_time: number *

## adapter vectordb/pinecone

### defaults

- adapter_name: text *
- api_key: secret *
- spec: choice *
- cloud: text *
- region: text *

### spec = pod

- adapter_name: text *
- api_key: secret *
- spec: choice *
- environment: text *
- replicas: text
- shards: text
- pods: text
- pod_type: text

### spec = serverless

- adapter_name: text *
- api_key: secret *
- spec: choice *
- cloud: text *
- region: text *

## adapter vectordb/postgres

### defaults

- adapter_name: text *
- database: text *
- host: text *
- port: number *
- user: text *
- password: secret *
- enable_ssl: boolean

### enable_ssl = false

- adapter_name: text *
- database: text *
- host: text *
- port: number *
- user: text *
- password: secret *
- enable_ssl: boolean

## adapter vectordb/qdrant

### defaults

- adapter_name: text *
- url: text *
- api_key: secret

## adapter vectordb/supabase

### defaults

- adapter_name: text *
- database: text *
- host: text *
- port: number *
- user: text *
- password: secret *

## adapter vectordb/weaviate

### defaults

- adapter_name: text *
- url: url *
- api_key: secret

## adapter x2text/llama_parse

### defaults

- adapter_name: text
- api_key: secret *
- base_url: url
- result_type: choice
- verbose: boolean

### result_type = text

- adapter_name: text
- api_key: secret *
- base_url: url
- result_type: choice
- verbose: boolean

### result_type = markdown

- adapter_name: text
- api_key: secret *
- base_url: url
- result_type: choice
- verbose: boolean

### verbose = false

- adapter_name: text
- api_key: secret *
- base_url: url
- result_type: choice
- verbose: boolean

## adapter x2text/llm_whisperer_v2

### defaults

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### mode = native_text

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### mode = low_cost

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text
- median_filter_size: number *
- gaussian_blur_radius: number *

### mode = high_quality

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### mode = form

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### mode = table

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### output_mode = layout_preserving

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### output_mode = text

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### output_mode = image

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### line_splitter_strategy = left-priority

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### line_splitter_strategy = mid-priority

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### line_splitter_strategy = right-priority

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### mark_vertical_lines = true

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### mark_horizontal_lines = true

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

## adapter x2text/llm_whisperer_v2 (oss, image mode filtered)

### defaults

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### mode = native_text

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### mode = low_cost

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text
- median_filter_size: number *
- gaussian_blur_radius: number *

### mode = high_quality

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### mode = form

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### mode = table

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### output_mode = layout_preserving

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### output_mode = text

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### line_splitter_strategy = left-priority

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### line_splitter_strategy = mid-priority

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### line_splitter_strategy = right-priority

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### mark_vertical_lines = true

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

### mark_horizontal_lines = true

- adapter_name: text *
- url: url *
- unstract_key: secret *
- mode: choice
- output_mode: choice
- line_splitter_tolerance: number
- line_splitter_strategy: choice
- horizontal_stretch_factor: number
- pages_to_extract: text
- page_seperator: text
- mark_vertical_lines: boolean
- mark_horizontal_lines: boolean
- tag: text
- use_webhook: text
- webhook_metadata: text

## adapter x2text/no_op

### defaults

- adapter_name: text *
- wait_time: number *

## adapter x2text/unstructured_community

### defaults

- adapter_name: text *
- url: url *

## adapter x2text/unstructured_enterprise

### defaults

- adapter_name: text *
- url: url *
- api_key: secret *

## connector databases/bigquery

### defaults

- connectorName: text *
- json_credentials: secret *

## connector databases/mariadb

### defaults

- connectorName: text *
- host: text *
- port: text *
- database: text *
- user: text *
- password: secret *
- sslEnabled: boolean

### sslEnabled = true

- connectorName: text *
- host: text *
- port: text *
- database: text *
- user: text *
- password: secret *
- sslEnabled: boolean

## connector databases/mssql

### defaults

- connectorName: text *
- server: text *
- port: text *
- database: text *
- user: text *
- password: secret *

## connector databases/mysql

### defaults

- connectorName: text *
- host: text *
- port: text *
- database: text *
- user: text *
- password: secret *

## connector databases/postgresql

### defaults

- connectorName: text *
- connection_url: text *

### variant Postgres URL

- connectorName: text *
- connection_url: text *

### variant Postgres Params

- connectorName: text *
- host: text *
- port: text *
- database: text *
- schema: text
- user: text *
- password: secret *

## connector databases/redshift

### defaults

- connectorName: text *
- host: text *
- port: text *
- database: text *
- schema: text
- user: text *
- password: secret *

## connector databases/snowflake

### defaults

- connectorName: text *
- user: text *
- password: secret *
- account: text *
- database: text *
- schema: text *
- warehouse: text *
- role: text *

## connector filesystems/azure_cloud_storage

### defaults

- connectorName: text *
- account_name: text *
- access_key: secret *
- bucket: text *

## connector filesystems/google_cloud_storage

### defaults

- connectorName: text *
- json_credentials: secret *
- project_id: text *

## connector filesystems/google_drive

### defaults

- connectorName: text *

## connector filesystems/minio

### defaults

- connectorName: text *
- key: text
- secret: secret
- endpoint_url: text *
- region_name: text *
- bucket: text *

## connector filesystems/sftp

### defaults

- connectorName: text *
- host: text *
- port: text *
- username: text *
- password: secret *
- user_dir: text *

## connector filesystems/sharepoint

### defaults

- connectorName: text *
- site_url: text
- drive_id: secret
- auth_type: choice

### auth_type = oauth

- connectorName: text *
- site_url: text
- drive_id: secret
- auth_type: choice

### auth_type = client_credentials

- connectorName: text *
- site_url: text
- drive_id: secret
- auth_type: choice
- client_id: text *
- tenant_id: secret *
- client_secret: secret *
- user_email: secret

## connector filesystems/zs_dropbox

### defaults

- connectorName: text *
- token: secret *

## tool-settings classify

### defaults

- classificationBins: tags *
- useCache: boolean
- LLM-1: choice *
- X2TEXT-1: choice *

### useCache = false

- classificationBins: tags *
- useCache: boolean
- LLM-1: choice *
- X2TEXT-1: choice *

### LLM-1 = 5f2b8c8e-0000-4000-8000-000000000001

- classificationBins: tags *
- useCache: boolean
- LLM-1: choice *
- X2TEXT-1: choice *

### LLM-1 = 5f2b8c8e-0000-4000-8000-000000000002

- classificationBins: tags *
- useCache: boolean
- LLM-1: choice *
- X2TEXT-1: choice *

### X2TEXT-1 = 5f2b8c8e-0000-4000-8000-000000000001

- classificationBins: tags *
- useCache: boolean
- LLM-1: choice *
- X2TEXT-1: choice *

### X2TEXT-1 = 5f2b8c8e-0000-4000-8000-000000000002

- classificationBins: tags *
- useCache: boolean
- LLM-1: choice *
- X2TEXT-1: choice *

## tool-settings text_extractor

### defaults

- X2TEXT-1: choice *

### X2TEXT-1 = 5f2b8c8e-0000-4000-8000-000000000001

- X2TEXT-1: choice *

### X2TEXT-1 = 5f2b8c8e-0000-4000-8000-000000000002

- X2TEXT-1: choice *

## tool-settings prompt-studio-export

### defaults

- challenge_llm: choice *
- enable_challenge: boolean
- summarize_as_source: boolean
- single_pass_extraction_mode: boolean
- enable_highlight: boolean
- enable_word_confidence: boolean

### challenge_llm = 5f2b8c8e-0000-4000-8000-000000000001

- challenge_llm: choice *
- enable_challenge: boolean
- summarize_as_source: boolean
- single_pass_extraction_mode: boolean
- enable_highlight: boolean
- enable_word_confidence: boolean

### challenge_llm = 5f2b8c8e-0000-4000-8000-000000000002

- challenge_llm: choice *
- enable_challenge: boolean
- summarize_as_source: boolean
- single_pass_extraction_mode: boolean
- enable_highlight: boolean
- enable_word_confidence: boolean

### enable_challenge = true

- challenge_llm: choice *
- enable_challenge: boolean
- summarize_as_source: boolean
- single_pass_extraction_mode: boolean
- enable_highlight: boolean
- enable_word_confidence: boolean

### summarize_as_source = true

- challenge_llm: choice *
- enable_challenge: boolean
- summarize_as_source: boolean
- single_pass_extraction_mode: boolean
- enable_highlight: boolean
- enable_word_confidence: boolean

### single_pass_extraction_mode = true

- challenge_llm: choice *
- enable_challenge: boolean
- summarize_as_source: boolean
- single_pass_extraction_mode: boolean
- enable_highlight: boolean
- enable_word_confidence: boolean

### enable_highlight = true

- challenge_llm: choice *
- enable_challenge: boolean
- summarize_as_source: boolean
- single_pass_extraction_mode: boolean
- enable_highlight: boolean
- enable_word_confidence: boolean

### enable_word_confidence = true

- challenge_llm: choice *
- enable_challenge: boolean
- summarize_as_source: boolean
- single_pass_extraction_mode: boolean
- enable_highlight: boolean
- enable_word_confidence: boolean

## workflow-endpoint dest/db

### defaults

- table: text *
- includeAgent: boolean *
- agentName: choice
- includeTimestamp: boolean *
- filePath: text
- executionId: text
- columnMode: choice *
- singleColumnName: text

### includeAgent = true

- table: text *
- includeAgent: boolean *
- agentName: choice
- includeTimestamp: boolean *
- filePath: text
- executionId: text
- columnMode: choice *
- singleColumnName: text

### agentName = Unstract/DBWriter

- table: text *
- includeAgent: boolean *
- agentName: choice
- includeTimestamp: boolean *
- filePath: text
- executionId: text
- columnMode: choice *
- singleColumnName: text

### includeTimestamp = true

- table: text *
- includeAgent: boolean *
- agentName: choice
- includeTimestamp: boolean *
- filePath: text
- executionId: text
- columnMode: choice *
- singleColumnName: text

### columnMode = Write JSON to a single column

- table: text *
- includeAgent: boolean *
- agentName: choice
- includeTimestamp: boolean *
- filePath: text
- executionId: text
- columnMode: choice *
- singleColumnName: text

## workflow-endpoint dest/file

### defaults

- outputFolder: text *

## workflow-endpoint src/api

### defaults

- fileExtensions: multi-choice

## workflow-endpoint src/file

### defaults

- folders: tags
- processSubDirectories: boolean
- fileExtensions: multi-choice
- maxFiles: number
- fileProcessingOrder: choice
- fileReprocessingHandling: choice

### processSubDirectories = false

- folders: tags
- processSubDirectories: boolean
- fileExtensions: multi-choice
- maxFiles: number
- fileProcessingOrder: choice
- fileReprocessingHandling: choice

### fileProcessingOrder = unordered

- folders: tags
- processSubDirectories: boolean
- fileExtensions: multi-choice
- maxFiles: number
- fileProcessingOrder: choice
- fileReprocessingHandling: choice

### fileProcessingOrder = oldest_first

- folders: tags
- processSubDirectories: boolean
- fileExtensions: multi-choice
- maxFiles: number
- fileProcessingOrder: choice
- fileReprocessingHandling: choice

### fileProcessingOrder = newest_first

- folders: tags
- processSubDirectories: boolean
- fileExtensions: multi-choice
- maxFiles: number
- fileProcessingOrder: choice
- fileReprocessingHandling: choice

### fileReprocessingHandling = skip_duplicates

- folders: tags
- processSubDirectories: boolean
- fileExtensions: multi-choice
- maxFiles: number
- fileProcessingOrder: choice
- fileReprocessingHandling: choice

### fileReprocessingHandling = reprocess_after_interval

- folders: tags
- processSubDirectories: boolean
- fileExtensions: multi-choice
- maxFiles: number
- fileProcessingOrder: choice
- fileReprocessingHandling: choice
- reprocessInterval: number *
- intervalUnit: choice *
