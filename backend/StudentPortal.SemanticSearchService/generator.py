from openai import OpenAI
from config import settings
from search import ChunkResult

client = OpenAI(api_key=settings.openai_api_key)

SYSTEM_PROMPT = """Ти — навчальний асистент студентського порталу.
Відповідай ВИКЛЮЧНО на основі наданих фрагментів навчальних матеріалів.
Якщо відповідь не міститься в наданих матеріалах — чесно повідом про це.
Відповідай українською мовою. Будь точним і лаконічним."""

CONTEXT_TEMPLATE = """=== Фрагмент {i} (Урок: {title}) ===
{text}"""


def generate_answer(question: str, chunks: list[ChunkResult]) -> dict:
    """Call LLM with retrieved chunks as context, return answer + sources."""
    if not chunks:
        return {
            "answer": "На жаль, у матеріалах курсу не знайдено інформації для відповіді на це питання.",
            "sources": [],
        }

    context_blocks = "\n\n".join(
        CONTEXT_TEMPLATE.format(i=i + 1, title=c.lesson_title, text=c.chunk_text)
        for i, c in enumerate(chunks)
    )

    user_message = f"""Контекст із навчальних матеріалів:

{context_blocks}

---
Питання: {question}"""

    response = client.chat.completions.create(
        model=settings.generation_model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_message},
        ],
        temperature=0.1,
        max_tokens=600,
    )

    answer = response.choices[0].message.content.strip()

    # Deduplicate sources by lesson_id
    seen = set()
    sources = []
    for c in chunks:
        if c.lesson_id not in seen:
            seen.add(c.lesson_id)
            sources.append({
                "lesson_id": c.lesson_id,
                "lesson_title": c.lesson_title,
                "course_id": c.course_id,
            })

    return {"answer": answer, "sources": sources}