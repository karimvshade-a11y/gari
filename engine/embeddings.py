"""GARI embeddings (design §6) — semantic entry-point finder for fuzzy queries.

Fully optional: requires `pip install sentence-transformers faiss-cpu`
(one-time model download of BAAI/bge-small-en-v1.5, ~130MB, then cached
locally and offline forever). When unavailable, retrieval falls back to
camelCase FTS — GARI never depends on this layer.

Chunk format (metadata header + code) per design:
    // File: src/utils/auth.ts
    // Kind: function (Exported)
    export function verifyToken(...) { ... }
"""
from __future__ import annotations
import json
from pathlib import Path

MODEL_NAME = "BAAI/bge-small-en-v1.5"
INDEX_FILE = ".gari.faiss"
META_FILE = ".gari.faiss.meta.json"
MAX_BODY_LINES = 40


def _try_imports():
    try:
        import faiss  # noqa
        from sentence_transformers import SentenceTransformer  # noqa
        return True
    except Exception:
        return False


class Embedder:
    def __init__(self, repo_root: str | Path):
        self.root = Path(repo_root)
        self._model = None
        self._index = None
        self._meta: list[dict] = []

    # ---------- availability ----------
    @staticmethod
    def libs_available() -> bool:
        return _try_imports()

    def index_exists(self) -> bool:
        return (self.root / INDEX_FILE).is_file() and (self.root / META_FILE).is_file()

    def _load_model(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer
            self._model = SentenceTransformer(MODEL_NAME)
        return self._model

    # ---------- build (at index time) ----------
    def build(self, symbols: list[dict]) -> int:
        """symbols: [{name, kind, exported, file, signature, body}] -> count embedded."""
        if not self.libs_available():
            return 0
        import faiss
        import numpy as np
        model = self._load_model()
        texts, meta = [], []
        for s in symbols:
            body = "\n".join((s.get("body") or "").splitlines()[:MAX_BODY_LINES])
            exp = " (Exported)" if s.get("exported") else ""
            texts.append(f"// File: {s['file']}\n// Kind: {s['kind']}{exp}\n"
                         f"{s.get('signature', '')}\n{body}")
            meta.append({"name": s["name"], "kind": s["kind"],
                         "file": s["file"], "line": s.get("line", 1)})
        if not texts:
            return 0
        vecs = model.encode(texts, batch_size=32, normalize_embeddings=True,
                            show_progress_bar=False)
        vecs = np.asarray(vecs, dtype="float32")
        index = faiss.IndexFlatIP(vecs.shape[1])
        index.add(vecs)
        faiss.write_index(index, str(self.root / INDEX_FILE))
        (self.root / META_FILE).write_text(json.dumps(meta))
        return len(meta)

    # ---------- search (at question time) ----------
    def search(self, query: str, k: int = 6) -> list[dict]:
        if not (self.libs_available() and self.index_exists()):
            return []
        try:
            import faiss
            import numpy as np
            if self._index is None:
                self._index = faiss.read_index(str(self.root / INDEX_FILE))
                self._meta = json.loads((self.root / META_FILE).read_text())
            q = self._load_model().encode([query], normalize_embeddings=True)
            scores, ids = self._index.search(np.asarray(q, dtype="float32"), k)
            out = []
            for score, i in zip(scores[0], ids[0]):
                if i >= 0:
                    m = dict(self._meta[i])
                    m["score"] = round(float(score), 3)
                    out.append(m)
            return out
        except Exception:
            return []
