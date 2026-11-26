"""
Dense retrieval with two multilingual embedding models:
  1. intfloat/multilingual-e5-base  — 512 token limit, ~1.1GB
  2. BAAI/bge-m3                    — 8192 token limit, ~2.3GB

Both run on CPU. First run downloads the model (~few minutes).

Usage:
  python dense_search.py
"""

import json
import csv
import time
import numpy as np
from pathlib import Path
from sentence_transformers import SentenceTransformer


# ── Model config ──────────────────────────────────────────────────────────────

MODELS = {
    "e5": {
        "name":           "intfloat/multilingual-e5-base",
        "query_prefix":   "query: ",
        "passage_prefix": "passage: ",
        "max_words":      380,
        "batch_size":     32,
    },
    "bge_m3": {
        "name":           "BAAI/bge-m3",
        "query_prefix":   "",
        "passage_prefix": "",
        "max_words":      500,  # conservative RAM limit for CPU
        "batch_size":     8,
    },
}


# ── Index ─────────────────────────────────────────────────────────────────────

class DenseIndex:
    def __init__(self, chunks: list[dict], model_key: str):
        cfg = MODELS[model_key]
        self.model_key = model_key
        self.chunks = chunks
        self.cfg = cfg

        print(f"  Loading model: {cfg['name']} ...")
        t0 = time.time()
        self.model = SentenceTransformer(cfg["name"])
        print(f"  Model loaded in {time.time()-t0:.1f}s")

        print(f"  Encoding {len(chunks)} chunks ...")
        t0 = time.time()
        texts = [cfg["passage_prefix"] + c["text"] for c in chunks]
        self.embeddings = self.model.encode(
            texts,
            normalize_embeddings=True,
            show_progress_bar=True,
            batch_size=cfg["batch_size"],
        )
        print(f"  Encoded in {time.time()-t0:.1f}s")

    def search(self, query: str, top_k: int = 10) -> list[dict]:
        q_text = self.cfg["query_prefix"] + query
        q_emb = self.model.encode(
            [q_text], normalize_embeddings=True
        )[0]
        scores = self.embeddings @ q_emb  # cosine similarity (vectors normalized)
        ranked = np.argsort(scores)[::-1][:top_k]
        return [
            {**self.chunks[i], "dense_score": float(scores[i])}
            for i in ranked
        ]


# ── Evaluation ────────────────────────────────────────────────────────────────

def recall_at_k(results: list[dict], target_slides: set[int], k: int) -> float:
    return 1.0 if any(
        set(r["slide_numbers"]) & target_slides for r in results[:k]
    ) else 0.0


def reciprocal_rank(results: list[dict], target_slides: set[int]) -> float:
    for rank, r in enumerate(results, start=1):
        if set(r["slide_numbers"]) & target_slides:
            return 1.0 / rank
    return 0.0


def evaluate(index: DenseIndex, questions: list[dict], course: str, top_k: int = 10) -> dict:
    recalls, mrrs, times = [], [], []
    for q in questions:
        if q["course"] != course or not q["target_slides"]:
            continue
        target = {int(s) for s in q["target_slides"].split(",") if s.strip().isdigit()}
        t0 = time.time()
        results = index.search(q["question"], top_k)
        times.append(time.time() - t0)
        recalls.append(recall_at_k(results, target, top_k))
        mrrs.append(reciprocal_rank(results, target))

    if not recalls:
        return {}
    return {
        f"Recall@{top_k}": round(sum(recalls) / len(recalls), 4),
        "MRR":              round(sum(mrrs) / len(mrrs), 4),
        "avg_time_ms":      round(1000 * sum(times) / len(times), 1),
        "n_questions":      len(recalls),
    }


# ── Main ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    BASE = Path(__file__).parent.parent
    CHUNKS_DIR = BASE / "data" / "chunks"
    QUESTIONS_PATH = BASE / "data" / "questions" / "dataset_final.csv"

    with open(QUESTIONS_PATH, encoding="utf-8", newline="") as f:
        all_questions = list(csv.DictReader(f))
    dev_q = [q for q in all_questions if q["split"] == "dev"]

    for course in ["deep_learning", "active_ml"]:
        print(f"\n{'='*55}")
        print(f"Course: {course}")
        print(f"{'='*55}")

        for chunk_type in ["slide", "window_3", "section"]:
            chunk_path = CHUNKS_DIR / course / f"chunks_{chunk_type}.json"
            if not chunk_path.exists():
                continue
            with open(chunk_path, encoding="utf-8") as f:
                chunks = json.load(f)

            print(f"\n  Chunking: {chunk_type}  ({len(chunks)} chunks)")

            for model_key in ["e5", "bge_m3"]:
                max_w = MODELS[model_key]["max_words"]
                safe_chunks = [c for c in chunks if c["word_count"] <= max_w]
                print(f"    {model_key}: {len(safe_chunks)} chunks within word limit ({max_w})")
                try:
                    index = DenseIndex(safe_chunks, model_key)
                    metrics = evaluate(index, dev_q, course)
                    if metrics:
                        print(f"    {model_key:<8} Recall@10={metrics['Recall@10']:.4f}  MRR={metrics['MRR']:.4f}  avg={metrics['avg_time_ms']}ms  (n={metrics['n_questions']})")
                except Exception as e:
                    print(f"    {model_key}: ERROR — {e}")