"""Mutual Fund FAQ Assistant — RAG stages, one module per stage.

Stage map (architecture.md §4.1):
    loader     → Stage 1 Loading
    chunker    → Stage 2 Chunking
    embedder   → Stage 3 Embedding
    retriever  → Stage 4 Retrieval
    guardrails → pre/post checks (PRD FR-6)
    generator  → Stage 5 Generation
    app        → UI + orchestration
"""
