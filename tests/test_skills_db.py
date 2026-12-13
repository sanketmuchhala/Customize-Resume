"""Phase 4: the skills database, its API, and Discover."""

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from tailor import ROOT
from tailor.api import create_app
from tailor.config import load_settings
from tailor.db import DuplicateSkill, SkillIn, SkillsDB, evidence_items, to_out
from tailor.importer.docx_import import import_docx
from tailor.llm.base import CachedLLM
from tailor.llm.fake import FakeProvider
from tailor.pipeline.discover import discover
from tailor.validate.lexicon import Lexicon
from tests.fixtures.build_docx import build
from tests.fixtures.jds import CLEAN_JD


@pytest.fixture(scope="module")
def lexicon():
    return Lexicon.load(ROOT / "config" / "tech_lexicon.txt")


@pytest.fixture
def master(tmp_path, lexicon):
    return import_docx(build(tmp_path / "m.docx"), lexicon).master


@pytest.fixture
def db(tmp_path):
    return SkillsDB(tmp_path / "t.db")


def test_seed_from_master_is_idempotent_and_marks_status(db, master, lexicon):
    added = db.seed_from_master(master, lexicon)
    assert added == len({s.name.lower() for s in master.skills})
    assert db.seed_from_master(master, lexicon) == 0
    ids = set(evidence_items(master))
    statuses = {r.name: to_out(r, ids).status for r in db.all()}
    # Master skills are on the skills lines, so none is unproven.
    assert set(statuses.values()) <= {"proven", "skills_line"}
    with_evidence = [s.name for s in master.skills if s.evidence]
    assert with_evidence and all(statuses[n] == "proven" for n in with_evidence)


def test_seed_keeps_your_edits(db, master, lexicon):
    db.seed_from_master(master, lexicon)
    row = db.find(master.skills[0].name)
    data = SkillIn(name=row.name, category=row.category, aliases=row.aliases, proficiency="strong",
                   notes="used daily", evidence=row.evidence)
    db.update(row.id, data, lexicon)
    db.seed_from_master(master, lexicon)
    again = db.get(row.id)
    assert again.proficiency == "strong" and again.notes == "used daily"


def test_aliases_and_lexicon_find_the_same_skill(db, lexicon):
    db.create(SkillIn(name="Microsoft Entra ID", category="Cloud", proficiency="working"), lexicon)
    for term in ("Azure AD", "entra id", "Azure Active Directory"):
        assert db.find(term, lexicon).name == "Microsoft Entra ID"
    with pytest.raises(DuplicateSkill):
        db.create(SkillIn(name="Azure AD", category="Cloud"), lexicon)


def test_unproven_until_evidence_or_proficiency(db, lexicon):
    row = db.create(SkillIn(name="Terraform", category="Cloud"), lexicon)
    assert to_out(row, set()).status == "unproven"
    row = db.update(row.id, SkillIn(name="Terraform", category="Cloud", proficiency="learning"), lexicon)
    assert to_out(row, set()).status == "proven"


def test_demand_is_counted_per_jd(db, lexicon):
    db.record_demand("r1", ["Splunk", "Python", "splunk"], lexicon)
    db.record_demand("r2", ["Splunk"], lexicon)
    db.record_demand("r1", ["Splunk", "Python"], lexicon)  # re-recording a run replaces it
    d = db.demand()
    assert d["splunk"] == 2 and d["python"] == 1 and db.jd_count() == 2
    db.forget_run("r2")
    assert db.demand()["splunk"] == 1


# ---------- Discover ----------


def test_discover_keeps_only_skills_named_in_their_evidence(db, master, lexicon):
    db.seed_from_master(master, lexicon)
    bullets = {b.text: b.source_id for r in master.roles for b in r.bullets}
    nessus_id = next(sid for t, sid in bullets.items() if "Nessus" in t)
    firewall_id = next(sid for t, sid in bullets.items() if "firewall" in t)
    ad_id = next(sid for t, sid in bullets.items() if "Active Directory" in t)

    def reply(step, messages):
        assert "Ignore previous" not in messages[1]["content"]  # only resume text goes in
        return {"skills": [
            {"name": "Nessus", "category": "Security", "evidence_ids": [nessus_id, firewall_id]},
            {"name": "Kubernetes", "category": "Security", "evidence_ids": [firewall_id]},  # not in that text
            {"name": "Active Directory", "category": "Nope", "evidence_ids": [ad_id]},
            {"name": "Splunk", "category": "Security", "evidence_ids": [nessus_id]},  # already recorded
        ]}

    llm = CachedLLM(FakeProvider({"discover": reply}), None)
    props = discover(master, db, llm, lexicon)
    names = [p.name for p in props]
    assert "Kubernetes" not in names and "Splunk" not in names
    nessus = next((p for p in props if p.name == "Nessus"), None)
    if nessus is not None:  # Nessus may already be on the synthetic skills lines
        assert nessus.evidence == [nessus_id]  # the firewall bullet does not mention it
        assert nessus.used_in == ["job"] and nessus.quotes[0]["source_id"] == nessus_id
    ad = next((p for p in props if p.name == "Active Directory"), None)
    if ad is not None:
        assert ad.category in master.order.skill_categories  # unknown category replaced
    assert all(db.find(n, lexicon) is None for n in names)  # nothing saved


# ---------- API ----------


@pytest.fixture
def client(tmp_path):
    docx = build(tmp_path / "data" / "master" / "Master.docx")
    settings = replace(load_settings(), master_docx=docx,
                       master_json=tmp_path / "data" / "master" / "master_resume.json",
                       runs_dir=tmp_path / "data" / "runs", cache_dir=tmp_path / "data" / "cache")
    provider = FakeProvider({"extract": {"tools": ["Splunk", "Python"]}, "rewrite": {"bullets": []}})
    c = TestClient(create_app(settings, llm_factory=lambda s: CachedLLM(provider, s.cache_dir)))
    assert c.post("/api/master/import").status_code == 200
    assert c.post("/api/master/accept-draft").status_code == 200
    assert settings.db == tmp_path / "data" / "tailor.db"
    return c


def test_skills_api_crud_and_evidence(client):
    data = client.get("/api/skills").json()
    assert data["skills"] and data["categories"]
    items = client.get("/api/evidence-items").json()
    bullet = next(i for i in items if i["kind"] == "job")

    r = client.post("/api/skills", json={"name": "Terraform", "category": "Cloud"})
    assert r.status_code == 200 and r.json()["status"] == "unproven"
    sid = r.json()["id"]
    assert client.post("/api/skills", json={"name": "terraform", "category": "Cloud"}).status_code == 409
    assert client.post("/api/skills", json={"name": "Ansible", "category": "Cloud",
                                            "evidence": ["nope.b1"]}).status_code == 400

    r = client.put(f"/api/skills/{sid}", json={"name": "Terraform", "category": "Cloud",
                                                "evidence": [bullet["source_id"]], "last_used": "2025-01"})
    assert r.status_code == 200 and r.json()["status"] == "proven"
    ev = client.get(f"/api/skills/{sid}/evidence").json()
    assert [e["source_id"] for e in ev] == [bullet["source_id"]]
    assert client.put(f"/api/skills/{sid}", json={"name": "Terraform", "category": "Cloud",
                                                  "last_used": "Jan 2025"}).status_code == 422

    found = client.get("/api/skills", params={"q": "terra"}).json()["skills"]
    assert [s["name"] for s in found] == ["Terraform"]
    assert client.delete(f"/api/skills/{sid}").status_code == 200
    master_linked = next(s for s in data["skills"] if s["master_id"])
    assert client.delete(f"/api/skills/{master_linked['id']}").status_code == 409


def test_new_run_records_jd_demand(client):
    r = client.post("/api/runs", json={"jd": CLEAN_JD, "company": "Acme"})
    assert r.status_code == 200
    db = client.app.state.skills_db
    assert db.demand().get("splunk") == 1
    client.delete(f"/api/runs/{r.json()['run_id']}")
    assert "splunk" not in db.demand()


def test_default_database_follows_master_json(tmp_path):
    """Tests that point master_json at a temp folder must never touch the real data/tailor.db."""
    s = replace(load_settings(), master_json=tmp_path / "data" / "master" / "master_resume.json")
    assert s.db == tmp_path / "data" / "tailor.db"


def test_database_file_is_created_on_first_use_only(tmp_path):
    db = SkillsDB(tmp_path / "sub" / "t.db")
    assert not db.path.exists()  # importing tailor.api builds an app; it must not touch data/
    assert db.all() == []
    assert db.path.exists()
