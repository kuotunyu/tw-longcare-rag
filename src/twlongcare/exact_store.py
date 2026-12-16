"""Local exact cosine retrieval, one immutable snapshot per collection."""

import json
import errno
import os
import shutil
import hashlib
from pathlib import Path
from uuid import uuid4
import numpy as np


def unit(v):
    a = np.asarray(v, dtype=np.float64)
    if a.ndim != 2 or not len(a) or not a.shape[1]:
        raise ValueError("empty vectors")
    norms = np.linalg.norm(a, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or np.any(norms == 0):
        raise ValueError("invalid vectors")
    return a / norms


class PersistentClient:
    def __init__(self, path):
        self.root = Path(path)
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, name):
        return self.root / (hashlib.sha256(name.encode()).hexdigest() + ".json")

    def delete_collection(self, name):
        self.path(name).unlink()

    def create_collection(self, name, metadata):
        if metadata["hnsw:space"] != "cosine":
            raise ValueError("cosine required")
        if self.path(name).exists():
            raise FileExistsError(name)
        return Collection(self.path(name))

    def get_collection(self, name):
        c = Collection(self.path(name))
        c.load()
        return c


class Collection:
    def __init__(self, path):
        self.path = path

    def load(self):
        self.data = json.loads(self.path.read_text(encoding="utf8"))
        if set(self.data) != {"ids", "documents", "embeddings", "metadatas"}:
            raise ValueError("invalid snapshot schema")
        self.matrix = unit(self.data["embeddings"])
        self.row = {k: i for i, k in enumerate(self.data["ids"])}
        if len(self.row) != len(self.matrix) or any(
            len(v) != len(self.row) for v in self.data.values()
        ):
            raise ValueError("inconsistent collection")

    def add(self, ids, embeddings, documents, metadatas):
        unit(embeddings)
        if len(set(ids)) != len(ids) or not len(ids) == len(embeddings) == len(
            documents
        ) == len(metadatas):
            raise ValueError("inconsistent input")
        payload = json.dumps(
            dict(
                ids=ids, embeddings=embeddings, documents=documents, metadatas=metadatas
            ),
            allow_nan=False,
        )
        tmp = self.path.with_suffix("." + uuid4().hex)
        try:
            tmp.write_text(payload, encoding="utf8")

            try:
                self.path.hardlink_to(tmp)
            except OSError as exc:
                if exc.errno not in {errno.ENOSYS, errno.ENOTSUP, errno.EPERM, errno.EXDEV} and getattr(exc, "winerror", None) not in {1, 50}:
                    raise
                # Reserve the destination exclusively on filesystems without links.
                with tmp.open("rb") as source:
                    target = self.path.open("xb")
                    try:
                        with target:
                            shutil.copyfileobj(source, target)
                            target.flush()
                            os.fsync(target.fileno())
                    except BaseException:
                        self.path.unlink(missing_ok=True)
                        raise
        finally:
            tmp.unlink(missing_ok=True)
        self.load()

    def validate_ids(self, ids):
        if len(ids) != len(self.row) or set(ids) != set(self.row):
            raise ValueError("vector and BM25 chunk IDs disagree")

    def count(self):
        return len(self.row)

    def get(self, ids=None, include=("documents", "metadatas")):
        idx = (
            range(self.count())
            if ids is None
            else [self.row[k] for k in ids if k in self.row]
        )
        return {k: [self.data[k][i] for i in idx] for k in ["ids", *include]}

    def query(
        self,
        query_embeddings,
        n_results,
        include=("documents", "metadatas", "distances"),
    ):
        if n_results <= 0:
            raise ValueError("invalid top-k")
        result = {k: [] for k in ["ids", *include]}
        for dist in 1 - np.clip(unit(query_embeddings) @ self.matrix.T, -1, 1):
            idx = np.argsort(dist, kind="stable")[:n_results]
            for k in result:
                result[k].append(
                    dist[idx].tolist()
                    if k == "distances"
                    else [self.data[k][i] for i in idx]
                )
        return result
