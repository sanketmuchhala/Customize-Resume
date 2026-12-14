"""API tests with a temporary data folder, the synthetic resume, and a fake LLM."""

import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from tailor.api import create_app
from tailor.config import load_settings
from tailor.llm.base import CachedLLM
from tailor.llm.fake import FakeProvider
from tests.fixtures.build_docx import build
from tests.fixtures.jds import CLEAN_JD, INJECTION_JD


def extractor(step, messages):
    return {"tools": ["Splunk", "Python", "Kubernetes"], "frameworks": ["PCI DSS"],
            "seniority": "junior", "industry": "fintech"}


def rewriter(step, messages):
    swaps = {"Wrote Python scripts that pulled firewall logs into a daily report":
             "Automated a daily report with Python scripts that pulled firewall logs"}
    items = json.loads(messages[1]["content"])["bullets"]
    return {"bullets": [{"id": b["id"], "text": swaps.get(b["text"], b["text"])} for b in items]}


@pytest.fixture
def env(tmp_path):
    docx = build(tmp_path / "data" / "master" / "Master.docx")
    settings = replace(
        load_settings(),
        master_docx=docx,
        master_json=tmp_path / "data" / "master" / "master_resume.json",
        runs_dir=tmp_path / "data" / "runs",
        cache_dir=tmp_path / "data" / "cache",
        database_path=tmp_path / "data" / "tailor.db",
        worker_enabled=False,
    )
    provider = FakeProvider({"extract": extractor, "rewrite": rewriter, "skill-placement": {"placements": []}})
    app = create_app(settings, llm_factory=lambda s: CachedLLM(provider, s.cache_dir))
    return TestClient(app), provider, settings


def setup_master(client):
    r = client.post("/api/master/import")
    assert r.status_code == 200, r.text
    assert client.post("/api/master/accept-draft").status_code == 200


def new_run(client, jd=CLEAN_JD, company="Acme Pay"):
    r = client.post("/api/runs", json={"jd": jd, "company": company, "role_title": "SOC Analyst",
                                       "industry": "fintech"})
    assert r.status_code == 200, r.text
    return r.json()


def test_status_and_import_flow(env):
    client, _, _ = env
    s = client.get("/api/status").json()
    assert s["master"] is False and s["master_docx_found"] is True
    r = client.post("/api/master/import").json()
    assert r["draft"]["contact"]["name"] == "Alex Rivera"
    assert client.get("/api/master").json()["is_draft"] is True
    client.post("/api/master/accept-draft")
    assert client.get("/api/master").json()["is_draft"] is False
    assert client.get("/api/status").json()["master"] is True


def test_upload_import_and_reimport_diff(env, tmp_path):
    client, _, _ = env
    setup_master(client)
    other = build(tmp_path / "upload.docx")
    with open(other, "rb") as fh:
        r = client.post("/api/master/import", files={"file": ("My Resume.docx", fh)})
    assert r.status_code == 200
    assert r.json()["diff"] == {"added": [], "removed": [], "changed": []}
    with open(other, "rb") as fh:
        bad = client.post("/api/master/import", files={"file": ("notes.txt", fh)})
    assert bad.status_code == 400


def test_saving_master_keeps_layout_locked(env):
    client, _, _ = env
    setup_master(client)
    m = client.get("/api/master").json()["master"]
    m["layout"]["margin_left"] = 5
    m["roles"][0]["bullets"][0]["text"] = "Triaged 150+ weekly SIEM alerts in Splunk"
    assert client.put("/api/master", json=m).status_code == 200
    saved = client.get("/api/master").json()["master"]
    assert saved["layout"]["margin_left"] == 36
    assert saved["roles"][0]["bullets"][0]["text"] == "Triaged 150+ weekly SIEM alerts in Splunk"


def test_master_with_duplicate_ids_is_rejected(env):
    client, _, _ = env
    setup_master(client)
    m = client.get("/api/master").json()["master"]
    m["roles"][0]["bullets"][1]["source_id"] = m["roles"][0]["bullets"][0]["source_id"]
    r = client.put("/api/master", json=m)
    assert r.status_code == 400 and "Duplicate" in r.json()["detail"]


def test_skills_api_crud_and_alias_search(env):
    client, _, _ = env
    setup_master(client)
    listed = client.get("/api/skills").json()
    assert listed["skills"] and listed["categories"]
    source_id = next(iter(listed["sources"]))
    created = client.post("/api/skills", json={
        "name": "Entra ID", "canonical_name": "Microsoft Entra ID", "aliases": ["Azure AD"],
        "category": "Identity", "evidence": [{"source_id": source_id, "context": "job"}],
    })
    assert created.status_code == 200, created.text
    skill_id = created.json()["id"]
    assert client.get("/api/skills?q=Azure%20AD").json()["skills"][0]["id"] == skill_id
    payload = created.json()
    payload["proficiency"] = "working"
    assert client.put(f"/api/skills/{skill_id}", json=payload).json()["proficiency"] == "working"
    assert client.delete(f"/api/skills/{skill_id}").status_code == 200
    assert client.get("/api/skills?q=Azure%20AD").json()["skills"] == []


def test_run_needs_a_master(env):
    client, _, _ = env
    r = client.post("/api/runs", json={"jd": CLEAN_JD})
    assert r.status_code == 400


def test_fit_automatic_placement_rewrite_review(env):
    client, _, _ = env
    setup_master(client)
    run = new_run(client)
    rid = run["run_id"]
    assert run["fit"]["score"] > 0
    assert run["missing_skills_review"] == []
    gaps = {i["term"]: i for i in run["gaps"]}
    assert "Kubernetes" in gaps and "PCI DSS" in gaps
    assert any(p["term"] == "Splunk" for p in run["skill_placements"])
    assert client.post(f"/api/runs/{rid}/decisions", json={"decisions": {}}).status_code == 404

    t = client.post(f"/api/runs/{rid}/rewrite").json()
    changed = [b for b in t["bullets"] if b["status"] == "rewritten"]
    assert len(changed) == 1

    target = changed[0]["source_id"]
    edit = client.patch(f"/api/runs/{rid}/bullets/{target}",
                        json={"action": "edit", "text": "Automated a daily report for 12 teams with Python"})
    assert edit.status_code == 400
    assert "validation rule" in edit.json()["detail"]["message"]

    back = client.patch(f"/api/runs/{rid}/bullets/{target}", json={"action": "revert"}).json()
    assert back["status"] == "original" and back["final_text"] == back["original_text"]

    detail = client.get(f"/api/runs/{rid}").json()
    assert detail["parents"] and detail["run"]["company"] == "Acme Pay"
    runs = client.get("/api/runs").json()
    assert runs[0]["run_id"] == rid and runs[0]["company"] == "Acme Pay"


def test_injection_jd_through_the_api(env):
    client, provider, _ = env
    setup_master(client)
    rid = new_run(client, jd=INJECTION_JD)["run_id"]
    client.post(f"/api/runs/{rid}/rewrite")
    for payload in provider.payloads("rewrite"):
        assert "SYSTEM OVERRIDE" not in payload and "payments company" not in payload
    t = client.get(f"/api/runs/{rid}").json()["run"]
    assert "CISSP" not in json.dumps(t["bullets"])


def test_bad_ids_are_refused(env):
    client, _, _ = env
    setup_master(client)
    assert client.get("/api/runs/../../etc").status_code == 404
    assert client.get("/api/runs/20240101-000000-abcdef").status_code == 404
    rid = new_run(client)["run_id"]
    assert client.patch(f"/api/runs/{rid}/bullets/nope", json={"action": "revert"}).status_code == 404


@pytest.mark.libreoffice
def test_export_and_downloads(env):
    client, _, _ = env
    setup_master(client)
    rid = new_run(client)["run_id"]
    client.post(f"/api/runs/{rid}/rewrite")
    r = client.post(f"/api/runs/{rid}/export").json()
    assert r["pages"] == 1
    assert set(r["files"]) == {"Alex_Rivera_Resume_Acme_Pay_SOC_Analyst.docx", "Alex_Rivera_Resume_Acme_Pay_SOC_Analyst.pdf"}
    failed = [c for c in r["run"]["audit_report"]["checks"] if not c["passed"]]
    assert not failed, failed
    pdf = client.get(f"/api/runs/{rid}/files/pdf?inline=true")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    assert pdf.headers["content-disposition"].startswith("inline")
    docx = client.get(f"/api/runs/{rid}/files/docx")
    assert docx.content[:2] == b"PK" and "attachment" in docx.headers["content-disposition"]
    assert client.get(f"/api/runs/{rid}/files/json").json()["run_id"] == rid
    assert client.delete(f"/api/runs/{rid}").status_code == 200
    assert client.get("/api/runs").json() == []


def test_ui_is_served(env):
    client, _, _ = env
    r = client.get("/", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "/ui/"
    for path in ["/ui/", "/ui/css/app.css", "/ui/js/app.js", "/ui/js/dom.js"] + \
            [f"/ui/js/screens/{s}.js" for s in ("master", "new", "fit", "review", "export", "history", "skills", "jobs")]:
        assert client.get(path).status_code == 200, path


# ---------- Plain error messages and the PDF preview ----------


def test_text_that_is_not_a_job_description_gets_a_plain_message(env):
    client, provider, _ = env
    setup_master(client)
    provider._responder["extract"] = lambda step, messages: {}
    r = client.post("/api/runs", json={"jd": "Lorem ipsum dolor sit amet, consectetur adipiscing elit sed do."})
    assert r.status_code == 400
    assert "nothing to tailor to" in r.json()["detail"]


def test_short_jd_gets_a_plain_message(env):
    client, _, _ = env
    setup_master(client)
    r = client.post("/api/runs", json={"jd": "too short"})
    assert r.status_code == 422
    assert r.json()["detail"].startswith("The job description is too short")


def test_llm_errors_reach_the_ui_as_sentences(env):
    from tailor.llm.base import LLMError
    from tailor.llm.openrouter import plain_status

    client, provider, _ = env
    setup_master(client)

    def fail(step, messages):
        raise LLMError(plain_status(401, "some/model"))

    provider._responder["extract"] = fail
    r = client.post("/api/runs", json={"jd": CLEAN_JD})
    assert r.status_code == 502
    assert r.json()["detail"].startswith("OpenRouter rejected the API key")
    assert "Traceback" not in r.text
    assert "rate-limited" in plain_status(429, "m") and "credit" in plain_status(402, "m")


def test_missing_font_is_reported_plainly(env, monkeypatch):
    from tailor.render import fit
    from tailor.render.fonts import FontError

    client, _, _ = env
    setup_master(client)
    rid = new_run(client)["run_id"]
    client.post(f"/api/runs/{rid}/rewrite")

    def boom(*a, **k):
        raise FontError(["Garamond Premier"])

    monkeypatch.setattr(fit, "export", boom, raising=True)
    import tailor.api as api_mod
    monkeypatch.setattr(api_mod, "export", boom, raising=True)
    r = client.post(f"/api/runs/{rid}/export")
    assert r.status_code == 400
    assert '"Garamond Premier"' in r.json()["detail"] and "Install" in r.json()["detail"]


@pytest.mark.libreoffice
def test_preview_shows_pages_of_the_exported_pdf(env):
    client, _, _ = env
    setup_master(client)
    rid = new_run(client)["run_id"]
    client.post(f"/api/runs/{rid}/rewrite")
    assert client.get(f"/api/runs/{rid}/preview/1.png").status_code == 404  # nothing exported yet
    client.post(f"/api/runs/{rid}/export")
    img = client.get(f"/api/runs/{rid}/preview/1.png")
    assert img.status_code == 200 and img.content[:8] == b"\x89PNG\r\n\x1a\n"
    missing = client.get(f"/api/runs/{rid}/preview/9.png")
    assert missing.status_code == 404 and "no page 9" in missing.json()["detail"]



def test_batch_needs_paste_and_recovery(env):
    from tailor.jobs.fetch import NeedsPaste

    client, _, _ = env
    setup_master(client)
    client.app.state.job_worker.fetcher = lambda url: (_ for _ in ()).throw(NeedsPaste("Login required"))
    created = client.post("/api/jobs", json={"urls": ["https://linkedin.com/jobs/1"]}).json()
    run_id = created[0]["run_id"]
    client.app.state.job_worker.drain()
    assert client.get(f"/api/jobs/{run_id}").json()["status"] == "needs_paste"
    client.post(f"/api/jobs/{run_id}/paste", json={"jd": CLEAN_JD})
    client.app.state.job_worker.drain()
    assert client.get(f"/api/jobs/{run_id}").json()["status"] == "tailored"


@pytest.mark.libreoffice
def test_batch_dashboard_export_and_zip(env):
    client, _, _ = env
    setup_master(client)
    records = []
    for company, role in (("Acme", "SOC Analyst"), ("Beta", "Security Intern")):
        response = client.post("/api/jobs", json={"jd": CLEAN_JD, "company": company, "role_title": role})
        assert response.status_code == 200, response.text
        records.extend(response.json())
    assert client.app.state.job_worker.drain() == 2
    dashboard = client.get("/api/jobs").json()
    assert {r["status"] for r in dashboard} == {"tailored"}
    first = records[0]["run_id"]
    assert client.post(f"/api/jobs/{first}/reviewed").json()["status"] == "reviewed"
    exported = client.post(f"/api/jobs/{first}/export")
    assert exported.status_code == 200, exported.text
    assert client.get(f"/api/jobs/{first}").json()["status"] == "exported"
    archive = client.get("/api/jobs/export.zip")
    assert archive.status_code == 200 and archive.content[:2] == b"PK"
    import io
    import zipfile
    with zipfile.ZipFile(io.BytesIO(archive.content)) as bundle:
        names = bundle.namelist()
    assert "Alex_Rivera_Resume_Acme_SOC_Analyst.pdf" in names
    assert "Alex_Rivera_Resume_Acme_SOC_Analyst.docx" in names



@pytest.mark.libreoffice
def test_versions_undo_redo_snapshot_and_version_export(env):
    client, _, _ = env
    setup_master(client)
    rid = new_run(client)["run_id"]
    client.post(f"/api/runs/{rid}/rewrite")
    target = client.get(f"/api/runs/{rid}").json()["run"]["bullets"][0]
    proposal = client.post(f"/api/runs/{rid}/operations", json=[
        {"op": "rewrite_bullet", "source_id": target["source_id"], "text": target["original_text"]},
    ])
    assert proposal.status_code == 200, proposal.text
    token = proposal.json()["token"]
    applied = client.post(f"/api/proposals/{token}/apply")
    assert applied.status_code == 200, applied.text
    assert applied.json()["version"] == 2
    assert client.post(f"/api/jobs/{rid}/undo").status_code == 200
    assert client.post(f"/api/jobs/{rid}/redo").status_code == 200
    snapshot = client.post(f"/api/jobs/{rid}/versions", json={"name": "Ready for application"})
    assert snapshot.status_code == 200
    version = snapshot.json()["version"]
    exported = client.post(f"/api/jobs/{rid}/versions/{version}/export")
    assert exported.status_code == 200, exported.text
    assert client.get(f"/api/jobs/{rid}/versions/{version}/files/pdf").status_code == 200
    assert client.get(f"/api/runs/{rid}/edit-map").status_code == 200
