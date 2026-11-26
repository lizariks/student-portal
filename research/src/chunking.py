"""
Three chunking strategies required by the supervisor:

  slide   — one slide (title + body + notes) + context header
  window  — 2-3 adjacent slides merged
  section — all slides between two section-title slides

Each chunk carries full metadata for retrieval and LTR features:
  course, lecture_id, lecture_index, slide_numbers, chunk_type,
  has_notes, word_count, context_header, text
"""

import json
from pathlib import Path


# ── helpers ──────────────────────────────────────────────────────────────────

def _slide_text(slide: dict, include_notes: bool = True) -> str:
    parts = []
    if slide["title"]:
        parts.append(slide["title"])
    if slide["body"]:
        parts.append(slide["body"])
    if include_notes and slide["notes"]:
        parts.append(slide["notes"])
    return "\n".join(parts).strip()


def _context_header(course: str, lecture_id: str, section_title: str) -> str:
    parts = [f"Курс: {course}", f"Лекція: {lecture_id}"]
    if section_title:
        parts.append(f"Розділ: {section_title}")
    return " | ".join(parts)


def _find_nearest_section(slides: list[dict], idx: int) -> str:
    """Return the title of the most recent section-title slide before idx."""
    for i in range(idx - 1, -1, -1):
        if slides[i]["is_section_title"]:
            return slides[i]["title"]
    return ""


# ── strategy 1: one slide = one chunk ────────────────────────────────────────

def chunk_by_slide(slides: list[dict]) -> list[dict]:
    chunks = []
    for i, s in enumerate(slides):
        if s["is_section_title"]:
            continue
        text = _slide_text(s)
        if not text:
            continue

        section = _find_nearest_section(slides, i)
        header = _context_header(s["course"], s["lecture_id"], section)

        chunks.append({
            "course":         s["course"],
            "lecture_id":     s["lecture_id"],
            "lecture_index":  s["lecture_index"],
            "slide_numbers":  [s["slide_number"]],
            "chunk_type":     "slide",
            "has_notes":      s["has_notes"],
            "word_count":     s["word_count"] + s["notes_word_count"],
            "context_header": header,
            "text":           f"{header}\n\n{text}",
        })
    return chunks


# ── strategy 2: window of W adjacent slides ───────────────────────────────────

def chunk_by_window(slides: list[dict], window: int = 3) -> list[dict]:
    """Slide window with step=1 and overlap of (window-1) slides."""
    # Work per lecture to avoid merging across files
    lectures: dict[str, list[dict]] = {}
    for s in slides:
        lectures.setdefault(s["lecture_id"], []).append(s)

    chunks = []
    for lec_slides in lectures.values():
        content = [s for s in lec_slides if not s["is_section_title"]]
        if not content:
            continue

        for start in range(0, len(content), max(1, window - 1)):
            group = content[start : start + window]
            combined_text = "\n\n".join(
                _slide_text(s) for s in group if _slide_text(s)
            )
            if not combined_text:
                continue

            s0 = group[0]
            section = _find_nearest_section(lec_slides, lec_slides.index(s0))
            header = _context_header(s0["course"], s0["lecture_id"], section)

            chunks.append({
                "course":         s0["course"],
                "lecture_id":     s0["lecture_id"],
                "lecture_index":  s0["lecture_index"],
                "slide_numbers":  [s["slide_number"] for s in group],
                "chunk_type":     f"window_{window}",
                "has_notes":      any(s["has_notes"] for s in group),
                "word_count":     sum(
                    s["word_count"] + s["notes_word_count"] for s in group
                ),
                "context_header": header,
                "text":           f"{header}\n\n{combined_text}",
            })
    return chunks


# ── strategy 3: section = slides between title slides ─────────────────────────

def chunk_by_section(slides: list[dict]) -> list[dict]:
    lectures: dict[str, list[dict]] = {}
    for s in slides:
        lectures.setdefault(s["lecture_id"], []).append(s)

    chunks = []
    for lec_slides in lectures.values():
        # Split into sections at every section-title slide
        sections: list[tuple[str, list[dict]]] = []
        current_title = ""
        current_group: list[dict] = []

        for s in lec_slides:
            if s["is_section_title"]:
                if current_group:
                    sections.append((current_title, current_group))
                current_title = s["title"]
                current_group = []
            else:
                current_group.append(s)
        if current_group:
            sections.append((current_title, current_group))

        for sec_title, group in sections:
            combined_text = "\n\n".join(
                _slide_text(s) for s in group if _slide_text(s)
            )
            if not combined_text:
                continue

            s0 = group[0]
            header = _context_header(s0["course"], s0["lecture_id"], sec_title)

            chunks.append({
                "course":         s0["course"],
                "lecture_id":     s0["lecture_id"],
                "lecture_index":  s0["lecture_index"],
                "slide_numbers":  [s["slide_number"] for s in group],
                "chunk_type":     "section",
                "has_notes":      any(s["has_notes"] for s in group),
                "word_count":     sum(
                    s["word_count"] + s["notes_word_count"] for s in group
                ),
                "context_header": header,
                "text":           f"{header}\n\n{combined_text}",
            })
    return chunks


# ── run all strategies + print stats ─────────────────────────────────────────

def _chunk_stats(chunks: list[dict], label: str) -> None:
    if not chunks:
        print(f"  {label}: 0 chunks")
        return
    wcs = [c["word_count"] for c in chunks]
    import statistics
    print(f"  {label}:")
    print(f"    chunks:        {len(chunks)}")
    print(f"    words min/med/max: {min(wcs)} / {statistics.median(wcs):.0f} / {max(wcs)}")
    print(f"    with notes:    {sum(1 for c in chunks if c['has_notes'])}")


def build_all_chunks(course: str, corpus_dir: Path, output_dir: Path) -> None:
    path = corpus_dir / f"{course}.json"
    with open(path, encoding="utf-8") as f:
        slides = json.load(f)

    print(f"\n=== Chunking: {course} ===")
    strategies = {
        "slide":     chunk_by_slide(slides),
        "window_3":  chunk_by_window(slides, window=3),
        "section":   chunk_by_section(slides),
    }

    for name, chunks in strategies.items():
        out = output_dir / course / f"chunks_{name}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(chunks, f, ensure_ascii=False, indent=2)
        _chunk_stats(chunks, name)


if __name__ == "__main__":
    BASE = Path(__file__).parent.parent
    CORPUS = BASE / "data" / "corpus"
    CHUNKS = BASE / "data" / "chunks"

    for course in ["deep_learning", "active_ml"]:
        build_all_chunks(course, CORPUS, CHUNKS)
