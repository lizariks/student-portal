"""
Full evaluation on TEST set.

Methods evaluated (all use slide chunks unless noted):
  BM25-raw          BM25 Okapi, raw tokenization
  BM25-glossary     BM25 + UA↔EN query expansion
  e5-slide          multilingual-e5-base, slide chunks
  bge-slide         BAAI/bge-m3, slide chunks
  bge-section       BAAI/bge-m3, section chunks
  Hybrid-RRF        BM25-raw + bge-slide, RRF fusion
  LTR               LogisticRegression trained on dev, re-ranks Hybrid candidates

Metrics: Recall@5, Recall@10, MRR, nDCG@10
"""

import json, csv, re, time
import numpy as np
from pathlib import Path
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


# ── Tokenizers ────────────────────────────────────────────────────────────────

def tok_raw(text):
    return re.findall(r"[а-яёіїєґa-z0-9]{2,}", text.lower())

def tok_lemma(text):
    if not PYMORPHY_OK:
        return tok_raw(text)
    return [_morph.parse(w)[0].normal_form for w in tok_raw(text)]


# ── Glossary ──────────────────────────────────────────────────────────────────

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


# ── Metrics ───────────────────────────────────────────────────────────────────

def recall_at_k(results, target, k):
    return 1.0 if any(set(r["slide_numbers"]) & target for r in results[:k]) else 0.0

def mrr(results, target):
    for i, r in enumerate(results, 1):
        if set(r["slide_numbers"]) & target:
            return 1.0 / i
    return 0.0

def ndcg_at_k(results, target, k):
    dcg = sum(
        1.0 / np.log2(i + 1)
        for i, r in enumerate(results[:k], 1)
        if set(r["slide_numbers"]) & target
    )
    idcg = 1.0 / np.log2(2)   # one relevant doc at rank 1
    return dcg / idcg if idcg > 0 else 0.0


# ── RRF ───────────────────────────────────────────────────────────────────────

def rrf_fuse(bm25_res, dense_res, chunks, top_k=50, k=60):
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
    return [
        b_score, float(d_score), rrf, title_ov,
        min(chunk.get("word_count", 0) / 500.0, 1.0),
        float(chunk.get("has_notes", False)),
        1.0 if b_rank == 1 else 0.0,
        1.0 if d_rank == 1 else 0.0,
    ]


# ── Evaluator ─────────────────────────────────────────────────────────────────

def evaluate(results_per_q, targets_per_q):
    r5, r10, mrrs, ndcgs = [], [], [], []
    for res, target in zip(results_per_q, targets_per_q):
        r5.append(recall_at_k(res, target, 5))
        r10.append(recall_at_k(res, target, 10))
        mrrs.append(mrr(res, target))
        ndcgs.append(ndcg_at_k(res, target, 10))
    n = len(r5)
    return {
        "R@5":    round(sum(r5)   / n, 4),
        "R@10":   round(sum(r10)  / n, 4),
        "MRR":    round(sum(mrrs) / n, 4),
        "nDCG@10":round(sum(ndcgs)/ n, 4),
        "n":      n,
    }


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
    t0 = time.time()
    bge = SentenceTransformer("BAAI/bge-m3")
    print(f"Loaded in {time.time()-t0:.1f}s\n")

    for course in ["deep_learning", "active_ml"]:
        print(f"\n{'='*65}")
        print(f"  COURSE: {course.upper()}  |  test questions: {sum(1 for q in test_q if q['course']==course)}")
        print(f"{'='*65}")

        tq = [q for q in test_q if q["course"] == course]
        dq = [q for q in dev_q  if q["course"] == course]
        targets = [{int(s) for s in q["target_slides"].split(",") if s.strip().isdigit()} for q in tq]

        # Load chunks
        def load(name):
            p = CHUNKS_DIR / course / f"chunks_{name}.json"
            with open(p, encoding="utf-8") as f:
                return json.load(f)

        slide_chunks   = load("slide")
        section_chunks = [c for c in load("section") if c["word_count"] <= 500]
        safe_slide     = [c for c in slide_chunks if c["word_count"] <= 500]

        # Load corpus for glossary
        with open(CORPUS_DIR / f"{course}.json", encoding="utf-8") as f:
            corpus = json.load(f)
        glossary = extract_glossary(corpus)

        # ── BM25 indexes ──────────────────────────────────────────────────────
        bm25_raw = BM25Okapi([tok_raw(c["text"]) for c in slide_chunks])

        # ── Dense indexes ─────────────────────────────────────────────────────
        print("  Encoding slide chunks (e5)...")
        e5 = SentenceTransformer("intfloat/multilingual-e5-base")
        e5_safe = [c for c in slide_chunks if c["word_count"] <= 380]
        e5_emb = e5.encode(
            ["passage: " + c["text"] for c in e5_safe],
            normalize_embeddings=True, batch_size=32, show_progress_bar=False
        )

        print("  Encoding slide chunks (bge-m3)...")
        bge_slide_emb = bge.encode(
            [c["text"] for c in safe_slide],
            normalize_embeddings=True, batch_size=8, show_progress_bar=False
        )

        print("  Encoding section chunks (bge-m3)...")
        bge_sect_emb = bge.encode(
            [c["text"] for c in section_chunks],
            normalize_embeddings=True, batch_size=8, show_progress_bar=False
        )
        print()

        # ── Search functions ──────────────────────────────────────────────────

        def bm25_search(query, chunks, index, top_k=50, expand_q=None):
            q = expand_q(query) if expand_q else query
            scores = index.get_scores(tok_raw(q))
            ranked = sorted(enumerate(scores), key=lambda x: x[1], reverse=True)
            return [{**chunks[i], "bm25_score": float(s)} for i, s in ranked[:top_k] if s > 0]

        def dense_search(query, chunks, embeddings, prefix="", top_k=50):
            q_emb = bge.encode([prefix + query], normalize_embeddings=True)[0] if "bge" in prefix or prefix=="" else \
                    e5.encode(["query: " + query], normalize_embeddings=True)[0]
            scores = embeddings @ q_emb
            ranked = np.argsort(scores)[::-1][:top_k]
            return [{**chunks[i], "dense_score": float(scores[i])} for i in ranked]

        def e5_search(query, top_k=50):
            q_emb = e5.encode(["query: " + query], normalize_embeddings=True)[0]
            scores = e5_emb @ q_emb
            ranked = np.argsort(scores)[::-1][:top_k]
            return [{**e5_safe[i], "dense_score": float(scores[i])} for i in ranked]

        def bge_slide_search(query, top_k=50):
            q_emb = bge.encode([query], normalize_embeddings=True)[0]
            scores = bge_slide_emb @ q_emb
            ranked = np.argsort(scores)[::-1][:top_k]
            return [{**safe_slide[i], "dense_score": float(scores[i])} for i in ranked]

        def bge_sect_search(query, top_k=50):
            q_emb = bge.encode([query], normalize_embeddings=True)[0]
            scores = bge_sect_emb @ q_emb
            ranked = np.argsort(scores)[::-1][:top_k]
            return [{**section_chunks[i], "dense_score": float(scores[i])} for i in ranked]

        # ── LTR: train on dev ─────────────────────────────────────────────────
        print("  Training LTR on dev set ...")
        X_tr, y_tr = [], []
        for q in dq:
            if not q["target_slides"]: continue
            tgt = {int(s) for s in q["target_slides"].split(",") if s.strip().isdigit()}
            br = bm25_search(q["question"], slide_chunks, bm25_raw)
            dr = bge_slide_search(q["question"])
            b_map = {tuple(c["slide_numbers"]): (i+1, c["bm25_score"]) for i, c in enumerate(br)}
            d_map = {tuple(c["slide_numbers"]): (i+1, c["dense_score"]) for i, c in enumerate(dr)}
            cands = {tuple(c["slide_numbers"]): c for c in br + dr}
            for sn, chunk in cands.items():
                b_rank, b_sc = b_map.get(sn, (51, 0.0))
                d_rank, d_sc = d_map.get(sn, (51, 0.0))
                X_tr.append(ltr_feats(q["question"], chunk, b_sc, d_sc, b_rank, d_rank))
                y_tr.append(1 if set(chunk["slide_numbers"]) & tgt else 0)

        ltr_model = Pipeline([
            ("sc",  StandardScaler()),
            ("clf", LogisticRegression(max_iter=1000, class_weight="balanced", C=1.0)),
        ])
        ltr_model.fit(np.array(X_tr), np.array(y_tr))
        print(f"  LTR trained on {len(X_tr)} samples (pos={sum(y_tr)})\n")

        # ── Run all methods on test ───────────────────────────────────────────
        methods = {
            "BM25-raw":      [],
            "BM25-glossary": [],
            "e5-slide":      [],
            "bge-slide":     [],
            "bge-section":   [],
            "Hybrid-RRF":    [],
            "LTR":           [],
        }

        for q in tq:
            br_raw  = bm25_search(q["question"], slide_chunks, bm25_raw)
            br_glos = bm25_search(q["question"], slide_chunks, bm25_raw,
                                  expand_q=lambda x: expand(x, glossary))
            e5_res  = e5_search(q["question"])
            bge_sl  = bge_slide_search(q["question"])
            bge_sec = bge_sect_search(q["question"])
            hybrid  = rrf_fuse(br_raw, bge_sl, safe_slide)

            # LTR re-rank
            b_map = {tuple(c["slide_numbers"]): (i+1, c["bm25_score"]) for i, c in enumerate(br_raw)}
            d_map = {tuple(c["slide_numbers"]): (i+1, c["dense_score"]) for i, c in enumerate(bge_sl)}
            cands = {tuple(c["slide_numbers"]): c for c in br_raw + bge_sl}
            rows = []
            for sn, chunk in cands.items():
                b_rank, b_sc = b_map.get(sn, (51, 0.0))
                d_rank, d_sc = d_map.get(sn, (51, 0.0))
                rows.append((chunk, ltr_feats(q["question"], chunk, b_sc, d_sc, b_rank, d_rank)))
            X_q = np.array([r[1] for r in rows])
            probs = ltr_model.predict_proba(X_q)[:, 1]
            ltr_res = [r[0] for r in sorted(zip([r[0] for r in rows], probs),
                                            key=lambda x: x[1], reverse=True)]

            methods["BM25-raw"].append(br_raw[:10])
            methods["BM25-glossary"].append(br_glos[:10])
            methods["e5-slide"].append(e5_res[:10])
            methods["bge-slide"].append(bge_sl[:10])
            methods["bge-section"].append(bge_sec[:10])
            methods["Hybrid-RRF"].append(hybrid[:10])
            methods["LTR"].append(ltr_res[:10])

        # ── Print results table ───────────────────────────────────────────────
        print(f"  {'Method':<16} {'R@5':>6} {'R@10':>6} {'MRR':>7} {'nDCG@10':>9}  n")
        print(f"  {'-'*55}")
        for name, res_list in methods.items():
            m = evaluate(res_list, targets)
            print(f"  {name:<16} {m['R@5']:>6.4f} {m['R@10']:>6.4f} {m['MRR']:>7.4f} {m['nDCG@10']:>9.4f}  {m['n']}")