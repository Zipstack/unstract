from unstract.sdk1.adapters.base1 import OllamaLLMParameters


def _validate(**overrides):
    metadata = {
        "model": "llama3.1",
        "base_url": "http://localhost:11434",
        **overrides,
    }
    return OllamaLLMParameters.validate(metadata)


def test_context_window_is_forwarded_as_num_ctx():
    validated = _validate(context_window=8192)

    assert validated["model"] == "ollama_chat/llama3.1"
    assert validated["num_ctx"] == 8192
    assert "context_window" not in validated


def test_explicit_num_ctx_takes_precedence():
    validated = _validate(context_window=8192, num_ctx=4096)

    assert validated["num_ctx"] == 4096


def test_missing_context_window_does_not_add_num_ctx():
    validated = _validate()

    assert "num_ctx" not in validated
