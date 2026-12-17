"""Load the knowledge base into Azure AI Search (Phase 12, step 2).

    python -m rag.ingest            (run from the agents/ folder, with SEARCH_* and AOAI_* set)

Creates the index (keyword + vector fields) if needed, chunks every document in
rag/knowledge by section, embeds the chunks and uploads them with citations.
"""
from __future__ import annotations

import asyncio

from azure.core.credentials import AzureKeyCredential
from azure.search.documents import SearchClient
from azure.search.documents.indexes import SearchIndexClient
from azure.search.documents.indexes.models import (HnswAlgorithmConfiguration, SearchableField, SearchField,
                                                   SearchFieldDataType, SearchIndex, SimpleField, VectorSearch,
                                                   VectorSearchProfile)

from rag.retriever import load_chunks
from shared.config import agent_settings
from shared.llm import embeddings_model


async def main() -> None:
    s = agent_settings()
    assert s.SEARCH_ENDPOINT and s.SEARCH_API_KEY, "Set SEARCH_ENDPOINT and SEARCH_API_KEY"
    chunks = load_chunks()
    emb = embeddings_model()
    vectors = await emb.aembed_documents([f"{c.title}. {c.section}. {c.text}" for c in chunks]) if emb else None
    dims = len(vectors[0]) if vectors else None
    fields = [SimpleField(name="id", type=SearchFieldDataType.String, key=True),
              SearchableField(name="title", type=SearchFieldDataType.String),
              SearchableField(name="section", type=SearchFieldDataType.String),
              SearchableField(name="text", type=SearchFieldDataType.String),
              SimpleField(name="source", type=SearchFieldDataType.String),
              SimpleField(name="doc", type=SearchFieldDataType.String, filterable=True)]
    vs = None
    if dims:
        fields.append(SearchField(name="vector", type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
                                  searchable=True, vector_search_dimensions=dims, vector_search_profile_name="hnsw-profile"))
        vs = VectorSearch(algorithms=[HnswAlgorithmConfiguration(name="hnsw")],
                          profiles=[VectorSearchProfile(name="hnsw-profile", algorithm_configuration_name="hnsw")])
    cred = AzureKeyCredential(s.SEARCH_API_KEY)
    SearchIndexClient(s.SEARCH_ENDPOINT, cred).create_or_update_index(SearchIndex(name=s.SEARCH_INDEX, fields=fields, vector_search=vs))
    docs = []
    for i, c in enumerate(chunks):
        d = {"id": c.id, "title": c.title, "section": c.section, "text": c.text, "source": c.source, "doc": c.doc}
        if vectors:
            d["vector"] = vectors[i]
        docs.append(d)
    SearchClient(s.SEARCH_ENDPOINT, s.SEARCH_INDEX, cred).upload_documents(docs)
    print(f"Uploaded {len(docs)} chunks to index '{s.SEARCH_INDEX}' (vectors: {bool(vectors)})")


if __name__ == "__main__":
    asyncio.run(main())
