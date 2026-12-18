"""Chat on the export page: a request in plain words becomes a list of EditOps.

The model sees the resume as it is now (line ids and text), the master lines that
are not shown, and the skills you could add. It never sees the job description.
It answers with ops only; nothing is applied here. Each op is checked by the
Editor; reworded lines that fail get one retry with the reasons, and anything
still failing comes back with the closest version that passes.
"""

from __future__ import annotations

import json

from pydantic import BaseModel, ValidationError

from tailor.edits import EditOp, Editor, OpResult
from tailor.llm.base import CachedLLM, LLMError
from tailor.models import MasterResume, Severity, TailoredResume

PROMPT_VERSION = "chat-v1"
MAX_OPS = 20

SYSTEM = """You edit a resume for its owner. You turn their request into edit operations.

You get JSON with the request, the resume as it is now (every line has an "id"),
"not_shown" (lines from the owner's master resume that can be added back) and
"skills_you_can_add". Return JSON only:
{"reply": "<one or two plain sentences on what you changed or why you could not>",
 "ops": [ ... ]}

Operations:
- {"op": "set_bullet", "id": "<line id>", "text": "<new wording>"}
- {"op": "revert_bullet", "id": "<line id>"}  back to the master wording
- {"op": "remove", "id": "<line, role, project, skill or dbskill id>"}
- {"op": "restore", "id": "<id from not_shown, removed, or a master skill id>"}
- {"op": "move", "id": "<line or skill id>", "to": <new 0-based position among its siblings>}
- {"op": "add_skill", "name": "<a name from skills_you_can_add>", "category": "<skills line>"}

Hard rules:
- Never add information. A reworded line keeps every number, date, tool, product
  and name of its current text and adds none. Do not invent results or skills.
- Only use ids that appear in the input. Only add skills from skills_you_can_add.
- No em dashes or en dashes. Never use: {banned}.
- If the request needs facts that are not in the input, return no ops and say so
  in "reply", naming what is missing.
- Change only what was asked."""

RETRY = """These operations broke the rules and were not applied. Fix only these and
return the same JSON format. Keep every fact of each line's current text and add none."""


class ChatResult(BaseModel):
    reply: str
    results: list[OpResult]
    errors: list[str] = []


def outline(t: TailoredResume, master: MasterResume, ed: Editor) -> dict:
    """The resume as the model sees it: ids and text, nothing from the JD."""
    gone = set(t.excluded_ids)
    shown_ids = {b.source_id for b in t.bullets}
    sections = []
    if (b := next((b for b in t.bullets if b.parent_id == "summary"), None)) is not None:
        sections.append({"section": "Summary", "lines": [{"id": b.source_id, "text": b.final_text}]})
    for kind, ids in (("Experience", t.role_ids), ("Projects", t.project_ids), ("Education", t.education_ids)):
        for pid in ids:
            lines = [{"id": b.source_id, "text": b.final_text} for b in t.bullets
                     if b.parent_id == pid and b.source_id not in gone]
            sections.append({"section": kind, "id": pid, "name": ed.where(pid), "removed": pid in gone,
                             "lines": lines})
    skills = {}
    for cat in t.skill_category_order:
        items = [{"id": s, "name": ed.skills[s].name} for s in t.skill_ids if ed.skills[s].category == cat]
        items += [{"id": p.key, "name": p.name} for p in t.placed_skills
                  if p.category == cat and p.key not in gone]
        skills[cat] = items
    parents = set(t.role_ids + t.project_ids + t.education_ids) | {"summary"}
    not_shown = [{"id": sid, "parent": ed.parent_of[sid], "where": ed.where(ed.parent_of[sid]), "text": mb.text}
                 for sid, mb in ed.master_bullets.items()
                 if ed.parent_of.get(sid) in parents and sid not in shown_ids]
    removed = [{"id": i, "what": ed.where(i)} for i in t.excluded_ids]
    can_add = [s.name for s in master.skills if s.source_id not in t.skill_ids]
    can_add += [k.name for k in ed.known if k.proven and not k.on_master
                and not any(p.skill_id == k.id and p.key not in gone for p in t.placed_skills)]
    return {"resume": sections, "skills_lines": skills, "removed": removed, "not_shown": not_shown,
            "skills_you_can_add": sorted(set(can_add), key=str.lower)}


def _ops(raw) -> tuple[str, list[EditOp], list[str]]:
    reply, ops, errors = "", [], []
    if isinstance(raw, dict):
        reply = str(raw.get("reply") or "")[:600]
        items = raw.get("ops") or []
    else:
        items = raw if isinstance(raw, list) else []
    for it in items[:MAX_OPS]:
        try:
            ops.append(EditOp.model_validate(it))
        except ValidationError:
            errors.append(f"Skipped an operation the app does not understand: {json.dumps(it)[:160]}")
    return reply, ops, errors


def propose(message: str, t: TailoredResume, master: MasterResume, ed_factory, llm: CachedLLM,
            banned: list[str]) -> ChatResult:
    """Ask the model for ops, check them, retry failed rewordings once, and report. Applies nothing."""
    ed: Editor = ed_factory()
    system = SYSTEM.replace("{banned}", ", ".join(banned))
    payload = {"request": message.strip()[:2000], **outline(t, master, ed)}
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]
    try:
        raw = llm.ask_json("chat", PROMPT_VERSION, messages)
    except LLMError as e:
        return ChatResult(reply="The model could not be reached, so nothing was proposed.", results=[],
                          errors=[str(e)])
    reply, ops, errors = _ops(raw)
    results = ed_factory().check_all(ops)

    failed = [r for r in results if not r.ok and r.op.op == "set_bullet" and r.issues]
    if failed:
        note = [{"op": r.op.model_dump(exclude_defaults=True), "problems": [i.message for i in r.issues
                                                                             if i.severity == Severity.error]}
                for r in failed]
        try:
            raw2 = llm.ask_json("chat", PROMPT_VERSION, messages + [
                {"role": "assistant", "content": json.dumps(raw, ensure_ascii=False)},
                {"role": "user", "content": RETRY + "\n" + json.dumps(note, ensure_ascii=False)}])
            _, fixes, more = _ops(raw2)
            errors += more
            by_id = {f.id: f for f in fixes if f.op == "set_bullet"}
            if by_id:
                ops = [by_id.get(r.op.id, r.op) if r in failed else r.op for r in results]
                results = ed_factory().check_all(ops)
        except LLMError as e:
            errors.append(str(e))
    if not reply:
        reply = "Here is what I would change." if ops else "I could not turn that into a change."
    return ChatResult(reply=reply, results=results, errors=errors)
