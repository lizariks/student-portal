"""
Descriptive statistics for the extracted corpus.
Run after extraction.py.

Prints per-course stats required by the supervisor:
  - total slides
  - slides with / without notes
  - average words per slide (title + body)
  - average words per notes
  - section title slides
  - word count distribution (min / median / max)
"""

import json
import statistics
from pathlib import Path


def stats(slides: list[dict], course: str) -> None:
    total = len(slides)
    with_notes = sum(1 for s in slides if s["has_notes"])
    section_titles = sum(1 for s in slides if s["is_section_title"])
    lectures = len(set(s["lecture_id"] for s in slides))

    word_counts = [s["word_count"] for s in slides if not s["is_section_title"]]
    notes_wc = [s["notes_word_count"] for s in slides if s["has_notes"]]

    print(f"\n{'='*50}")
    print(f"Course: {course}")
    print(f"{'='*50}")
    print(f"Lectures (files):       {lectures}")
    print(f"Total slides:           {total}")
    print(f"Section title slides:   {section_titles}")
    print(f"Content slides:         {total - section_titles}")
    print(f"Slides WITH notes:      {with_notes}  ({100*with_notes/total:.0f}%)")
    print(f"Slides WITHOUT notes:   {total - with_notes}  ({100*(total-with_notes)/total:.0f}%)")

    if word_counts:
        print(f"\nWords per slide (title+body):")
        print(f"  min:    {min(word_counts)}")
        print(f"  median: {statistics.median(word_counts):.0f}")
        print(f"  mean:   {statistics.mean(word_counts):.0f}")
        print(f"  max:    {max(word_counts)}")
        print(f"  total:  {sum(word_counts)}")

    if notes_wc:
        print(f"\nWords per notes slide:")
        print(f"  min:    {min(notes_wc)}")
        print(f"  median: {statistics.median(notes_wc):.0f}")
        print(f"  mean:   {statistics.mean(notes_wc):.0f}")
        print(f"  max:    {max(notes_wc)}")

    # Per-lecture breakdown
    print(f"\nSlides per lecture:")
    lec_counts: dict[str, int] = {}
    for s in slides:
        lec_counts[s["lecture_id"]] = lec_counts.get(s["lecture_id"], 0) + 1
    for lec_id, count in sorted(lec_counts.items(), key=lambda x: x[1]):
        print(f"  {lec_id[:50]:<50} {count} slides")


if __name__ == "__main__":
    BASE = Path(__file__).parent.parent
    CORPUS = BASE / "data" / "corpus"

    for course in ["deep_learning", "active_ml"]:
        path = CORPUS / f"{course}.json"
        if not path.exists():
            print(f"[!] {path} not found — run extraction.py first")
            continue
        with open(path, encoding="utf-8") as f:
            slides = json.load(f)
        stats(slides, course)