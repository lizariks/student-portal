from pydantic import BaseModel, Field


class IndexRequest(BaseModel):
    course_id: int | None = None  # None = index all courses


class IndexResponse(BaseModel):
    results: list[dict]


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    course_ids: list[int] = Field(..., min_length=1)
    top_k: int = Field(default=5, ge=1, le=20)


class SearchResult(BaseModel):
    lesson_id: int
    lesson_title: str
    course_id: int
    chunk_text: str
    score: float


class SearchResponse(BaseModel):
    query: str
    results: list[SearchResult]


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=500)
    course_ids: list[int] = Field(..., min_length=1)
    top_k: int = Field(default=5, ge=1, le=10)


class Source(BaseModel):
    lesson_id: int
    lesson_title: str
    course_id: int


class AskResponse(BaseModel):
    question: str
    answer: str
    sources: list[Source]