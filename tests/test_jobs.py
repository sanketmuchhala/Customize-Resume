"""Phase 7: jobs from links, the background queue, the dashboard API and the zip download."""

import io
import zipfile
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from tailor.api import create_app
from tailor.config import load_settings
from tailor.fetch import Fetched
from tailor.jobs import build_zip, split_urls, zip_name
from tailor.llm.base import CachedLLM
from tailor.llm.fake import FakeProvider
from tests.fixtures.build_docx import build
from tests.fixtures.jds import CLEAN_JD

GOOD = "https://job-boards.greenhouse.io/acme/jobs/1"
SECOND = "https://jobs.lever.co/acme/two"
BLOCKED = "https://www.linkedin.com/jobs/view/9"


def fake_fetch(url):
    if url == GOOD:
        return Fetched(url, "ok", text=CLEAN_JD, title="Security Analyst", company="Acme Pay", source="greenhouse")
    if url == SECOND:
        return Fetched(url, "ok", text=CLEAN_JD, title="SOC Analyst", company="Beta Bank", source="lever")
    if url == "https://broken.example.org/x":
        raise RuntimeError("socket exploded")
    return Fetched(url, "needs_paste", source="linkedin", reason="LinkedIn shows postings only to signed-in visitors.")


def extractor(step, messages):
    return {"tools": ["Splunk", "Python", "Kubernetes"], "frameworks": ["PCI DSS"], "industry": "fintech"}


def rewriter(step, messages):
    import json

    items = json.loads(messages[1]["content"])["bullets"]
    return {"bullets": [{"id": b["id"], "text": b["text"]} for b in items]}


@pytest.fixture
def env(tmp_path):
    docx = build(tmp_path / "data" / "master" / "Master.docx")
    settings = replace(load_settings(), master_docx=docx,
                       master_json=tmp_path / "data" / "master" / "master_resume.json",
                       runs_dir=tmp_path / "data" / "runs", cache_dir=tmp_path / "data" / "cache")
    provider = FakeProvider({"extract": extractor, "rewrite": rewriter})
    app = create_app(settings, llm_factory=lambda s: CachedLLM(provider, s.cache_dir), fetcher=fake_fetch)
    c = TestClient(app)  # no "with": the background worker is not started; tests drain the queue
    assert c.post("/api/master/import").status_code == 200
    assert c.post("/api/master/accept-draft").status_code == 200
    return c, app


def jobs_by_url(c):
    return {j["url"]: j for j in c.get("/api/jobs").json()["jobs"]}


def test_links_are_queued_fetched_scored_or_marked_needs_paste(env):
    c, app = env
    r = c.post("/api/jobs", json={"urls": f"{GOOD}\n{BLOCKED}\n\nnot-a-link\n{GOOD}\nhttp://127.0.0.1/x"})
    assert r.status_code == 200
    body = r.json()
    assert len(body["jobs"]) == 2  # the duplicate is dropped
    assert "not-a-link" in body["skipped"] and any("127.0.0.1" in s for s in body["skipped"])
    listed = c.get("/api/jobs").json()
    assert listed["active"] == 2 and {j["status"] for j in listed["jobs"]} == {"queued"}

    app.state.job_queue.drain()
    jobs = jobs_by_url(c)
    good, blocked = jobs[GOOD], jobs[BLOCKED]
    assert good["status"] == "ready" and good["company"] == "Acme Pay" and good["title"] == "Security Analyst"
    assert good["source"] == "greenhouse" and good["run_id"] and good["score"] is not None and good["verdict"]
    assert blocked["status"] == "needs_paste" and "signed-in" in blocked["error"] and blocked["run_id"] is None
    run = c.get(f"/api/runs/{good['run_id']}").json()["run"]
    assert run["company"] == "Acme Pay" and run["match"]["score"] == good["score"]

    versions = c.get(f"/api/jobs/{good['id']}/versions").json()
    assert [v["label"] for v in versions] == ["Analyzed"]


def test_needs_paste_job_is_scored_after_pasting(env):
    c, app = env
    job = c.post("/api/jobs", json={"urls": BLOCKED}).json()["jobs"][0]
    app.state.job_queue.drain()
    assert c.post(f"/api/jobs/{job['id']}/paste", json={"jd": "short"}).status_code == 422
    r = c.post(f"/api/jobs/{job['id']}/paste", json={"jd": CLEAN_JD, "company": "Gamma", "role_title": "Analyst"})
    assert r.status_code == 200 and r.json()["status"] == "queued"
    app.state.job_queue.drain()
    done = jobs_by_url(c)[BLOCKED]
    assert done["status"] == "ready" and done["company"] == "Gamma" and done["run_id"]


def test_a_failing_job_is_an_error_and_can_be_retried(env):
    c, app = env
    job = c.post("/api/jobs", json={"urls": "https://broken.example.org/x"}).json()["jobs"][0]
    app.state.job_queue.drain()
    row = c.get("/api/jobs").json()["jobs"][0]
    assert row["status"] == "error" and "socket exploded" in row["error"]
    assert c.post(f"/api/jobs/{job['id']}/retry").json()["status"] == "queued"
    assert c.post(f"/api/jobs/{job['id']}/retry").status_code == 409  # already queued


def test_pasted_text_in_a_batch_and_pasted_runs_show_up_as_jobs(env):
    c, app = env
    r = c.post("/api/jobs", json={"jd": CLEAN_JD, "company": "Delta", "role_title": "GRC Analyst"})
    assert r.json()["jobs"][0]["source"] == "paste"
    app.state.job_queue.drain()
    run = c.post("/api/runs", json={"jd": CLEAN_JD, "company": "Echo"}).json()  # the New screen's paste flow
    jobs = c.get("/api/jobs").json()["jobs"]
    assert {j["company"] for j in jobs} == {"Delta", "Echo"}
    assert next(j for j in jobs if j["company"] == "Echo")["run_id"] == run["run_id"]


def test_runs_made_before_jobs_are_imported_once(env):
    c, app = env
    run = c.post("/api/runs", json={"jd": CLEAN_JD, "company": "Foxtrot"}).json()
    jobs = app.state.jobs
    for row in jobs.all():  # forget the job, as if the run predates Phase 7
        jobs.delete(row.id)
    first = c.get("/api/jobs").json()["jobs"]
    second = c.get("/api/jobs").json()["jobs"]
    assert len(first) == len(second) == 1 and first[0]["run_id"] == run["run_id"]
    assert first[0]["status"] == "ready"


def test_dashboard_refresh_while_a_job_is_analyzed_makes_no_copy(env):
    c, app = env
    jobs = app.state.jobs
    record = jobs.record

    def refresh_then_record(*args, **kwargs):
        # The run is on disk but not yet linked to its job: the page refreshes now.
        c.get("/api/jobs")
        return record(*args, **kwargs)

    jobs.record = refresh_then_record
    c.post("/api/jobs", json={"jd": CLEAN_JD, "company": "Golf", "role_title": "SOC Analyst"})
    app.state.job_queue.drain()
    listed = c.get("/api/jobs").json()["jobs"]
    assert len(listed) == 1 and listed[0]["company"] == "Golf" and listed[0]["run_id"]


def test_a_job_queued_twice_is_analyzed_once(env):
    c, app = env
    job = c.post("/api/jobs", json={"jd": CLEAN_JD, "company": "Hotel", "role_title": "SOC Analyst"}).json()["jobs"][0]
    app.state.job_queue.submit(job["id"], "analyze")  # e.g. requeued at startup as well
    app.state.job_queue.drain()
    listed = c.get("/api/jobs").json()["jobs"]
    assert len(listed) == 1
    assert len(c.get(f"/api/jobs/{job['id']}/versions").json()) == 1


def test_delete_job_removes_its_run(env):
    c, app = env
    job = c.post("/api/jobs", json={"urls": GOOD}).json()["jobs"][0]
    app.state.job_queue.drain()
    rid = c.get("/api/jobs").json()["jobs"][0]["run_id"]
    assert c.delete(f"/api/jobs/{job['id']}").status_code == 200
    assert c.get(f"/api/runs/{rid}").status_code == 404 and c.get("/api/jobs").json()["jobs"] == []


def test_interrupted_jobs_go_back_on_the_queue(env):
    c, app = env
    job = c.post("/api/jobs", json={"urls": GOOD}).json()["jobs"][0]
    app.state.jobs.update(job["id"], status="analyzing", stage="Scoring")
    assert app.state.jobs.reset_interrupted() == 1
    assert app.state.jobs.get(job["id"]).status == "queued"


def test_no_master_means_no_jobs(tmp_path):
    settings = replace(load_settings(), master_json=tmp_path / "data/master/m.json", runs_dir=tmp_path / "r",
                       cache_dir=tmp_path / "c")
    c = TestClient(create_app(settings, fetcher=fake_fetch))
    r = c.post("/api/jobs", json={"urls": GOOD})
    assert r.status_code == 400 and "master" in r.json()["detail"].lower()


def test_empty_request_is_explained(env):
    c, _ = env
    r = c.post("/api/jobs", json={"urls": "nothing here"})
    assert r.status_code == 400 and "link" in r.json()["detail"]


def test_zip_without_exports_is_a_plain_404(env):
    c, app = env
    c.post("/api/jobs", json={"urls": GOOD})
    app.state.job_queue.drain()
    r = c.get("/api/jobs/download.zip")
    assert r.status_code == 404 and "export" in r.json()["detail"].lower()


@pytest.mark.libreoffice
def test_tailor_selected_exports_and_zip_has_clear_names(env):
    c, app = env
    c.post("/api/jobs", json={"urls": f"{GOOD}\n{SECOND}\n{BLOCKED}"})
    app.state.job_queue.drain()
    ids = [j["id"] for j in c.get("/api/jobs").json()["jobs"]]
    queued = c.post("/api/jobs/tailor", json={"ids": ids}).json()["queued"]
    assert len(queued) == 2  # the needs-paste job is skipped
    app.state.job_queue.drain()
    jobs = jobs_by_url(c)
    assert jobs[GOOD]["status"] == "done" and jobs[SECOND]["status"] == "done"
    labels = [v["label"] for v in c.get(f"/api/jobs/{jobs[GOOD]['id']}/versions").json()]
    assert labels[0] == "Analyzed" and labels[-1] == "Tailored and exported" and "Exported" in labels

    r = c.get("/api/jobs/download.zip?kind=both")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    names = sorted(zipfile.ZipFile(io.BytesIO(r.content)).namelist())
    acme, beta = "Acme_Pay_Security_Analyst_Alex_Rivera_Resume", "Beta_Bank_SOC_Analyst_Alex_Rivera_Resume"
    assert names == [f"{acme}.docx", f"{acme}.pdf", f"{beta}.docx", f"{beta}.pdf"]
    one = c.get(f"/api/jobs/download.zip?ids={jobs[SECOND]['id']}").content
    assert zipfile.ZipFile(io.BytesIO(one)).namelist() == ["Beta_Bank_SOC_Analyst_Alex_Rivera_Resume.pdf"]


def test_split_urls_and_names():
    urls, bad = split_urls(f" {GOOD} , <{SECOND}>\nhello\n{GOOD}")
    assert urls == [GOOD, SECOND] and bad == ["hello"]
    name = zip_name("Alex Rivera", "Acme & Co.", "SOC/Analyst II", "pdf")
    assert name == "Acme_Co_SOC_Analyst_II_Alex_Rivera_Resume.pdf"
    z = zipfile.ZipFile(io.BytesIO(build_zip([("a.pdf", b"1"), ("A.pdf", b"2"), ("a.pdf", b"3")])))
    assert z.namelist() == ["a.pdf", "A_2.pdf", "a_3.pdf"]
