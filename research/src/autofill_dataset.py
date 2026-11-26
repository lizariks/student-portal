"""
Auto-fills target_slides and answer_fragment in dataset_template.csv
by searching through the extracted corpus JSON.

For each question it:
  1. Filters slides by course + lecture_id
  2. Scores each slide with simple keyword overlap
  3. Picks the top slide(s) and fills in the fields

Result saved to data/questions/dataset_autofilled.csv for manual review.
"""

import csv
import json
import re
from pathlib import Path

BASE = Path(__file__).parent.parent
CORPUS_DIR = BASE / "data" / "corpus"
QUESTIONS_DIR = BASE / "data" / "questions"


def load_corpus(course: str) -> list[dict]:
    path = CORPUS_DIR / f"{course}.json"
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def normalize(text: str) -> set[str]:
    """Lowercase, remove punctuation, return set of tokens ≥ 3 chars."""
    tokens = re.findall(r"[а-яёіїєґa-z]{3,}", text.lower())
    return set(tokens)


def score_slide(slide: dict, question_tokens: set[str]) -> float:
    slide_text = " ".join([
        slide.get("title", ""),
        slide.get("body", ""),
        slide.get("notes", ""),
    ])
    slide_tokens = normalize(slide_text)
    if not slide_tokens:
        return 0.0
    overlap = question_tokens & slide_tokens
    return len(overlap) / (len(question_tokens) + 1)


def best_fragment(slide: dict) -> str:
    """Return shortest non-empty text from the slide as the answer fragment."""
    for field in ("body", "notes", "title"):
        text = slide.get(field, "").strip()
        if len(text) > 20:
            # Return first 200 chars
            return text[:200].rsplit(" ", 1)[0] + "…" if len(text) > 200 else text
    return slide.get("title", "")


def autofill(row: dict, corpus: list[dict]) -> dict:
    """Fill target_slides and answer_fragment for one question row."""
    if row["question_type"] == "no_answer":
        row["target_slides"] = ""
        row["answer_fragment"] = ""
        return row

    lecture_id = row["lecture_id"].strip()
    # Fuzzy match: normalize whitespace/quotes for comparison
    def _norm(t: str) -> str:
        t = t.lower()
        t = re.sub(r"['''\"‘’,]+", "", t)  # remove all quote/comma variants
        return re.sub(r"\s+", " ", t).strip()

    slides_in_lecture = [
        s for s in corpus
        if _norm(s["lecture_id"]) == _norm(lecture_id) and not s["is_section_title"]
    ]

    if not slides_in_lecture:
        row["target_slides"] = "[NOT FOUND]"
        row["answer_fragment"] = "[NOT FOUND]"
        return row

    question_tokens = normalize(row["question"])
    scored = sorted(
        slides_in_lecture,
        key=lambda s: score_slide(s, question_tokens),
        reverse=True,
    )

    best = scored[0]
    # If second slide is very close in score, include it too
    second = scored[1] if len(scored) > 1 else None
    if second and score_slide(second, question_tokens) >= score_slide(best, question_tokens) * 0.85:
        slide_nums = f"{best['slide_number']},{second['slide_number']}"
    else:
        slide_nums = str(best["slide_number"])

    row["target_slides"] = slide_nums
    row["answer_fragment"] = best_fragment(best)
    return row


def main():
    template_path = QUESTIONS_DIR / "dataset_template.csv"
    output_path = QUESTIONS_DIR / "dataset_autofilled.csv"

    corpora = {
        "deep_learning": load_corpus("deep_learning"),
        "active_ml": load_corpus("active_ml"),
    }

    with open(template_path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))

    filled = []
    not_found = 0
    for row in rows:
        course = row["course"]
        corpus = corpora.get(course, [])
        result = autofill(row, corpus)
        if "[NOT FOUND]" in result.get("target_slides", ""):
            not_found += 1
            print(f"  [!] {row['question_id']} — lecture not matched: '{row['lecture_id']}'")
        filled.append(result)

    with open(output_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(filled)

    print(f"\nDone. {len(filled)} questions -> {output_path}")
    print(f"Not matched: {not_found}")
    print("Review the file, correct wrong slide numbers, then rename to dataset_final.csv")


if __name__ == "__main__":
    main()
