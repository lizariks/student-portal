"""
Learning-to-Rank with Logistic Regression.

Pipeline:
  1. Retrieve top-50 candidates per query via BM25 + dense (slide chunks)
  2. Build feature vectors for each (query, chunk) pair
  3. Train LogisticRegression on dev set (relevant=1 / not relevant=0)
  4. Re-rank candidates with the model and evaluate on test set

Features:
  f1  bm25_score          — BM25 Okapi score
  f2  dense_score         — cosine similarity (bge-m3)
  f3  rrf_score           — RRF fusion score
  f4  title_overlap       — fraction of query tokens found in chunk context_header
  f5  word_count_norm     — chunk word count / 500 (normalized)
  f6  has_notes           — 1 if chunk includes slide notes
  f7  is_first_rank_bm25  — 1 if chunk is rank-1 in BM25
  f8  is_first_rank_dense — 1 if chunk is rank-1 in dense

Usage:
  python ltr_search.py
"""

import json
import csv
import re
import time
import numpy as np
from pathlib import Path
from rank_bm25 import BM25Okapi
from sentence_transformers import SentenceTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline
from sklearn.metrics import classification_report


# ── Helpers ───────────────────────────────────────────────────────────────────

def tokenize(text: str) -> list[str]:
    return re.findall(r"[а-яёіїєґa-z0-9]{2,}", text.lower())


def rrf_score(bm25_rank: int, dense_rank: int, k: int = 60) -> float:
    return 1.0 / (k + bm25_rank) + 1.0 / (k + dense_rank)


def title_overlap(query: str, context_header: str) -> float:
    q_tokens = set(tokenize(query))
    h_tokens = set(tokenize(context_header))
    if not q_tokens:
        return 0.0
    return len(q_tokens & h_tokens) / len(q_tokens)


# ── Indexes ───────────────────────────────────────────────────────────────────

class BM25Index:
    def __init__(self, chunks: list[dict]):
        self.chunks = chunks
        self.bm25 = BM25Okapi([tokenize(c["text"]) for c in chunks])

    def search(self, query: str, top_k: int = 50) -> list[tuple[int, float]]:
        scores = self.bm25.get_scores(tokenize(query))
        ranked = sorted(enumerate(scores), key=lambda x: x[1], reverse=True)
        return ranked[:top_k]


class DenseIndex:
    def __init__(self, chunks: list[dict], model: SentenceTransformer):
        self.chunks = chunks
        self.model = model
        texts = [c["text"] for c in chunks]
        self.embeddings = model.encode(
            texts, normalize_embeddings=True, show_progress_bar=True, batch_size=8
        )

    def search(self, query: str, top_k: int = 50) -> list[tuple[int, float]]:
        q_emb = self.model.encode([query], normalize_embeddings=True)[0]
        scores = self.embeddings @ q_emb
        ranked = sorted(enumerate(scores), key=lambda x: x[1], reverse=True)
        return ranked[:top_k]


# ── Feature extraction ────────────────────────────────────────────────────────

def build_features(
    query: str,
    chunk: dict,
    bm25_score: float,
    dense_score: float,
    bm25_rank: int,
    dense_rank: int,
) -> list[float]:
    return [
        bm25_score,
        float(dense_score),
        rrf_score(bm25_rank, dense_rank),
        title_overlap(query, chunk.get("context_header", "")),
        min(chunk.get("word_count", 0) / 500.0, 1.0),
        float(chunk.get("has_notes", False)),
        1.0 if bm25_rank == 1 else 0.0,
        1.0 if dense_rank == 1 else 0.0,
    ]


def build_dataset(
    questions: list[dict],
    course: str,
    bm25_idx: BM25Index,
    dense_idx: DenseIndex,
    top_k: int = 50,
) -> tuple[np.ndarray, np.ndarray, list[dict]]:
    X, y, meta = [], [], []
    chunks = bm25_idx.chunks  # same chunks for both indexes

    bm25_rank_map  = {i: 999 for i in range(len(chunks))}
    dense_rank_map = {i: 999 for i in range(len(chunks))}

    for q in questions:
        if q["course"] != course or not q["target_slides"]:
            continue
        target = {int(s) for s in q["target_slides"].split(",") if s.strip().isdigit()}

        bm25_ranked  = bm25_idx.search(q["question"], top_k)
        dense_ranked = dense_idx.search(q["question"], top_k)

        # Build rank maps
        b_map = {idx: rank + 1 for rank, (idx, _) in enumerate(bm25_ranked)}
        d_map = {idx: rank + 1 for rank, (idx, _) in enumerate(dense_ranked)}

        # Union of candidate indices
        candidate_idxs = {idx for idx, _ in bm25_ranked} | {idx for idx, _ in dense_ranked}

        for idx in candidate_idxs:
            chunk = chunks[idx]
            b_score = dict(bm25_ranked).get(idx, 0.0)
            d_score = dict(dense_ranked).get(idx, 0.0)
            b_rank  = b_map.get(idx, top_k + 1)
            d_rank  = d_map.get(idx, top_k + 1)

            feats = build_features(q["question"], chunk, b_score, d_score, b_rank, d_rank)
            label = 1 if set(chunk["slide_numbers"]) & target else 0

            X.append(feats)
            y.append(label)
            meta.append({"question_id": q["question_id"], "chunk_idx": idx,
                         "slide_numbers": chunk["slide_numbers"],
                         "rrf": rrf_score(b_rank, d_rank)})

    return np.array(X, dtype=float), np.array(y), meta


# ── Evaluation ────────────────────────────────────────────────────────────────

def evaluate_ltr(
    questions: list[dict],
    course: str,
    bm25_idx: BM25Index,
    dense_idx: DenseIndex,
    model: Pipeline,
    top_k: int = 10,
) -> dict:
    recalls, mrrs = [], []
    chunks = bm25_idx.chunks

    for q in questions:
        if q["course"] != course or not q["target_slides"]:
            continue
        target = {int(s) for s in q["target_slides"].split(",") if s.strip().isdigit()}

        bm25_ranked  = bm25_idx.search(q["question"], 50)
        dense_ranked = dense_idx.search(q["question"], 50)

        b_map = {idx: rank + 1 for rank, (idx, _) in enumerate(bm25_ranked)}
        d_map = {idx: rank + 1 for rank, (idx, _) in enumerate(dense_ranked)}
        candidate_idxs = list({idx for idx, _ in bm25_ranked} | {idx for idx, _ in dense_ranked})

        rows = []
        for idx in candidate_idxs:
            chunk  = chunks[idx]
            b_s = dict(bm25_ranked).get(idx, 0.0)
            d_s = dict(dense_ranked).get(idx, 0.0)
            b_r = b_map.get(idx, 51)
            d_r = d_map.get(idx, 51)
            feats = build_features(q["question"], chunk, b_s, d_s, b_r, d_r)
            rows.append((idx, feats))

        X_q = np.array([r[1] for r in rows], dtype=float)
        probs = model.predict_proba(X_q)[:, 1]
        ranked = sorted(zip([r[0] for r in rows], probs), key=lambda x: x[1], reverse=True)

        results = [chunks[idx] for idx, _ in ranked[:top_k]]

        hit = any(set(r["slide_numbers"]) & target for r in results)
        recalls.append(1.0 if hit else 0.0)
        for rank, r in enumerate(results, 1):
            if set(r["slide_numbers"]) & target:
                mrrs.append(1.0 / rank)
                break
        else:
            mrrs.append(0.0)

    if not recalls:
        return {}
    return {
        f"Recall@{top_k}": round(sum(recalls) / len(recalls), 4),
        "MRR":              round(sum(mrrs) / len(mrrs), 4),
        "n":                len(recalls),
    }


# ── Main ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    BASE = Path(__file__).parent.parent
    CHUNKS_DIR = BASE / "data" / "chunks"
    QUESTIONS_PATH = BASE / "data" / "questions" / "dataset_final.csv"

    with open(QUESTIONS_PATH, encoding="utf-8", newline="") as f:
        all_questions = list(csv.DictReader(f))
    dev_q  = [q for q in all_questions if q["split"] == "dev"]
    test_q = [q for q in all_questions if q["split"] == "test"]

    print("Loading bge-m3 model ...")
    t0 = time.time()
    embed_model = SentenceTransformer("BAAI/bge-m3")
    print(f"Loaded in {time.time()-t0:.1f}s")

    for course in ["deep_learning", "active_ml"]:
        print(f"\n{'='*60}")
        print(f"Course: {course}")
        print(f"{'='*60}")

        chunk_path = CHUNKS_DIR / course / "chunks_slide.json"
        with open(chunk_path, encoding="utf-8") as f:
            chunks = json.load(f)

        safe_chunks = [c for c in chunks if c["word_count"] <= 500]
        print(f"Chunks: {len(safe_chunks)} (within word limit)")

        print("Building BM25 index ...")
        bm25_idx = BM25Index(safe_chunks)

        print("Building dense index ...")
        dense_idx = DenseIndex(safe_chunks, embed_model)

        # ── Train on dev ──────────────────────────────────────────────────────
        print("\nBuilding train features (dev set) ...")
        X_train, y_train, _ = build_dataset(dev_q, course, bm25_idx, dense_idx)
        print(f"  Train samples: {len(X_train)}  (positive={y_train.sum()}, negative={len(y_train)-y_train.sum()})")

        ltr = Pipeline([
            ("scaler", StandardScaler()),
            ("clf",    LogisticRegression(max_iter=1000, class_weight="balanced", C=1.0)),
        ])
        ltr.fit(X_train, y_train)
        print("  LTR model trained.")

        # ── Baseline on test (no LTR) ─────────────────────────────────────────
        print("\nEvaluating on TEST set ...")

        # hybrid baseline (RRF)
        hybrid_recalls, hybrid_mrrs = [], []
        for q in test_q:
            if q["course"] != course or not q["target_slides"]:
                continue
            target = {int(s) for s in q["target_slides"].split(",") if s.strip().isdigit()}
            br = bm25_idx.search(q["question"], 50)
            dr = dense_idx.search(q["question"], 50)
            b_map = {idx: r+1 for r, (idx, _) in enumerate(br)}
            d_map = {idx: r+1 for r, (idx, _) in enumerate(dr)}
            cands = {idx for idx, _ in br} | {idx for idx, _ in dr}
            scored = sorted(cands, key=lambda i: rrf_score(b_map.get(i,51), d_map.get(i,51)), reverse=True)
            results = [safe_chunks[i] for i in scored[:10]]
            hit = any(set(r["slide_numbers"]) & target for r in results)
            hybrid_recalls.append(1.0 if hit else 0.0)
            for rank, r in enumerate(results, 1):
                if set(r["slide_numbers"]) & target:
                    hybrid_mrrs.append(1.0/rank); break
            else:
                hybrid_mrrs.append(0.0)

        n_test = len(hybrid_recalls)
        ltr_metrics = evaluate_ltr(test_q, course, bm25_idx, dense_idx, ltr)

        print(f"\n  {'Method':<15} {'Recall@10':>10} {'MRR':>8}  (n={n_test})")
        print(f"  {'-'*38}")
        print(f"  {'Hybrid (RRF)':<15} {sum(hybrid_recalls)/n_test:>10.4f} {sum(hybrid_mrrs)/n_test:>8.4f}")
        if ltr_metrics:
            print(f"  {'LTR (LogReg)':<15} {ltr_metrics['Recall@10']:>10.4f} {ltr_metrics['MRR']:>8.4f}")

        # Feature importances (coefficients)
        coef = ltr.named_steps["clf"].coef_[0]
        feat_names = ["bm25_score","dense_score","rrf_score","title_overlap",
                      "word_count_norm","has_notes","is_first_bm25","is_first_dense"]
        print("\n  Feature weights (LogReg coef):")
        for name, w in sorted(zip(feat_names, coef), key=lambda x: abs(x[1]), reverse=True):
            print(f"    {name:<20} {w:+.4f}")