import psycopg2
from config import settings


def get_connection():
    return psycopg2.connect(
        host=settings.db_host,
        port=settings.db_port,
        dbname=settings.db_name,
        user=settings.db_user,
        password=settings.db_password,
    )


def setup_vector_store():
    """Create pgvector extension and LessonChunks table if not exists."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector")

            cur.execute("""
                CREATE TABLE IF NOT EXISTS "LessonChunks" (
                    "Id"          SERIAL PRIMARY KEY,
                    "LessonId"    INTEGER      NOT NULL,
                    "CourseId"    INTEGER      NOT NULL,
                    "LessonTitle" VARCHAR(200) NOT NULL,
                    "ChunkText"   TEXT         NOT NULL,
                    "ChunkIndex"  INTEGER      NOT NULL,
                    "Embedding"   vector(1536)
                )
            """)

            # HNSW index for cosine similarity — works well on small datasets
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_chunks_embedding
                ON "LessonChunks" USING hnsw ("Embedding" vector_cosine_ops)
            """)

            # GIN index for full-text search (BM25 ranking)
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_chunks_fts
                ON "LessonChunks" USING GIN (to_tsvector('simple', "ChunkText"))
            """)

        conn.commit()
        print("Vector store ready.")
    finally:
        conn.close()