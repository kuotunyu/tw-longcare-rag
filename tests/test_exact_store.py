from twlongcare.exact_store import PersistentClient
import pytest
import numpy as np


def test_reopen_exact(tmp_path):
    client = PersistentClient(tmp_path)
    c = client.create_collection("a", {"hnsw:space": "cosine"})
    c.add(["a", "b", "c"], [[1, 0], [0, 2], [-1, 0]], ["A", "B", "C"], [{}, {}, {}])
    d = PersistentClient(tmp_path).get_collection("a")
    r = d.query([[2, 0], [0, 1]], 5)
    assert r["ids"] == [["a", "b", "c"], ["b", "a", "c"]]
    assert r["distances"] == [[0, 1, 2], [0, 1, 1]]
    d.validate_ids(["a", "c", "b"])
    for invalid in (["a", "b", "d"], ["a", "b", "a"], ["a", "b"], ["a", "b", "c", "c"]):
        with pytest.raises(ValueError):
            d.validate_ids(invalid)
    assert d.get(["c", "a"])["documents"] == ["C", "A"]
    with pytest.raises(FileExistsError):
        c.add(["d"], [[1, 2]], ["D"], [{}])
    assert client.get_collection("a").count() == 3
    with pytest.raises(ValueError):
        d.query([[1]], 1)


@pytest.mark.parametrize("bad", [[0, 0], [float("nan"), 1], [1, float("inf")]])
def test_invalid(tmp_path, bad):
    c = PersistentClient(tmp_path).create_collection("a", {"hnsw:space": "cosine"})
    with pytest.raises(ValueError):
        c.add(["a"], [bad], ["a"], [{}])
    assert not c.path.exists()


def test_cosine_reference(tmp_path):
    g = np.random.default_rng(1216)
    x = g.normal(size=(500, 64))
    q = g.normal(size=(20, 64))
    c = PersistentClient(tmp_path).create_collection("a", {"hnsw:space": "cosine"})
    c.add(list(map(str, range(500))), x.tolist(), [""] * 500, [{}] * 500)
    from scipy.spatial.distance import cdist

    expected = np.argsort(cdist(q, x, metric="cosine"))[:, :10]
    assert np.array_equal(np.array(c.query(q, 10)["ids"], int), expected)


def test_linkless_volume_preserves_snapshot(tmp_path, monkeypatch):
    import errno
    import os

    def unsupported(*args, **kwargs):
        raise OSError(errno.ENOTSUP, "no hard links")

    monkeypatch.setattr(os, "link", unsupported)
    client = PersistentClient(tmp_path)
    c = client.create_collection("case", {"hnsw:space": "cosine"})
    c.add(["1"], [[1, 0]], ["first"], [{}])
    saved = c.path.read_bytes()
    with pytest.raises(FileExistsError):
        c.add(["2"], [[0, 1]], ["second"], [{}])
    assert c.path.read_bytes() == saved
    assert client.get_collection("case").query([[1, 0]], 1)["ids"] == [["1"]]
    assert list(tmp_path.iterdir()) == [c.path]


def test_linkless_partial_write_is_removed(tmp_path, monkeypatch):
    import errno
    import os
    import shutil

    def unsupported(*args, **kwargs):
        raise OSError(errno.ENOTSUP, "no hard links")

    def fail_copy(source, destination):
        destination.write(b"{")
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(os, "link", unsupported)
    monkeypatch.setattr(shutil, "copyfileobj", fail_copy)
    c = PersistentClient(tmp_path).create_collection("case", {"hnsw:space": "cosine"})
    with pytest.raises(OSError, match="full"):
        c.add(["1"], [[1, 0]], ["first"], [{}])
    assert not list(tmp_path.iterdir())
