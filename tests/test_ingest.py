from unittest.mock import MagicMock

from google.cloud.firestore_v1.vector import Vector

from scripts import ingest


def fake_db(stored: dict[str, dict]) -> MagicMock:
    docs = []
    for doc_id, fields in stored.items():
        doc = MagicMock(id=doc_id)
        doc.to_dict.return_value = fields
        docs.append(doc)
    db = MagicMock()
    db.collection.return_value.stream.return_value = docs
    return db


def current(content: str, size: int = ingest.EMBEDDING_DIMENSIONS) -> dict:
    return {
        "content": content,
        "model": ingest.GEMINI_EMBEDDING_MODEL,
        "embedding": Vector([0.0] * size),
    }


def test_sync_embeds_only_new_and_changed_and_deletes_stale(monkeypatch):
    embedded = []

    def fake_embed(text: str) -> list[float]:
        embedded.append(text)
        return [0.0] * ingest.EMBEDDING_DIMENSIONS

    monkeypatch.setattr(ingest, "embed_text", fake_embed)
    db = fake_db(
        {
            "same": current("same"),
            "changed": current("before"),
            "wrong-size": current("wrong size", size=3072),
            "stale": current("stale"),
        }
    )

    ingest.sync_collection(
        db,
        "collection",
        {
            "same": {"content": "same"},
            "changed": {"content": "after"},
            "wrong-size": {"content": "wrong size"},
            "new": {"content": "new"},
        },
    )

    assert embedded == ["after", "wrong size", "new"]
    document = db.collection.return_value.document
    assert [c.args[0] for c in document.call_args_list] == ["changed", "wrong-size", "new", "stale"]
    document.return_value.delete.assert_called_once()


def test_embed_text_retries_on_rate_limit_without_key_in_url(monkeypatch):
    limited = MagicMock(status_code=429)
    ok = MagicMock(status_code=200)
    ok.json.return_value = {"embedding": {"values": [1.0]}}
    post = MagicMock(side_effect=[limited, ok])
    monkeypatch.setattr(ingest.httpx, "post", post)
    monkeypatch.setattr(ingest.time, "sleep", lambda _: None)

    assert ingest.embed_text("text") == [1.0]
    assert post.call_count == 2
    assert "key" not in post.call_args.args[0]
    assert "params" not in post.call_args.kwargs


def test_documents_cover_the_newspaper_platform():
    assert "newspaper-platform" in ingest.project_documents()
    assert "newspaper-platform__approach" in ingest.case_study_documents()
