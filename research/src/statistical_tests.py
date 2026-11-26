"""
Statistical significance tests for retrieval methods.

Tests (Wilcoxon signed-rank, two-sided):
  - BM25-raw vs Hybrid-RRF       (H1: hybrid > BM25)
  - BM25-raw vs BM25-glossary    (H2: glossary expansion helps)
  - Hybrid-RRF vs LTR            (H3: LTR improves hybrid)
  - e5-slide vs bge-slide        (which dense model is better)

Metric: MRR per query (most sensitive to ranking quality).
Also reports Recall@10 per query for completeness.

p < 0.05 → statistically significant difference.
"""

import json, csv, re, time
import numpy as np
from pathlib import Path
from scipy.stats import wilcoxon
from rank_bm25 import BM25Okapi
from sentence_transformers import SentenceTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline

try:
    import pymorphy3
    _morph = pymorphy3.MorphAnalyzer(lang="uk")
    PYMORPHY_OK = True
except Exception:
    PYMORPHY_OK = False


# ── Tokenizer / Glossary ──────────────────────────────────────────────────────

def tok_raw(text):
    return re.findall(r"[а-яёіїєґa-z0-9]{2,}", text.lower())

def extract_glossary(slides):
    pat = re.compile(
        r"([а-яіїєґА-ЯІЇЄҐ][а-яіїєґА-ЯІЇЄҐ '\-]{2,30})\s*\(([a-zA-Z][a-zA-Z '\-]{2,40})\)",
        re.UNICODE,
    )
    glossary = {}
    for s in slides:
        txt = " ".join([s.get("title",""), s.get("body",""), s.get("notes","")])
        for m in pat.finditer(txt):
            uk, en = m.group(1).strip().lower(), m.group(2).strip().lower()
            if len(uk) > 3 and len(en) > 3:
                glossary.setdefault(uk, []).append(en)
                glossary.setdefault(en, []).append(uk)
    return glossary

def expand(query, glossary):
    q = query.lower()
    adds = [t for term, trans in glossary.items() if term in q for t in trans]
    return query + " " + " ".join(adds) if adds else query


# ── Per-query metrics ─────────────────────────────────────────────────────────

def mrr_q(results, target):
    for i, r in enumerate(results, 1):
        if set(r["slide_numbers"]) & target:
            return 1.0 / i
    return 0.0

def recall10_q(results, target):
    return 1.0 if any(set(r["slide_numbers"]) & target for r in results[:10]) else 0.0


# ── RRF ───────────────────────────────────────────────────────────────────────

def rrf_fuse(bm25_res, dense_res, top_k=50, k=60):
    scores, registry = {}, {}
    for rank, r in enumerate(bm25_res, 1):
        key = f"{r['lecture_id']}|{r['slide_numbers']}"
        scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
        registry[key] = r
    for rank, r in enumerate(dense_res, 1):
        key = f"{r['lecture_id']}|{r['slide_numbers']}"
        scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
        registry[key] = r
    ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    return [{**registry[key], "rrf_score": sc} for key, sc in ranked[:top_k]]


# ── LTR features ─────────────────────────────────────────────────────────────

def ltr_feats(query, chunk, b_score, d_score, b_rank, d_rank, k=60):
    q_tok = set(tok_raw(query))
    h_tok = set(tok_raw(chunk.get("context_header", "")))
    title_ov = len(q_tok & h_tok) / len(q_tok) if q_tok else 0.0
    rrf = 1.0/(k+b_rank) + 1.0/(k+d_rank)
    return [b_score, float(d_score), rrf, title_ov,
            min(chunk.get("word_count", 0)/500.0, 1.0),
            float(chunk.get("has_notes", False)),
            1.0 if b_rank == 1 else 0.0,
            1.0 if d_rank == 1 else 0.0]


# ── Wilcoxon test ─────────────────────────────────────────────────────────────

def wilcoxon_test(scores_a, scores_b, name_a, name_b, metric="MRR"):
    a, b = np.array(scores_a), np.array(scores_b)
    diff = a - b
    if np.all(diff == 0):
        print(f"  {name_a} vs {name_b}: no differences — test not applicable")
        return
    try:
        stat, p = wilcoxon(a, b, alternative="two-sided")
        mean_a, mean_b = np.mean(a), np.mean(b)
        winner = name_a if mean_a > mean_b else name_b
        sig = "✓ significant" if p < 0.05 else "✗ not significant"
        print(f"  {name_a:<16} vs {name_b:<16}  "
              f"{metric}: {mean_a:.4f} vs {mean_b:.4f}  "
              f"p={p:.4f}  [{sig}]  → {winner} wins")
    except Exception as e:
        print(f"  {name_a} vs {name_b}: {e}")


# ── Main ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    BASE = Path(__file__).parent.parent
    CHUNKS_DIR  = BASE / "data" / "chunks"
    CORPUS_DIR  = BASE / "data" / "corpus"
    QUESTIONS_PATH = BASE / "data" / "questions" / "dataset_final.csv"

    with open(QUESTIONS_PATH, encoding="utf-8", newline="") as f:
        all_q = list(csv.DictReader(f))
    dev_q  = [q for q in all_q if q["split"] == "dev"]
    test_q = [q for q in all_q if q["split"] == "test" and q["target_slides"]]

    print("Loading bge-m3 ...")
    bge = SentenceTransformer("BAAI/bge-m3")
    e5  = SentenceTransformer("intfloat/multilingual-e5-base")
    print("Models loaded.\n")

    for course in ["deep_learning", "active_ml"]:
        tq = [q for q in test_q if q["course"] == course]
        dq = [q for q in dev_q  if q["course"] == course]
        targets = [{int(s) for s in q["target_slides"].split(",") if s.strip().isdigit()} for q in tq]

        print(f"\n{'='*70}")
        print(f"  COURSE: {course.upper()}  (n_test={len(tq)}, n_dev={len(dq)})")
        print(f"{'='*70}")

        # Load chunks
        with open(CHUNKS_DIR / course / "chunks_slide.json", encoding="utf-8") as f:
            slide_chunks = json.load(f)
        safe_slide = [c for c in slide_chunks if c["word_count"] <= 500]
        e5_safe    = [c for c in slide_chunks if c["word_count"] <= 380]

        with open(CORPUS_DIR / f"{course}.json", encoding="utf-8") as f:
            glossary = extract_glossary(json.load(f))

        # Encode
        print("  Encoding chunks...")
        bm25_idx = BM25Okapi([tok_raw(c["text"]) for c in slide_chunks])
        e5_emb   = e5.encode(["passage: "+c["text"] for c in e5_safe],
                              normalize_embeddings=True, batch_size=32, show_progress_bar=False)
        bge_emb  = bge.encode([c["text"] for c in safe_slide],
                              normalize_embeddings=True, batch_size=8, show_progress_bar=False)

        # Train LTR on dev
        X_tr, y_tr = [], []
        for q in dq:
            if not q["target_slides"]: continue
            tgt = {int(s) for s in q["target_slides"].split(",") if s.strip().isdigit()}
            bm25_scores = bm25_idx.get_scores(tok_raw(q["question"]))
            br = sorted(enumerate(bm25_scores), key=lambda x: x[1], reverse=True)[:50]
            q_emb = bge.encode([q["question"]], normalize_embeddings=True)[0]
            bge_scores = bge_emb @ q_emb
            dr = sorted(enumerate(bge_scores), key=lambda x: x[1], reverse=True)[:50]
            b_map = {tuple(safe_slide[i]["slide_numbers"]): (r+1, s) for r,(i,s) in enumerate(br) if i < len(safe_slide)}
            d_map = {tuple(safe_slide[i]["slide_numbers"]): (r+1, float(s)) for r,(i,s) in enumerate(dr)}
            cands = {tuple(c["slide_numbers"]): c for c in
                     [safe_slide[i] for i,_ in br if i < len(safe_slide)] +
                     [safe_slide[i] for i,_ in dr]}
            for sn, chunk in cands.items():
                b_rank, b_sc = b_map.get(sn, (51, 0.0))
                d_rank, d_sc = d_map.get(sn, (51, 0.0))
                X_tr.append(ltr_feats(q["question"], chunk, b_sc, d_sc, b_rank, d_rank))
                y_tr.append(1 if set(chunk["slide_numbers"]) & tgt else 0)

        ltr_model = Pipeline([("sc", StandardScaler()),
                               ("clf", LogisticRegression(max_iter=1000, class_weight="balanced"))])
        ltr_model.fit(np.array(X_tr), np.array(y_tr))

        # Per-query scores for each method
        per_q = {m: [] for m in ["bm25_raw","bm25_glos","e5","bge","hybrid","ltr"]}

        for q, target in zip(tq, targets):
            # BM25
            bm25_scores = bm25_idx.get_scores(tok_raw(q["question"]))
            bm25_ranked = sorted(enumerate(bm25_scores), key=lambda x: x[1], reverse=True)[:50]
            bm25_res = [{**slide_chunks[i], "bm25_score": float(s)} for i,s in bm25_ranked if s > 0]

            bm25_glos_scores = bm25_idx.get_scores(tok_raw(expand(q["question"], glossary)))
            bm25_glos_ranked = sorted(enumerate(bm25_glos_scores), key=lambda x: x[1], reverse=True)[:50]
            bm25_glos_res = [{**slide_chunks[i], "bm25_score": float(s)} for i,s in bm25_glos_ranked if s > 0]

            # Dense
            q_emb_e5  = e5.encode(["query: "+q["question"]], normalize_embeddings=True)[0]
            q_emb_bge = bge.encode([q["question"]], normalize_embeddings=True)[0]
            e5_sc  = e5_emb  @ q_emb_e5
            bge_sc = bge_emb @ q_emb_bge
            e5_res  = [{**e5_safe[i],   "dense_score": float(e5_sc[i])}  for i in np.argsort(e5_sc)[::-1][:50]]
            bge_res = [{**safe_slide[i], "dense_score": float(bge_sc[i])} for i in np.argsort(bge_sc)[::-1][:50]]

            # Hybrid
            hybrid_res = rrf_fuse(bm25_res, bge_res)

            # LTR
            b_map2 = {tuple(r["slide_numbers"]): (i+1, r["bm25_score"]) for i,r in enumerate(bm25_res)}
            d_map2 = {tuple(r["slide_numbers"]): (i+1, r["dense_score"]) for i,r in enumerate(bge_res)}
            cands2 = {tuple(r["slide_numbers"]): r for r in bm25_res + bge_res}
            rows = []
            for sn, chunk in cands2.items():
                b_rank, b_sc = b_map2.get(sn, (51, 0.0))
                d_rank, d_sc = d_map2.get(sn, (51, 0.0))
                rows.append((chunk, ltr_feats(q["question"], chunk, b_sc, d_sc, b_rank, d_rank)))
            X_q = np.array([r[1] for r in rows])
            probs = ltr_model.predict_proba(X_q)[:, 1]
            ltr_res = [r[0] for r in sorted(zip([r[0] for r in rows], probs),
                                            key=lambda x: x[1], reverse=True)]

            per_q["bm25_raw"].append(mrr_q(bm25_res,     target))
            per_q["bm25_glos"].append(mrr_q(bm25_glos_res, target))
            per_q["e5"].append(mrr_q(e5_res,           target))
            per_q["bge"].append(mrr_q(bge_res,          target))
            per_q["hybrid"].append(mrr_q(hybrid_res,    target))
            per_q["ltr"].append(mrr_q(ltr_res,          target))

        # Print mean MRR
        print(f"\n  Per-method mean MRR on test:")
        for name, scores in per_q.items():
            print(f"    {name:<12} MRR={np.mean(scores):.4f}")

        # Wilcoxon tests
        print(f"\n  Wilcoxon signed-rank tests (metric: MRR per query):")
        wilcoxon_test(per_q["hybrid"],   per_q["bm25_raw"],  "Hybrid-RRF", "BM25-raw",   "H1")
        wilcoxon_test(per_q["bm25_glos"],per_q["bm25_raw"],  "BM25-glossy","BM25-raw",   "H2")
        wilcoxon_test(per_q["ltr"],      per_q["hybrid"],    "LTR",        "Hybrid-RRF", "H3")
        wilcoxon_test(per_q["bge"],      per_q["e5"],        "bge-m3",     "e5",         "dense")
