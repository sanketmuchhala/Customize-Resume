"""Clickable PDF coordinates for inline resume editing."""

from __future__ import annotations

from pathlib import Path

from pypdf import PdfReader

from tailor.render.lines import _squash


def pdf_edit_map(pdf: Path, tailored) -> list[dict]:
    removed = set(tailored.policy_dropped_ids) | set(tailored.dropped_ids)
    targets = [{"kind": "summary" if b.parent_id == "summary" else "bullet", "source_id": b.source_id,
                "text": b.final_text}
               for b in tailored.bullets if b.source_id not in removed]
    skills = {s.source_id: s for s in [*tailored.database_skills]}
    for category in tailored.skill_category_order:
        names = [skills[sid].name for sid in tailored.skill_ids
                 if sid in skills and skills[sid].category == category and sid not in removed]
        if names:
            targets.append({"kind": "skill", "source_id": f"skill:{category}", "category": category,
                            "text": f"{category}: {', '.join(names)}"})
    pending = {target["source_id"]: target for target in targets}
    found = []
    for page_number, page in enumerate(PdfReader(str(pdf)).pages, 1):
        chunks = []

        def visit(text, _, tm, __, size):
            if text.strip():
                chunks.append({"text": text, "x": tm[4], "y": tm[5], "size": size or 10})

        page.extract_text(visitor_text=visit)
        rows = []
        for chunk in sorted(chunks, key=lambda item: (item["y"], item["x"])):
            row = next((r for r in reversed(rows[-5:]) if abs(r["y"] - chunk["y"]) < 1.0), None)
            if row is None:
                row = dict(chunk)
                rows.append(row)
            else:
                row["text"] += chunk["text"]
                row["x"] = min(row["x"], chunk["x"])
        rows.sort(key=lambda r: -r["y"])  # top of the page first, so wrapped lines follow their start
        width = float(page.mediabox.width)
        height = float(page.mediabox.height)
        squashed = [_squash(row["text"]) for row in rows]
        used: set[int] = set()
        for index, row in enumerate(rows):
            if index in used or not squashed[index]:
                continue
            for source_id, target in list(pending.items()):
                want = _squash(target["text"])
                if want in squashed[index]:
                    end = index
                elif len(squashed[index]) >= 12 and want.startswith(squashed[index]):
                    # A line that wraps: follow the next rows until the whole text is matched.
                    got, end = squashed[index], index
                    while got != want and end + 1 < len(rows) and want.startswith(got + squashed[end + 1]):
                        end += 1
                        got += squashed[end]
                    if got != want:
                        continue
                else:
                    continue
                span = rows[index:end + 1]
                top = height - row["y"] - row["size"]
                bottom = height - span[-1]["y"] + span[-1]["size"] * 0.35
                found.append({
                    **{key: value for key, value in target.items() if key != "text"},
                    "page": page_number,
                    "x": round(max(0, min(r["x"] for r in span) / width * 100), 3),
                    "y": round(max(0, top / height * 100), 3),
                    "width": 90.0,
                    "height": round(max(1.5, (bottom - top) / height * 100), 3),
                    "lines": len(span),
                })
                used.update(range(index, end + 1))
                del pending[source_id]
                break
    return found
