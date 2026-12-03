"""Start-up memory (3 Dec): embedding every document in one big batch peaked near 2 GB, which a 512 MB host cannot start. The batch size and thread count are settings,
and they must actually reach fastembed (measured peak: batch 4 / 1 thread = 463 MB)."""
import numpy as np

import app.rag.embeddings as E
from app.config import Settings


class Spy:
    seen: dict = {}

    def __init__(self, name, **kw):
        Spy.seen = {"model": name, **kw}

    def passage_embed(self, texts, **kw):
        Spy.seen.update(kw)
        return (np.zeros(3) for _ in texts)


def test_defaults_are_small():
    s = Settings()
    assert s.embedding_batch_size == 4 and s.embedding_threads == 1


def test_the_settings_reach_fastembed(monkeypatch):
    s = Settings(embedding_batch_size=8, embedding_threads=2)
    monkeypatch.setattr(E, "get_settings", lambda: s)
    monkeypatch.setattr(E, "TextEmbedding", Spy)
    E._model.cache_clear()
    try:
        out = E.embed_docs_sync(["a", "b"])
        assert len(out) == 2
        assert Spy.seen["threads"] == 2 and Spy.seen["batch_size"] == 8
    finally:
        E._model.cache_clear()
