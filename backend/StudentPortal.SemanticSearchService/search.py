from dataclasses import dataclass
from database import get_connection
from indexer import get_embedding, _embedding_to_pg
from config import settings


@dataclass
class ChunkResult:
    chunk_id: int
    lesson_id: int
    course_id: int
    lesson_title: str
    chunk_text: str
    score: float


def _vector_search(cur, query_embedding: list[float], course_ids: list[int], k: int) -> list[ChunkResult]:
    cur.execute("""
        SELECT "Id", "LessonId", "CourseId", "LessonTitle", "ChunkText",
               1 - ("Embedding" <=> %s::vector) AS score
        FROM "LessonChunks"
        WHERE "CourseId" = ANY(%s)
        ORDER BY "Embedding" <=> %s::vector
        LIMIT %s
    """, (_embedding_to_pg(query_embedding), course_ids, _embedding_to_pg(query_embedding), k))

    return [
        ChunkResult(r[0], r[1], r[2], r[3], r[4], float(r[5]))
        for r in cur.fetchall()
    ]


def _bm25_search(cur, query: str, course_ids: list[int], k: int) -> list[ChunkResult]:
    cur.execute("""
        SELECT "Id", "LessonId", "CourseId", "LessonTitle", "ChunkText",
               ts_rank(to_tsvector('simple', "ChunkText"), plainto_tsquery('simple', %s)) AS score
        FROM "LessonChunks"
        WHERE "CourseId" = ANY(%s)
          AND to_tsvector('simple', "ChunkText") @@ plainto_tsquery('simple', %s)
        ORDER BY score DESC
        LIMIT %s
    """, (query, course_ids, query, k))

    return [
        ChunkResult(r[0], r[1], r[2], r[3], r[4], float(r[5]))
        for r in cur.fetchall()
    ]


def _rrf(
    vector_results: list[ChunkResult],
    bm25_results: list[ChunkResult],
    k: int = 60,
) -> list[ChunkResult]:
    """Reciprocal Rank Fusion — combines two ranked lists into one."""
    scores: dict[int, float] = {}
    chunks: dict[int, ChunkResult] = {}

    for rank, result in enumerate(vector_results):
        scores[result.chunk_id] = scores.get(result.chunk_id, 0) + 1 / (k + rank + 1)
        chunks[result.chunk_id] = result

    for rank, result in enumerate(bm25_results):
        scores[result.chunk_id] = scores.get(result.chunk_id, 0) + 1 / (k + rank + 1)
        chunks[result.chunk_id] = result

    ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    return [
        ChunkResult(**{**chunks[cid].__dict__, "score": score})
        for cid, score in ranked
    ]


def hybrid_search(query: str, course_ids: list[int], top_k: int | None = None) -> list[ChunkResult]:
    """Hybrid BM25 + vector search with RRF fusion."""
    k = top_k or settings.top_k
    query_embedding = get_embedding(query)

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            vector_results = _vector_search(cur, query_embedding, course_ids, k * 2)
            bm25_results = _bm25_search(cur, query, course_ids, k * 2)
    finally:
        conn.close()

    combined = _rrf(vector_results, bm25_results)
    return combined[:k]