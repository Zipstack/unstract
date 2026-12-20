"""Bedrock Cohere embeddings honour the adapter timeout.

litellm dropped ``timeout`` on this path before 1.110 and sdk1 carried a
monkey-patch for it (https://github.com/BerriAI/litellm/issues/14635). This
runs unpatched litellm, so an upgrade that loses the timeout again fails here.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import httpx
import litellm
import pytest
from litellm.llms.custom_httpx.http_handler import HTTPHandler


@pytest.mark.parametrize("timeout", [600, 30.5])
def test_timeout_reaches_the_http_request(timeout: float) -> None:
    client = MagicMock(spec=HTTPHandler)
    client.post.return_value = httpx.Response(
        200,
        json={
            "embeddings": [[0.1, 0.2]],
            "id": "test",
            "response_type": "embedding_floats",
            "texts": ["hello"],
        },
        request=httpx.Request("POST", "https://bedrock.test"),
    )

    response = litellm.embedding(
        model="bedrock/cohere.embed-multilingual-v3",
        input=["hello"],
        timeout=timeout,
        client=client,
        aws_access_key_id="test",
        aws_secret_access_key="test",
        aws_region_name="us-east-1",
    )

    assert response.data[0]["embedding"] == [0.1, 0.2]
    client.post.assert_called_once()
    assert client.post.call_args.kwargs["timeout"] == timeout
