"""
BM25 search with three preprocessing variants:
  raw    — tokenize + lowercase only
  stem   — + Ukrainian stemming (tree_stem / simple suffix stripping)
  lemma  — + pymorphy3 lemmatization (Ukrainian dictionary)

Also includes BM25 + glossary expansion (H2):
  Auto-extracts UA↔EN term pairs from corpus (parenthetical patterns)
  and expands the query before searching.
"""

import json
import re
import csv
from pathlib import Path
from rank_bm25 import BM25Okapi

try:
    import pymorphy3
    _morph = pymorphy3.MorphAnalyzer(lang="uk")
    PYMORPHY_OK = True
except Exception:
    PYMORPHY_OK = False
    print("[warn] pymorphy3 Ukrainian not available, lemma variant will fallback to raw")


# ── Preprocessing ─────────────────────────────────────────────────────────────

def tokenize_raw(text: str) -> list[str]:
    return re.findall(r"[а-яёіїєґa-z0-9]{2,}", text.lower())


def _stem_uk(word: str) -> str:
    """Very simple Ukrainian suffix stripping (rule-based)."""
    suffixes = [
        "ування", "ання", "іння", "ення", "ість", "ської", "ського",
        "ський", "ська", "ське", "ових", "овий", "ова", "ове",
        "ами", "ого", "ому", "ої", "ою", "ій", "их", "ий", "ій",
        "ня", "ти", "ть", "на", "ні", "но",
    ]
    for sfx in suffixes:
        if word.endswith(sfx) and len(word) - len(sfx) >= 3:
            return word[: -len(sfx)]
    return word


def tokenize_stem(text: str) -> list[str]:
    return [_stem_uk(w) for w in tokenize_raw(text)]


def tokenize_lemma(text: str) -> list[str]:
    if not PYMORPHY_OK:
        return tokenize_raw(text)
    tokens = tokenize_raw(text)
    result = []
    for tok in tokens:
        parsed = _morph.parse(tok)
        result.append(parsed[0].normal_form if parsed else tok)
    return result


PREPROCESSORS = {
    "raw":   tokenize_raw,
    "stem":  tokenize_stem,
    "lemma": tokenize_lemma,
}


# ── Glossary extraction (H2) ──────────────────────────────────────────────────

def extract_glossary(slides: list[dict]) -> dict[str, list[str]]:
    """
    Extract UA↔EN pairs from patterns like:
      перенавчання (overfitting)
      функція втрат (loss function)
    Returns {uk_term: [en_term, ...], en_term: [uk_term, ...]}
    """
    pattern = re.compile(
        r"([а-яіїєґА-ЯІЇЄҐ][а-яіїєґА-ЯІЇЄҐ '\-]{2,30})\s*\(([a-zA-Z][a-zA-Z '\-]{2,40})\)",
        re.UNICODE,
    )
    glossary: dict[str, list[str]] = {}
    for slide in slides:
        full_text = " ".join([
            slide.get("title", ""),
            slide.get("body", ""),
            slide.get("notes", ""),
        ])
        for m in pattern.finditer(full_text):
            uk = m.group(1).strip().lower()
            en = m.group(2).strip().lower()
            if len(uk) > 3 and len(en) > 3:
                glossary.setdefault(uk, []).append(en)
                glossary.setdefault(en, []).append(uk)
    return glossary


def expand_query(query: str, glossary: dict[str, list[str]]) -> str:
    """Append glossary translations to query."""
    q_lower = query.lower()
    additions = []
    for term, translations in glossary.items():
        if term in q_lower:
            additions.extend(translations)
    if additions:
        return query + " " + " ".join(additions)
    return query


# ── BM25 Index ────────────────────────────────────────────────────────────────

class BM25Index:
    def __init__(self, chunks: list[dict], variant: str = "raw"):
        self.chunks = chunks
        self.variant = variant
        self.tokenize = PREPROCESSORS[variant]
        tokenized = [self.tokenize(c["text"]) for c in chunks]
        self.bm25 = BM25Okapi(tokenized)

    def search(self, query: str, top_k: int = 10) -> list[dict]:
        tokens = self.tokenize(query)
        scores = self.bm25.get_scores(tokens)
        ranked = sorted(enumerate(scores), key=lambda x: x[1], reverse=True)
        results = []
        for idx, score in ranked[:top_k]:
            if score > 0:
                results.append({**self.chunks[idx], "bm25_score": float(score)})
        return results


# ── Evaluation helpers ────────────────────────────────────────────────────────

def recall_at_k(results: list[dict], target_slides: set[int], k: int) -> float:
    found = any(
        set(r["slide_numbers"]) & target_slides
        for r in results[:k]
    )
    return 1.0 if found else 0.0


def reciprocal_rank(results: list[dict], target_slides: set[int]) -> float:
    for rank, r in enumerate(results, start=1):
        if set(r["slide_numbers"]) & target_slides:
            return 1.0 / rank
    return 0.0


# ── Run experiment ────────────────────────────────────────────────────────────

def run_bm25_experiment(
    chunks: list[dict],
    questions: list[dict],
    course: str,
    glossary: dict,
    top_k: int = 10,
) -> dict:
    """Evaluate all BM25 variants + glossary expansion on dev or test split."""
    results_summary = {}

    for variant in ["raw", "stem", "lemma"]:
        index = BM25Index(chunks, variant=variant)
        variants_to_test = {variant: lambda q, idx=index: idx.search(q, top_k)}
        if variant == "raw":
            # Also test raw + glossary expansion
            variants_to_test["raw_glossary"] = lambda q, idx=index: idx.search(
                expand_query(q, glossary), top_k
            )

        for vname, search_fn in variants_to_test.items():
            recalls, mrrs = [], []
            for q in questions:
                if q["course"] != course:
                    continue
                if not q["target_slides"]:  # skip no_answer for retrieval metrics
                    continue
                target = {int(s) for s in q["target_slides"].split(",") if s.strip().isdigit()}
                res = search_fn(q["question"])
                recalls.append(recall_at_k(res, target, top_k))
                mrrs.append(reciprocal_rank(res, target))

            if recalls:
                results_summary[vname] = {
                    f"Recall@{top_k}": round(sum(recalls) / len(recalls), 4),
                    "MRR":             round(sum(mrrs) / len(mrrs), 4),
                    "n_questions":     len(recalls),
                }

    return results_summary


# ── Main ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    BASE = Path(__file__).parent.parent
    CHUNKS_DIR = BASE / "data" / "chunks"
    CORPUS_DIR = BASE / "data" / "corpus"
    QUESTIONS_PATH = BASE / "data" / "questions" / "dataset_final.csv"

    # Load questions
    with open(QUESTIONS_PATH, encoding="utf-8", newline="") as f:
        all_questions = list(csv.DictReader(f))

    dev_q  = [q for q in all_questions if q["split"] == "dev"]
    test_q = [q for q in all_questions if q["split"] == "test"]

    for course in ["deep_learning", "active_ml"]:
        print(f"\n{'='*55}")
        print(f"Course: {course}")
        print(f"{'='*55}")

        # Load corpus for glossary
        with open(CORPUS_DIR / f"{course}.json", encoding="utf-8") as f:
            slides = json.load(f)
        glossary = extract_glossary(slides)
        print(f"Glossary pairs extracted: {len(glossary) // 2}")

        for chunk_type in ["slide", "window_3", "section"]:
            chunk_path = CHUNKS_DIR / course / f"chunks_{chunk_type}.json"
            if not chunk_path.exists():
                continue
            with open(chunk_path, encoding="utf-8") as f:
                chunks = json.load(f)

            print(f"\n  Chunking: {chunk_type}  ({len(chunks)} chunks)")
            print(f"  --- DEV SET ---")
            dev_results = run_bm25_experiment(chunks, dev_q, course, glossary)
            for vname, metrics in dev_results.items():
                print(f"    {vname:<15} Recall@10={metrics['Recall@10']:.4f}  MRR={metrics['MRR']:.4f}  (n={metrics['n_questions']})")