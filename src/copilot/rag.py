"""Retrieval over supplier contracts and internal policies.

Three interchangeable retrievers with the same `search(query, k)` contract:
* BM25Retriever            - pure Python keyword search, free and offline (the fallback)
* EmbeddingRetriever       - dense vectors from any OpenAI-compatible embeddings API, cached on disk
* VectorSearchRetriever    - Mosaic AI Vector Search index on Databricks
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)
_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = set("a an and are as at be by for from has in is it its of on or that the to was were will with this".split())


@dataclass
class Chunk:
    chunk_id: str
    doc: str
    title: str
    section: str
    text: str


def load_chunks(docs_dir: Path) -> list[Chunk]:
    """Split every markdown file on its `## ` headings; each section is one chunk."""
    chunks: list[Chunk] = []
    for path in sorted(Path(docs_dir).glob("*.md")):
        content = path.read_text(encoding="utf-8")
        title_match = re.search(r"^# (.+)$", content, re.MULTILINE)
        title = title_match.group(1).strip() if title_match else path.stem
        parts = re.split(r"^## ", content, flags=re.MULTILINE)
        preamble = parts[0].replace(title_match.group(0), "").strip() if title_match else parts[0].strip()
        sections = [("Overview", preamble)] if preamble else []
        for part in parts[1:]:
            heading, _, body = part.partition("\n")
            sections.append((heading.strip(), body.strip()))
        for i, (section, body) in enumerate(sections):
            if body:
                chunks.append(Chunk(f"{path.stem}-{i}", path.name, title, section,
                                    f"{title}\n{section}\n{body}"))
    return chunks


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]


def _result(chunk: Chunk, score: float) -> dict:
    return {"doc": chunk.doc, "title": chunk.title, "section": chunk.section,
            "text": chunk.text.split("\n", 2)[-1], "score": round(float(score), 4)}


class BM25Retriever:
    kind = "bm25"

    def __init__(self, chunks: list[Chunk], k1: float = 1.5, b: float = 0.75):
        self.chunks, self.k1, self.b = chunks, k1, b
        self.docs = [Counter(_tokens(c.text)) for c in chunks]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.avg_len = sum(self.lengths) / max(len(self.lengths), 1)
        df = Counter(term for d in self.docs for term in d)
        n = len(chunks)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str, k: int = 4) -> list[dict]:
        terms = _tokens(query)
        scores = []
        for doc, length in zip(self.docs, self.lengths):
            s = 0.0
            for t in terms:
                if t in doc:
                    tf = doc[t]
                    s += self.idf[t] * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * length / self.avg_len))
            scores.append(s)
        order = np.argsort(scores)[::-1][:k]
        return [_result(self.chunks[i], scores[i]) for i in order if scores[i] > 0]


class EmbeddingRetriever:
    kind = "embeddings"

    def __init__(self, chunks: list[Chunk], client, model: str, cache_path: Path | None = None):
        self.chunks, self.client, self.model = chunks, client, model
        key = hashlib.sha256((model + "".join(c.text for c in chunks)).encode()).hexdigest()[:16]
        self.matrix = None
        if cache_path and Path(cache_path).exists():
            cached = np.load(cache_path)
            if str(cached["key"]) == key:
                self.matrix = cached["matrix"]
        if self.matrix is None:
            self.matrix = self._embed([c.text for c in chunks])
            if cache_path:
                Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
                np.savez(cache_path, key=key, matrix=self.matrix)

    def _embed(self, texts: list[str]) -> np.ndarray:
        resp = self.client.embeddings.create(model=self.model, input=texts)
        m = np.array([d.embedding for d in resp.data], dtype=np.float32)
        return m / np.linalg.norm(m, axis=1, keepdims=True)

    def search(self, query: str, k: int = 4) -> list[dict]:
        q = self._embed([query])[0]
        scores = self.matrix @ q
        order = np.argsort(scores)[::-1][:k]
        return [_result(self.chunks[i], scores[i]) for i in order]


class VectorSearchRetriever:
    kind = "databricks_vector_search"

    def __init__(self, index_name: str, client=None):
        # The Databricks SDK works with any auth: notebook context, Model Serving, PAT or browser login.
        from databricks.sdk import WorkspaceClient

        self.w = client or WorkspaceClient()
        self.index_name = index_name
        self.w.vector_search_indexes.get_index(index_name)  # fail fast if missing or no access

    def search(self, query: str, k: int = 4) -> list[dict]:
        resp = self.w.vector_search_indexes.query_index(
            index_name=self.index_name, columns=["doc", "title", "section", "text"],
            query_text=query, num_results=k)
        cols = [c.name for c in resp.manifest.columns]
        out = []
        for row in (resp.result.data_array if resp.result else None) or []:
            r = dict(zip(cols, row))
            out.append({"doc": r["doc"], "title": r["title"], "section": r["section"],
                        "text": r["text"].split("\n", 2)[-1], "score": round(float(r.get("score", 0)), 4)})
        return out


def build_retriever(settings, llm_client=None):
    """Pick the best retriever available for the current configuration."""
    if settings.vector_search_index:
        try:
            return VectorSearchRetriever(settings.vector_search_index)
        except Exception as exc:  # noqa: BLE001
            log.warning("Vector Search unavailable (%s); falling back to local retrieval", exc)
    chunks = load_chunks(settings.docs_dir)
    if not chunks:
        raise FileNotFoundError(f"No markdown documents found in {settings.docs_dir}")
    if settings.embedding_model and llm_client is not None and settings.llm_provider != "databricks":
        try:
            return EmbeddingRetriever(chunks, llm_client, settings.embedding_model, settings.rag_cache_path)
        except Exception as exc:  # noqa: BLE001
            log.warning("Embeddings unavailable (%s); using BM25 keyword search", exc)
    return BM25Retriever(chunks)
