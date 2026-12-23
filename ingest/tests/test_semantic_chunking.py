import json
import logging
from types import SimpleNamespace

import httpx
import openai
from ingest import tiger_docs


def test_semantic_chunking_request_and_split(monkeypatch):
    """Checks what is sent to OpenAI, with a mocked transport (no network)."""
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "created": 0,
                "model": "gpt-6-luna",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": "split_after: 2",
                        },
                    }
                ],
            },
        )

    real_client = openai.OpenAI
    monkeypatch.setattr(
        tiger_docs.openai,
        "OpenAI",
        lambda **_: real_client(
            api_key="test",
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        ),
    )
    spider = SimpleNamespace(
        logger=logging.getLogger(__name__),
        section_url=lambda url, _header, _anchors: url,
    )

    chunks = tiger_docs.SitemapMarkdownSpider.semantic_chunk_with_openai(
        spider, "# One\nfirst\n# Two\nsecond", "https://example.com/page", {}
    )

    assert len(chunks) == 2
    (body,) = sent
    assert body["model"] == "gpt-6-luna"
    assert body["reasoning_effort"] == "none"
    assert body["temperature"] == 0.1
    assert body["max_completion_tokens"] == 300
    assert "max_tokens" not in body
