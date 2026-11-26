from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from database import setup_vector_store
from indexer import index_course, index_all_courses
from search import hybrid_search
from generator import generate_answer
from models import (
    IndexRequest, IndexResponse,
    SearchRequest, SearchResponse, SearchResult,
    AskRequest, AskResponse,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_vector_store()
    yield


app = FastAPI(
    title="StudentPortal Semantic Search",
    version="1.0.0",
    lifespan=lifespan,
)


@app.post("/index", response_model=IndexResponse)
def index(req: IndexRequest):
    """Chunk and embed lessons. Pass course_id to index one course, omit to index all."""
    try:
        if req.course_id is not None:
            result = index_course(req.course_id)
            results = [result]
        else:
            results = index_all_courses()
        return IndexResponse(results=results)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/search", response_model=SearchResponse)
def search(req: SearchRequest):
    """Hybrid semantic + BM25 search over lesson chunks."""
    try:
        chunks = hybrid_search(req.query, req.course_ids, req.top_k)
        return SearchResponse(
            query=req.query,
            results=[
                SearchResult(
                    lesson_id=c.lesson_id,
                    lesson_title=c.lesson_title,
                    course_id=c.course_id,
                    chunk_text=c.chunk_text,
                    score=c.score,
                )
                for c in chunks
            ],
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/ask", response_model=AskResponse)
def ask(req: AskRequest):
    """RAG: retrieve relevant chunks and generate an answer with sources."""
    try:
        chunks = hybrid_search(req.question, req.course_ids, req.top_k)
        result = generate_answer(req.question, chunks)
        return AskResponse(
            question=req.question,
            answer=result["answer"],
            sources=result["sources"],
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/health")
def health():
    return {"status": "ok"}