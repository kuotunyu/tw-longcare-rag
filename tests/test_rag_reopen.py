import json
import bm25s
from twlongcare import exact_store
from test_index_build import _chunk, _StubEmbedder, ContextualCache
import twlongcare.index_build as mod


def test_synthetic_reopen(tmp_path, monkeypatch):
    for attr, filename in [
        ("CACHE_PATH", "cache.json"),
        ("CHROMA_DIR", "chroma"),
        ("BM25_DIR", "bm25"),
    ]:
        monkeypatch.setattr(mod, attr, tmp_path / filename)
    chunks = [
        _chunk("T-1", "居家服務"),
        _chunk("T-2", "交通接送"),
        _chunk("T-3", "喘息服務"),
    ]
    cache = ContextualCache(mod.CACHE_PATH)
    for c in chunks:
        cache.put(c, c.text + "摘要", "fake")
    cache.save()
    monkeypatch.setattr(mod, "load_chunks", lambda: (chunks, {}, len))
    name = mod.build_index(
        embedder=_StubEmbedder(), contextual=True, confirm_cost=False
    )
    coll = exact_store.PersistentClient(path=str(mod.CHROMA_DIR)).get_collection(name)
    ids = json.loads(
        (mod.BM25_DIR / "ctx" / "chunk_ids.json").read_text(encoding="utf-8")
    )
    bm25s.BM25.load(str(mod.BM25_DIR / "ctx"))
    assert ids == [c.chunk_id for c in chunks]
    assert sorted(coll.get()["ids"]) == ids
