"""
Hybrid search: BM25 + dense retrieval fused with Reciprocal Rank Fusion (RRF).

RRF score: sum(1 / (k + rank_i)) for each system i
  k=60 is the standard constant that dampens the effect of high ranks.

Best variants from prior experiments:
  BM25:  raw, slide chunks
  Dense: bge-m3, section chunks (DL) / slide chunks (AML)
         but we also test all combos to find the universal best.

Usage:
  python hybrid_search.py
"""

import json
import csv
import time
import numpy as np
from pathlib import Path
from rank_bm25 import BM25Okapi
from sentence_transformers import SentenceTransformer
import re


# ── BM25 helpers ──────────────────────────────────────────────────────────────

def tokenize_raw(text: str) -> list[str]:
    return re.findall(r"[а-яёіїєґa-z0-9]{2,}", text.lower())


class BM25Index:
    def __init__(self, chunks: list[dict]):
        self.chunks = chunks
        tokenized = [tokenize_raw(c["text"]) for c in chunks]
        self.bm25 = BM25Okapi(tokenized)

    def search(self, query: str, top_k: int = 50) -> list[dict]:
        tokens = tokenize_raw(query)
        scores = self.bm25.get_scores(tokens)
        ranked = sorted(enumerate(scores), key=lambda x: x[1], reverse=True)
        return [
            {**self.chunks[idx], "bm25_score": float(score)}
            for idx, score in ranked[:top_k]
            if score > 0
        ]


# ── Dense helpers ──────────────────────────────────────────────────────────────

BGE_CFG = {
    "name":           "BAAI/bge-m3",
    "query_prefix":   "",
    "passage_prefix": "",
    "max_words":      500,
    "batch_size":     8,
}


class DenseIndex:
    def __init__(self, chunks: list[dict]):
        self.chunks = chunks
        print(f"    Loading bge-m3 ...")
        t0 = time.time()
        self.model = SentenceTransformer(BGE_CFG["name"])
        print(f"    Loaded in {time.time()-t0:.1f}s")
        texts = [BGE_CFG["passage_prefix"] + c["text"] for c in chunks]
        print(f"    Encoding {len(chunks)} chunks ...")
        t0 = time.time()
        self.embeddings = self.model.encode(
            texts,
            normalize_embeddings=True,
            show_progress_bar=True,
            batch_size=BGE_CFG["batch_size"],
        )
        print(f"    Encoded in {time.time()-t0:.1f}s")

    def search(self, query: str, top_k: int = 50) -> list[dict]:
        q_emb = self.model.encode(
            [BGE_CFG["query_prefix"] + query], normalize_embeddings=True
        )[0]
        scores = self.embeddings @ q_emb
        ranked = np.argsort(scores)[::-1][:top_k]
        return [
            {**self.chunks[i], "dense_score": float(scores[i])}
            for i in ranked
        ]


# ── RRF fusion ────────────────────────────────────────────────────────────────

def rrf_fuse(
    bm25_results: list[dict],
    dense_results: list[dict],
    top_k: int = 10,
    k: int = 60,
) -> list[dict]:
    """
    Fuse two ranked lists with Reciprocal Rank Fusion.
    Chunks are identified by their slide_numbers + lecture_id.
    """
    scores: dict[str, float] = {}
    registry: dict[str, dict] = {}

    for rank, r in enumerate(bm25_results, start=1):
        key = f"{r['lecture_id']}|{r['slide_numbers']}"
        scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
        registry[key] = r

    for rank, r in enumerate(dense_results, start=1):
        key = f"{r['lecture_id']}|{r['slide_numbers']}"
        scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
        registry[key] = r

    ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    return [
        {**registry[key], "rrf_score": score}
        for key, score in ranked[:top_k]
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


def evaluate_hybrid(
    bm25_idx: BM25Index,
    dense_idx: DenseIndex,
    questions: list[dict],
    course: str,
    top_k: int = 10,
) -> dict:
    recalls_bm25, mrrs_bm25 = [], []
    recalls_dense, mrrs_dense = [], []
    recalls_hybrid, mrrs_hybrid = [], []
    times = []

    for q in questions:
        if q["course"] != course or not q["target_slides"]:
            continue
        target = {int(s) for s in q["target_slides"].split(",") if s.strip().isdigit()}

        t0 = time.time()
        bm25_res  = bm25_idx.search(q["question"], top_k=50)
        dense_res = dense_idx.search(q["question"], top_k=50)
        hybrid    = rrf_fuse(bm25_res, dense_res, top_k=top_k)
        times.append(time.time() - t0)

        recalls_bm25.append(recall_at_k(bm25_res,  target, top_k))
        mrrs_bm25.append(reciprocal_rank(bm25_res,  target))
        recalls_dense.append(recall_at_k(dense_res, target, top_k))
        mrrs_dense.append(reciprocal_rank(dense_res, target))
        recalls_hybrid.append(recall_at_k(hybrid,   target, top_k))
        mrrs_hybrid.append(reciprocal_rank(hybrid,   target))

    n = len(recalls_hybrid)
    if not n:
        return {}

    def avg(lst): return round(sum(lst) / len(lst), 4)

    return {
        "n": n,
        "bm25":   {"Recall@10": avg(recalls_bm25),  "MRR": avg(mrrs_bm25)},
        "dense":  {"Recall@10": avg(recalls_dense), "MRR": avg(mrrs_dense)},
        "hybrid": {"Recall@10": avg(recalls_hybrid),"MRR": avg(mrrs_hybrid)},
        "avg_time_ms": round(1000 * sum(times) / n, 1),
    }


# ── Main ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    BASE = Path(__file__).parent.parent
    CHUNKS_DIR = BASE / "data" / "chunks"
    QUESTIONS_PATH = BASE / "data" / "questions" / "dataset_final.csv"

    with open(QUESTIONS_PATH, encoding="utf-8", newline="") as f:
        all_questions = list(csv.DictReader(f))
    dev_q = [q for q in all_questions if q["split"] == "dev"]

    # Pairs to evaluate: (bm25_chunk_type, dense_chunk_type)
    # Based on best individual results:
    #   BM25 best: slide (most chunks, stable)
    #   Dense best: section for DL, slide for AML recall
    COMBOS = [
        ("slide",   "section"),   # DL best combo
        ("slide",   "slide"),     # AML best recall combo
        ("slide",   "window_3"),  # middle ground
    ]

    for course in ["deep_learning", "active_ml"]:
        print(f"\n{'='*60}")
        print(f"Course: {course}")
        print(f"{'='*60}")

        for bm25_chunk, dense_chunk in COMBOS:
            bm25_path  = CHUNKS_DIR / course / f"chunks_{bm25_chunk}.json"
            dense_path = CHUNKS_DIR / course / f"chunks_{dense_chunk}.json"
            if not bm25_path.exists() or not dense_path.exists():
                continue

            with open(bm25_path, encoding="utf-8") as f:
                bm25_chunks = json.load(f)
            with open(dense_path, encoding="utf-8") as f:
                dense_chunks_all = json.load(f)

            safe_dense = [c for c in dense_chunks_all if c["word_count"] <= BGE_CFG["max_words"]]

            print(f"\n  BM25={bm25_chunk} ({len(bm25_chunks)}) + Dense={dense_chunk} ({len(safe_dense)} safe chunks)")

            try:
                bm25_idx  = BM25Index(bm25_chunks)
                dense_idx = DenseIndex(safe_dense)
                metrics = evaluate_hybrid(bm25_idx, dense_idx, dev_q, course)

                if metrics:
                    print(f"  {'Method':<10} {'Recall@10':>10} {'MRR':>8}")
                    print(f"  {'-'*32}")
                    for method in ["bm25", "dense", "hybrid"]:
                        m = metrics[method]
                        marker = " <--" if method == "hybrid" else ""
                        print(f"  {method:<10} {m['Recall@10']:>10.4f} {m['MRR']:>8.4f}{marker}")
                    print(f"  avg query time: {metrics['avg_time_ms']}ms  (n={metrics['n']})")

            except Exception as e:
                print(f"  ERROR: {e}")
