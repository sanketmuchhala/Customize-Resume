"""Phase 8: the collaborative export page. Checked edits, chat, undo and redo, versions, live preview."""

import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from tailor.api import create_app
from tailor.config import load_settings
from tailor.edits import _drop_clauses, word_diff
from tailor.llm.base import CachedLLM
from tailor.llm.fake import FakeProvider
from tests.fixtures.build_docx import build
from tests.fixtures.jds import CLEAN_JD

B1 = "role.northwind-labs.security-analyst.b1"
B2 = "role.northwind-labs.security-analyst.b2"
B3 = "role.northwind-labs.security-analyst.b3"
ORIG1 = "Triaged 150+ weekly SIEM alerts in Splunk and escalated confirmed incidents"
HEAD = "Triaged 150+ weekly SIEM alerts in Splunk"  # the start of line 1


def rewriter(step, messages):
    items = json.loads(messages[1]["content"])["bullets"]
    return {"bullets": [{"id": b["id"], "text": b["text"]} for b in items]}


@pytest.fixture
def env(tmp_path):
    docx = build(tmp_path / "data" / "master" / "Master.docx")
    settings = replace(load_settings(), master_docx=docx,
                       master_json=tmp_path / "data" / "master" / "master_resume.json",
                       runs_dir=tmp_path / "data" / "runs", cache_dir=tmp_path / "data" / "cache")
    chat = {"answers": [], "seen": []}

    def chat_step(step, messages):
        chat["seen"].append(messages)
        return chat["answers"].pop(0)

    provider = FakeProvider({
        "extract": lambda s, m: {"tools": ["Splunk", "Python", "Kubernetes"], "frameworks": ["PCI DSS"]},
        "rewrite": rewriter, "chat": chat_step})
    c = TestClient(create_app(settings, llm_factory=lambda s: CachedLLM(provider, None)))
    assert c.post("/api/master/import").status_code == 200
    assert c.post("/api/master/accept-draft").status_code == 200
    rid = c.post("/api/runs", json={"jd": CLEAN_JD, "company": "Acme"}).json()["run_id"]
    assert c.post(f"/api/runs/{rid}/rewrite").status_code == 200
    return c, rid, chat


def run(c, rid):
    return c.get(f"/api/runs/{rid}").json()["run"]


def text_of(t, sid):
    return next(b["final_text"] for b in t["bullets"] if b["source_id"] == sid)


def edit(c, rid, *ops, **kw):
    return c.post(f"/api/runs/{rid}/edits", json={"ops": list(ops), **kw})


# ---------- inline edits ----------

def test_valid_rewording_is_applied_with_a_diff_and_can_be_undone_and_redone(env):
    c, rid, _ = env
    new = "Escalated confirmed incidents after triaging 150+ weekly SIEM alerts in Splunk"
    r = edit(c, rid, {"op": "set_bullet", "id": B1, "text": new})
    assert r.status_code == 200, r.text
    body = r.json()
    res = body["results"][0]
    assert res["ok"] and res["before"] == ORIG1 and res["after"] == new
    assert ("ins", "Escalated confirmed incidents after triaging") in [tuple(x) for x in res["diff"]]
    assert text_of(body["run"], B1) == new and body["history"]["can_undo"]
    assert [s["label"] for s in body["history"]["steps"]] == ["Before your edits",
                                                              "Reword Northwind Labs (Security Analyst), line 1"]

    r = c.post(f"/api/runs/{rid}/undo").json()
    assert text_of(r["run"], B1) == ORIG1 and text_of(run(c, rid), B1) == ORIG1
    assert r["history"]["can_redo"] and not r["history"]["can_undo"]
    assert c.post(f"/api/runs/{rid}/undo").status_code == 409
    r = c.post(f"/api/runs/{rid}/redo").json()
    assert text_of(run(c, rid), B1) == new and not r["history"]["can_redo"]


def test_new_edit_after_undo_drops_the_redo_steps(env):
    c, rid, _ = env
    edit(c, rid, {"op": "move", "id": B3, "to": 0})
    c.post(f"/api/runs/{rid}/undo")
    edit(c, rid, {"op": "remove", "id": B2})
    h = c.get(f"/api/runs/{rid}/history").json()
    assert [s["label"] for s in h["steps"]][-1].startswith("Remove") and len(h["steps"]) == 2
    assert not h["can_redo"]


def test_added_tool_is_refused_with_the_closest_valid_alternative(env):
    c, rid, _ = env
    wanted = HEAD + ", escalated confirmed incidents, and hardened Kubernetes clusters"
    r = edit(c, rid, {"op": "set_bullet", "id": B1, "text": wanted})
    assert r.status_code == 422
    res = r.json()["results"][0]
    assert not res["ok"] and "Kubernetes" in res["reason"]
    assert res["alternative"]["text"] == "Triaged 150+ weekly SIEM alerts in Splunk, escalated confirmed incidents"
    assert "Kubernetes" in res["alternative_note"]
    assert text_of(run(c, rid), B1) == ORIG1  # nothing applied
    # The alternative itself passes.
    assert edit(c, rid, res["alternative"]).status_code == 200


def test_changed_number_has_no_valid_rewording_so_it_says_so(env):
    c, rid, _ = env
    r = edit(c, rid, {"op": "set_bullet", "id": B1,
                      "text": ORIG1.replace("150+", "300+")})
    res = r.json()["results"][0]
    assert r.status_code == 422 and "300" in res["reason"]
    assert res["alternative"] is None and "current wording" in res["alternative_note"]


def test_dashes_are_fixed_in_the_alternative(env):
    c, rid, _ = env
    r = edit(c, rid, {"op": "set_bullet", "id": B1,
                      "text": HEAD + " — escalated confirmed incidents"})
    res = r.json()["results"][0]
    assert r.status_code == 422
    assert res["alternative"]["text"] == "Triaged 150+ weekly SIEM alerts in Splunk, escalated confirmed incidents"


def test_edits_are_all_or_nothing(env):
    c, rid, _ = env
    r = edit(c, rid, {"op": "remove", "id": B2},
             {"op": "set_bullet", "id": B1, "text": "Triaged 999 alerts in Splunk and escalated confirmed incidents"})
    assert r.status_code == 422
    t = run(c, rid)
    assert B2 not in t["excluded_ids"]
    assert not c.get(f"/api/runs/{rid}/history").json()["steps"]


def test_check_only_reports_without_changing_anything(env):
    c, rid, _ = env
    r = edit(c, rid, {"op": "remove", "id": B2}, check_only=True).json()
    assert r["results"][0]["ok"] and B2 not in run(c, rid)["excluded_ids"]


def test_remove_restore_move_and_master_skills(env):
    c, rid, _ = env
    assert edit(c, rid, {"op": "remove", "id": B2}).status_code == 200
    assert B2 in run(c, rid)["excluded_ids"]
    assert edit(c, rid, {"op": "remove", "id": B2}).status_code == 422  # already removed
    assert edit(c, rid, {"op": "restore", "id": B2}).status_code == 200
    assert B2 not in run(c, rid)["excluded_ids"]

    assert edit(c, rid, {"op": "move", "id": B3, "to": 0}).status_code == 200
    order = [b["source_id"] for b in run(c, rid)["bullets"] if b["parent_id"].startswith("role.northwind")]
    assert order == [B3, B1, B2]

    assert edit(c, rid, {"op": "remove", "id": "skill.wireshark"}).status_code == 200
    assert "skill.wireshark" not in run(c, rid)["skill_ids"]
    r = edit(c, rid, {"op": "add_skill", "name": "wireshark"})
    assert r.status_code == 200 and r.json()["results"][0]["summary"] == 'Add "Wireshark" to the Security line'
    ids = run(c, rid)["skill_ids"]
    assert ids.index("skill.wireshark") == ids.index("skill.nessus") + 1  # back in its master place

    r = edit(c, rid, {"op": "move", "id": "skill.git", "to": 0})
    assert r.status_code == 200
    dev = [s for s in run(c, rid)["skill_ids"] if s in ("skill.git", "skill.bash", "skill.python-automation-flask")]
    assert dev[0] == "skill.git"


def test_skills_never_come_from_nowhere(env):
    c, rid, _ = env
    r = edit(c, rid, {"op": "add_skill", "name": "Kubernetes"})
    assert r.status_code == 422 and "Skills page" in r.json()["results"][0]["reason"]
    sid = c.post("/api/skills", json={"name": "Kubernetes", "category": "Development"}).json()["id"]
    r = edit(c, rid, {"op": "add_skill", "name": "Kubernetes"})
    assert r.status_code == 422 and "no evidence" in r.json()["results"][0]["reason"]
    c.put(f"/api/skills/{sid}", json={"name": "Kubernetes", "category": "Development",
                                      "evidence": ["proj.home-soc-lab"]})
    r = edit(c, rid, {"op": "add_skill", "name": "Kubernetes"})
    assert r.status_code == 200, r.text
    placed = run(c, rid)["placed_skills"]
    assert any(p["name"] == "Kubernetes" and p["suggested_by"] == "you" for p in placed)
    # Placing again from the Skills page keeps it (here as the answer to the JD's "Kubernetes").
    c.post(f"/api/runs/{rid}/placement")
    assert [p["name"] for p in run(c, rid)["placed_skills"]].count("Kubernetes") == 1


def test_unknown_ids_are_refused(env):
    c, rid, _ = env
    for op in ({"op": "set_bullet", "id": "nope", "text": "Did things"}, {"op": "remove", "id": "nope"},
               {"op": "restore", "id": "nope"}, {"op": "move", "id": "nope", "to": 1}):
        assert edit(c, rid, op).status_code == 422
    assert edit(c, rid, {"op": "explode", "id": B1}).status_code == 422  # not an op at all


# ---------- chat ----------

def test_chat_proposes_without_applying_and_never_sees_the_jd(env):
    c, rid, chat = env
    chat["answers"].append({"reply": "Moved the Nessus line up and tightened it.", "ops": [
        {"op": "move", "id": B3, "to": 0},
        {"op": "set_bullet", "id": B3,
         "text": "Ran monthly Nessus scans across 4 subnets, tracking fixes to closure"}]})
    r = c.post(f"/api/runs/{rid}/chat", json={"message": "Put the scanning line first and tighten it"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["reply"].startswith("Moved") and [x["ok"] for x in body["results"]] == [True, True]
    assert run(c, rid)["bullets"][0]["source_id"] == B1  # proposal only

    sent = json.dumps(chat["seen"][0])
    assert "Put the scanning line first" in sent and ORIG1 in sent
    assert CLEAN_JD[:60] not in sent and "PCI DSS" not in sent

    ops = [x["op"] for x in body["results"]]
    assert edit(c, rid, *ops, label="Chat: put the scanning line first").status_code == 200
    assert c.get(f"/api/runs/{rid}/history").json()["steps"][-1]["label"] == "Chat: put the scanning line first"


def test_chat_retries_a_failed_rewording_once(env):
    c, rid, chat = env
    chat["answers"] += [
        {"reply": "Done.", "ops": [{"op": "set_bullet", "id": B1,
                                    "text": HEAD + " and Sentinel, escalating confirmed incidents"}]},
        {"ops": [{"op": "set_bullet", "id": B1, "text": HEAD + ", escalating confirmed incidents"}]},
    ]
    body = c.post(f"/api/runs/{rid}/chat", json={"message": "Mention Sentinel"}).json()
    assert len(chat["seen"]) == 2 and "Sentinel" in json.dumps(chat["seen"][1][-1])
    assert body["results"][0]["ok"] and "Sentinel" not in body["results"][0]["after"]


def test_chat_failure_still_offers_the_alternative(env):
    c, rid, chat = env
    bad = {"op": "set_bullet", "id": B1, "text": HEAD + ", escalated confirmed incidents, and cut response time by 40%"}
    chat["answers"] += [{"reply": "Added the result.", "ops": [bad]}, {"ops": [bad]}]
    res = c.post(f"/api/runs/{rid}/chat", json={"message": "add that I cut response time 40%"}).json()["results"][0]
    assert not res["ok"] and "40" in res["reason"]
    assert res["alternative"]["text"] == "Triaged 150+ weekly SIEM alerts in Splunk, escalated confirmed incidents"


def test_chat_with_nothing_to_do(env):
    c, rid, chat = env
    chat["answers"].append({"reply": "Your resume does not say what the team size was.", "ops": []})
    body = c.post(f"/api/runs/{rid}/chat", json={"message": "Say I led a team of 10"}).json()
    assert body["results"] == [] and "team size" in body["reply"]


# ---------- versions ----------

def test_snapshot_and_go_back_to_it(env):
    c, rid, _ = env
    edit(c, rid, {"op": "remove", "id": B2})
    h = c.post(f"/api/runs/{rid}/snapshots", json={"name": "Short version"}).json()
    snap = next(v for v in h["versions"] if v["label"] == "Short version")
    assert [v["label"] for v in h["versions"]][:1] == ["Analyzed"]
    edit(c, rid, {"op": "restore", "id": B2})
    assert B2 not in run(c, rid)["excluded_ids"]
    r = c.post(f"/api/runs/{rid}/versions/{snap['id']}/restore")
    assert r.status_code == 200 and B2 in run(c, rid)["excluded_ids"]
    assert r.json()["history"]["steps"][-1]["label"] == "Went back to the version “Short version”"
    c.post(f"/api/runs/{rid}/undo")
    assert B2 not in run(c, rid)["excluded_ids"]
    assert c.post(f"/api/runs/{rid}/versions/99999/restore").status_code == 404


@pytest.mark.libreoffice
def test_live_preview_and_export_from_any_version(env):
    c, rid, _ = env
    first = c.post(f"/api/runs/{rid}/draft").json()
    assert first["pdf"] and first["pages"] >= 1
    assert c.post(f"/api/runs/{rid}/draft").json()["key"] == first["key"]  # unchanged: no new render
    img = c.get(f"/api/runs/{rid}/draft/1.png")
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    edit(c, rid, {"op": "remove", "id": B2})
    assert c.post(f"/api/runs/{rid}/draft").json()["key"] != first["key"]
    assert run(c, rid)["page_count"] is None  # the preview does not export

    analyzed = c.get(f"/api/runs/{rid}/history").json()["versions"][0]
    r = c.post(f"/api/runs/{rid}/versions/{analyzed['id']}/export")
    assert r.status_code == 200 and any(f.endswith(".pdf") for f in r.json()["files"])
    assert c.get(f"/api/runs/{rid}/versions/{analyzed['id']}/files/pdf").status_code == 200
    assert B2 in run(c, rid)["excluded_ids"]  # the current resume is unchanged
    assert c.get(f"/api/runs/{rid}").json()["files"] == []


# ---------- helpers ----------

def test_word_diff_and_clause_drop():
    d = word_diff("Ran scans weekly", "Ran weekly scans")
    assert "".join(x for k, x in d if k != "ins") == "Ran scans weekly"
    assert "".join(x for k, x in d if k != "del") == "Ran weekly scans"
    assert d[0] == ("eq", "Ran ")
    got = _drop_clauses("Built a lab, added Kubernetes, and wrote rules.", ["Kubernetes"])
    assert got == "Built a lab, and wrote rules."
    assert _drop_clauses("Built Kubernetes clusters.", ["Kubernetes"]) == ""


def test_a_skill_you_added_survives_placing_again(env):
    c, rid, _ = env
    sid = c.post("/api/skills", json={"name": "Ghidra", "category": "Security",
                                      "evidence": ["proj.home-soc-lab"]}).json()["id"]
    assert sid and edit(c, rid, {"op": "add_skill", "name": "ghidra"}).status_code == 200
    c.post(f"/api/runs/{rid}/placement")
    assert any(p["name"] == "Ghidra" and p["suggested_by"] == "you" for p in run(c, rid)["placed_skills"])


def test_weak_opening_is_a_warning_for_your_own_edits(env):
    c, rid, _ = env
    wrote = "Wrote Python scripts that pulled firewall logs into a daily report"
    r = edit(c, rid, {"op": "set_bullet", "id": B2, "text": "Used Python scripts to pull firewall logs into a report"})
    assert r.status_code == 200, r.text
    assert [i["code"] for i in r.json()["results"][0]["issues"]] == ["weak_verb"]
    r = edit(c, rid, {"op": "set_bullet", "id": B2, "text": wrote + ", ensuring compliance"})
    assert r.status_code == 422 and "ensuring" in r.json()["results"][0]["reason"]
    assert r.json()["results"][0]["alternative"]["text"] == wrote
