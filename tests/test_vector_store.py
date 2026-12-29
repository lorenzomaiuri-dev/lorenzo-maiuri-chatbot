import json
import os

import httpx
import pytest

if not (os.getenv("API_KEY") and os.getenv("GEMINI_API_KEY")):
    pytest.skip("API keys not set, skipping tests", allow_module_level=True)

from src.core import vector_store


@pytest.mark.asyncio
async def test_query_embedding_uses_index_dimensions(monkeypatch):
    """Query vectors must have the same size as the ingested ones."""
    sent = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        return httpx.Response(200, json={"embedding": {"values": [0.0] * 768}})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        vector_store.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )

    values = await vector_store.embed_text("query")

    assert sent["outputDimensionality"] == 768
    assert len(values) == 768
