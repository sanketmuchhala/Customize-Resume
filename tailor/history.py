"""Undo and redo for the export page, kept in the database.

A run's history is a numbered list of states. The head is the state the run is in
now. A new edit after an undo drops the states after the head, as in any editor.
Step 1 is the state before the first edit, so everything can be undone.
"""

from __future__ import annotations

from sqlalchemy import delete, select

from tailor.db import HeadRow, HistoryRow, SkillsDB
from tailor.models import TailoredResume

MAX_STEPS = 200


class History:
    def __init__(self, db: SkillsDB):
        self.db = db

    def _head(self, s, run_id: str) -> int:
        row = s.get(HeadRow, run_id)
        return row.seq if row else 0

    def _set_head(self, s, run_id: str, seq: int) -> None:
        row = s.get(HeadRow, run_id)
        if row is None:
            s.add(HeadRow(run_id=run_id, seq=seq))
        else:
            row.seq = seq

    def record(self, before: TailoredResume, after: TailoredResume, label: str) -> None:
        """Save an edit: before is the state it started from, after is the new state."""
        with self.db.session() as s:
            run_id = after.run_id
            head = self._head(s, run_id)
            if head == 0:
                s.add(HistoryRow(run_id=run_id, seq=1, label="Before your edits",
                                 data=before.model_dump(mode="json")))
                head = 1
            s.execute(delete(HistoryRow).where(HistoryRow.run_id == run_id, HistoryRow.seq > head))
            s.add(HistoryRow(run_id=run_id, seq=head + 1, label=label[:200], data=after.model_dump(mode="json")))
            self._set_head(s, run_id, head + 1)
            s.execute(delete(HistoryRow).where(HistoryRow.run_id == run_id,
                                               HistoryRow.seq <= head + 1 - MAX_STEPS))
            s.commit()

    def note(self, t: TailoredResume, label: str) -> None:
        """Record a change made elsewhere (rewrite, placement) once editing has started."""
        with self.db.session() as s:
            if self._head(s, t.run_id) == 0:
                return
        self.record(t, t, label)

    def go(self, run_id: str, seq: int) -> TailoredResume | None:
        """Move the head to step seq and return that state, or None if there is no such step."""
        with self.db.session() as s:
            row = s.scalars(select(HistoryRow).where(HistoryRow.run_id == run_id, HistoryRow.seq == seq)).first()
            if row is None:
                return None
            self._set_head(s, run_id, seq)
            s.commit()
            return TailoredResume.model_validate(row.data)

    def undo(self, run_id: str) -> TailoredResume | None:
        with self.db.session() as s:
            head = self._head(s, run_id)
        return self.go(run_id, head - 1) if head > 1 else None

    def redo(self, run_id: str) -> TailoredResume | None:
        with self.db.session() as s:
            head = self._head(s, run_id)
        return self.go(run_id, head + 1) if head else None

    def state(self, run_id: str) -> dict:
        with self.db.session() as s:
            head = self._head(s, run_id)
            rows = list(s.scalars(select(HistoryRow).where(HistoryRow.run_id == run_id).order_by(HistoryRow.seq)))
            steps = [{"seq": r.seq, "label": r.label, "created_at": r.created_at.isoformat(),
                      "current": r.seq == head} for r in rows]
        last = steps[-1]["seq"] if steps else 0
        return {"head": head, "can_undo": head > 1, "can_redo": 0 < head < last, "steps": steps}

    def forget(self, run_id: str) -> None:
        with self.db.session() as s:
            s.execute(delete(HistoryRow).where(HistoryRow.run_id == run_id))
            s.execute(delete(HeadRow).where(HeadRow.run_id == run_id))
            s.commit()
