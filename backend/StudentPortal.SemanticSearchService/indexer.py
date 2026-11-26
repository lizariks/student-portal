from openai import OpenAI
from config import settings
from database import get_connection

client = OpenAI(api_key=settings.openai_api_key)


def chunk_text(text: str) -> list[str]:
    """Split text into overlapping chunks, preferring sentence boundaries."""
    size = settings.chunk_size
    overlap = settings.chunk_overlap

    if len(text) <= size:
        return [text.strip()]

    chunks = []
    start = 0
    while start < len(text):
        end = start + size
        if end < len(text):
            # Try to break at the last sentence end within the window
            boundary = max(
                text.rfind(". ", start, end),
                text.rfind(".\n", start, end),
            )
            if boundary > start + size // 2:
                end = boundary + 1
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        start = end - overlap

    return chunks


def get_embedding(text: str) -> list[float]:
    response = client.embeddings.create(
        model=settings.embedding_model,
        input=text,
    )
    return response.data[0].embedding


def _embedding_to_pg(embedding: list[float]) -> str:
    return "[" + ",".join(str(v) for v in embedding) + "]"


def index_course(course_id: int) -> dict:
    """Chunk and embed all lessons for a course, store in LessonChunks."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT l."Id", l."Title", l."Content"
                FROM "Lessons" l
                JOIN "Modules" m ON l."ModuleId" = m."Id"
                WHERE m."CourseId" = %s
                  AND l."Content" IS NOT NULL
                  AND trim(l."Content") != ''
                ORDER BY m."Order", l."Order"
            """, (course_id,))
            lessons = cur.fetchall()

            # Remove stale chunks for this course before re-indexing
            cur.execute('DELETE FROM "LessonChunks" WHERE "CourseId" = %s', (course_id,))

            total_chunks = 0
            for lesson_id, lesson_title, content in lessons:
                chunks = chunk_text(content)
                for idx, chunk in enumerate(chunks):
                    embedding = get_embedding(chunk)
                    cur.execute("""
                        INSERT INTO "LessonChunks"
                            ("LessonId", "CourseId", "LessonTitle", "ChunkText", "ChunkIndex", "Embedding")
                        VALUES (%s, %s, %s, %s, %s, %s::vector)
                    """, (lesson_id, course_id, lesson_title, chunk, idx, _embedding_to_pg(embedding)))
                    total_chunks += 1

        conn.commit()
        return {"course_id": course_id, "lessons_indexed": len(lessons), "chunks_created": total_chunks}
    finally:
        conn.close()


def index_all_courses() -> list[dict]:
    """Index every course that has lesson content."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT DISTINCT m."CourseId"
                FROM "Modules" m
                JOIN "Lessons" l ON l."ModuleId" = m."Id"
                WHERE l."Content" IS NOT NULL AND trim(l."Content") != ''
            """)
            course_ids = [row[0] for row in cur.fetchall()]
    finally:
        conn.close()

    return [index_course(cid) for cid in course_ids]