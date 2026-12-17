"""Knowledge retrieval for RAG with source citations.

* Azure AI Search (hybrid keyword + vector) when SEARCH_ENDPOINT is configured.
* Otherwise a local index over agents/rag/knowledge: vector search if Azure OpenAI
  embeddings are configured, else BM25 keyword scoring. Same output either way.
"""
from __future__ import annotations

import math
import re
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from common.logging import log_event
from common.telemetry import tracer

from shared.config import agent_settings
from shared.llm import embeddings_model

KNOWLEDGE_DIR = Path(__file__).parent / "knowledge"
_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "is", "for", "on", "with", "be", "are", "can", "my", "i", "what",
         "how", "do", "you", "your", "it", "at", "by", "when", "does", "should", "will", "me", "there", "this", "that"}


@dataclass
class Chunk:
    id: str
    title: str
    section: str
    text: str
    source: str
    doc: str


def load_chunks() -> list[Chunk]:
    chunks = []
    for path in sorted(KNOWLEDGE_DIR.glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        meta, body = {}, raw
        if raw.startswith("---"):
            _, fm, body = raw.split("---", 2)
            meta = dict(line.split(":", 1) for line in fm.strip().splitlines() if ":" in line)
            meta = {k.strip(): v.strip() for k, v in meta.items()}
        for i, part in enumerate(re.split(r"^## ", body, flags=re.M)):
            part = part.strip()
            if not part:
                continue
            heading, _, text = part.partition("\n")
            chunks.append(Chunk(id=f"{path.stem}-{i}", title=meta.get("title", path.stem), section=heading.strip(),
                                text=text.strip(), source=meta.get("source", path.name), doc=path.stem))
    return chunks


def _tokens(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in _STOP]


class LocalIndex:
    def __init__(self) -> None:
        self.chunks = load_chunks()
        self.docs = [_tokens(c.section + " " + c.section + " " + c.text) for c in self.chunks]
        self.df = Counter(w for d in self.docs for w in set(d))
        self.avg = sum(len(d) for d in self.docs) / max(len(self.docs), 1)
        self.vectors: list[list[float]] | None = None

    def bm25(self, query: str, k: int) -> list[tuple[float, Chunk]]:
        q = _tokens(query)
        n = len(self.docs)
        scores = []
        for d, c in zip(self.docs, self.chunks):
            tf = Counter(d)
            s = 0.0
            for w in q:
                if w not in tf:
                    continue
                idf = math.log(1 + (n - self.df[w] + 0.5) / (self.df[w] + 0.5))
                s += idf * tf[w] * 2.2 / (tf[w] + 1.2 * (0.25 + 0.75 * len(d) / self.avg))
            if s > 0:
                scores.append((s, c))
        return sorted(scores, key=lambda x: -x[0])[:k]

    async def vector(self, query: str, k: int) -> list[tuple[float, Chunk]] | None:
        emb = embeddings_model()
        if emb is None:
            return None
        try:
            if self.vectors is None:
                self.vectors = await emb.aembed_documents([f"{c.title}. {c.section}. {c.text}" for c in self.chunks])
            qv = await emb.aembed_query(query)
        except Exception as e:  # noqa: BLE001
            log_event("rag.embedding_failed", level=30, error=type(e).__name__)
            return None

        def cos(a, b):
            return sum(x * y for x, y in zip(a, b)) / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)) or 1)

        scored = sorted(((cos(qv, v), c) for v, c in zip(self.vectors, self.chunks)), key=lambda x: -x[0])
        return [(s, c) for s, c in scored[:k] if s > 0.25]


_local: LocalIndex | None = None


async def _azure_search(query: str, k: int, doc_filter: str | None) -> list[dict]:
    from azure.core.credentials import AzureKeyCredential
    from azure.search.documents.aio import SearchClient

    s = agent_settings()
    kwargs = {}
    emb = embeddings_model()
    if emb is not None:
        from azure.search.documents.models import VectorizedQuery

        kwargs["vector_queries"] = [VectorizedQuery(vector=await emb.aembed_query(query), k_nearest_neighbors=k, fields="vector")]
    if doc_filter:
        kwargs["filter"] = f"doc eq '{doc_filter}'"
    async with SearchClient(s.SEARCH_ENDPOINT, s.SEARCH_INDEX, AzureKeyCredential(s.SEARCH_API_KEY)) as client:
        results = await client.search(search_text=query, top=k, select=["id", "title", "section", "text", "source", "doc"], **kwargs)
        return [{"id": r["id"], "title": r["title"], "section": r["section"], "text": r["text"], "source": r["source"],
                 "doc": r["doc"], "score": r["@search.score"]} async for r in results]


async def retrieve(query: str, k: int = 4, doc: str | None = None) -> list[dict]:
    """Return up to k passages: {id, title, section, text, source, doc, score}."""
    global _local
    s = agent_settings()
    t0 = time.perf_counter()
    with tracer.start_as_current_span("rag.retrieve") as span:
        index = s.SEARCH_INDEX if s.SEARCH_ENDPOINT else "local-knowledge"
        span.set_attribute("index", index)
        span.set_attribute("k", k)
        hits: list[dict] = []
        if s.SEARCH_ENDPOINT and s.SEARCH_API_KEY:
            try:
                hits = await _azure_search(query, k, doc)
            except Exception as e:  # noqa: BLE001
                log_event("rag.search_failed", level=30, error=type(e).__name__)
        if not hits:
            if _local is None:
                _local = LocalIndex()
            scored = await _local.vector(query, k * 2) or _local.bm25(query, k * 2)
            hits = [{"id": c.id, "title": c.title, "section": c.section, "text": c.text, "source": c.source, "doc": c.doc,
                     "score": round(float(sc), 3)} for sc, c in scored if not doc or c.doc == doc][:k]
        span.set_attribute("hits", len(hits))
        span.set_attribute("latency_ms", round((time.perf_counter() - t0) * 1000))
    return hits


def cite(hit: dict) -> str:
    return f"{hit['title']} - {hit['section']}"
