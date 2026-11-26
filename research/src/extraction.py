"""
PPTX extraction pipeline.
Reads all .pptx files from a course folder and outputs a JSON corpus file.

Output schema per slide:
  course        - folder name (e.g. "deep_learning")
  lecture_id    - PPTX filename without extension
  lecture_index - position of this file in sorted list (1-based)
  slide_number  - slide position inside the file (1-based)
  title         - title placeholder text (empty string if absent)
  body          - all non-title text joined with newlines
  notes         - speaker notes (empty string if absent)
  has_notes     - bool
  is_section_title - True when slide has a title but no body (chapter divider)
  word_count    - words in title + body
  notes_word_count - words in notes
"""

import json
import re
from pathlib import Path
from pptx import Presentation
from pptx.util import Pt
from pptx.enum.text import PP_ALIGN


def _clean(text: str) -> str:
    """Collapse whitespace, strip leading/trailing spaces."""
    return re.sub(r"\s+", " ", text).strip()


def _extract_slide(slide) -> tuple[str, str, str]:
    """Return (title, body, notes) for a single slide."""
    title_text = ""
    body_parts = []

    for shape in slide.shapes:
        if not shape.has_text_frame:
            continue
        text = _clean(shape.text_frame.text)
        if not text:
            continue

        is_title = (
            shape.is_placeholder
            and shape.placeholder_format is not None
            and shape.placeholder_format.idx == 0
        )
        if is_title:
            title_text = text
        else:
            body_parts.append(text)

    notes = ""
    if slide.has_notes_slide:
        notes_tf = slide.notes_slide.notes_text_frame
        notes = _clean(notes_tf.text) if notes_tf else ""

    body = "\n".join(body_parts)
    return title_text, body, notes


def _is_section_title(title: str, body: str) -> bool:
    """Slide is a section divider if it has a title but essentially no body."""
    return bool(title) and len(body.split()) < 5


def extract_course(raw_dir: Path, course_name: str) -> list[dict]:
    """Extract all slides from all PPTX files in raw_dir/course_name."""
    course_dir = raw_dir / course_name
    pptx_files = sorted(course_dir.glob("*.pptx"))

    if not pptx_files:
        print(f"  [!] No .pptx files found in {course_dir}")
        return []

    slides = []
    for lec_idx, pptx_path in enumerate(pptx_files, start=1):
        lecture_id = pptx_path.stem
        try:
            prs = Presentation(pptx_path)
        except Exception as e:
            print(f"  [!] Cannot open {pptx_path.name}: {e}")
            continue

        for slide_num, slide in enumerate(prs.slides, start=1):
            title, body, notes = _extract_slide(slide)

            # Skip completely empty slides
            if not title and not body and not notes:
                continue

            word_count = len((title + " " + body).split())
            slides.append({
                "course":            course_name,
                "lecture_id":        lecture_id,
                "lecture_index":     lec_idx,
                "slide_number":      slide_num,
                "title":             title,
                "body":              body,
                "notes":             notes,
                "has_notes":         bool(notes),
                "is_section_title":  _is_section_title(title, body),
                "word_count":        word_count,
                "notes_word_count":  len(notes.split()) if notes else 0,
            })

        print(f"  [{lec_idx:02d}] {pptx_path.name.encode('utf-8', errors='replace').decode('utf-8')} -> {len(prs.slides)} slides")

    return slides


def save_corpus(slides: list[dict], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(slides, f, ensure_ascii=False, indent=2)
    print(f"  Saved {len(slides)} slides → {output_path}")


if __name__ == "__main__":
    BASE = Path(__file__).parent.parent
    RAW = BASE / "data" / "raw"
    CORPUS = BASE / "data" / "corpus"

    for course in ["deep_learning", "active_ml"]:
        print(f"\n=== Extracting: {course} ===")
        slides = extract_course(RAW, course)
        if slides:
            save_corpus(slides, CORPUS / f"{course}.json")