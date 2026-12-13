"""Job URL extraction, durable queue behavior, and per-job isolation."""

import json

import httpx
import pytest

from tailor.config import load_settings
from tailor.db import Database
from tailor.db.jobs import JobStore
from tailor.db.skills import SkillStore
from tailor.importer.docx_import import import_docx
from tailor.jobs.fetch import FetchError, NeedsPaste, fetch_posting, parse_posting
from tailor.jobs.worker import JobWorker
from tailor.llm.base import CachedLLM
from tailor.llm.fake import FakeProvider
from tailor.store import Store
from tailor.validate.lexicon import Lexicon
from tests.fixtures.build_docx import build
from tests.fixtures.jds import CLEAN_JD


def job_html():
    posting = {
        "@type": "JobPosting", "title": "SOC Analyst", "description": "<p>Monitor Splunk alerts and use Python.</p>",
        "hiringOrganization": {"@type": "Organization", "name": "Acme Pay"},
        "jobLocation": {"address": {"addressLocality": "Columbus", "addressRegion": "OH", "addressCountry": "US"}},
    }
    return f'<html><head><script type="application/ld+json">{json.dumps(posting)}</script></head><body><p>Monitor Splunk alerts and use Python. Apply for this full time security role with our payments team.</p></body></html>'


def test_json_ld_platform_extraction():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=job_html()))
    client = httpx.Client(transport=transport)
    posting = fetch_posting("https://boards.greenhouse.io/acme/jobs/1", client=client, dns_check=False)
    assert posting.platform == "greenhouse"
    assert posting.title == "SOC Analyst" and posting.company == "Acme Pay"
    assert posting.location == "Columbus, OH, US"
    assert "Splunk" in posting.text and "application/ld+json" not in posting.text


def test_blocked_and_private_urls_are_not_bypassed():
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(403)))
    with pytest.raises(NeedsPaste):
        fetch_posting("https://linkedin.com/jobs/1", client=client, dns_check=False)
    with pytest.raises(FetchError):
        fetch_posting("http://127.0.0.1:8765/private")


def test_javascript_fallback_is_used_when_required():
    html = "<p>" + "We are hiring a systems administrator to manage Windows, AWS, and Python automation. " * 5 + "</p>"
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, text="<p>Enable JavaScript</p>")))
    called = []
    posting = fetch_posting("https://careers.example.com/job", client=client, dns_check=False,
                            js_fetch=lambda url: called.append(url) or html)
    assert called and "systems administrator" in posting.text


def test_worker_batch_and_lease_recovery(tmp_path):
    settings = load_settings()
    master = import_docx(build(tmp_path / "master.docx"), Lexicon()).master
    store = Store(tmp_path / "data" / "master" / "master_resume.json", tmp_path / "data" / "runs")
    store.save_master(master, from_import=True)
    database = Database(tmp_path / "data" / "tailor.db")
    skills = SkillStore(database)
    skills.sync_master(master)
    jobs = JobStore(database)
    provider = FakeProvider({
        "extract": {"tools": ["Splunk", "Python"]},
        "rewrite": lambda step, messages: {"bullets": []},
        "skill-placement": {"placements": []},
    })
    worker = JobWorker(settings, store, skills, jobs, lambda s: CachedLLM(provider, None))
    first = jobs.create(jd=CLEAN_JD, company="Acme", role_title="SOC Analyst")
    second = jobs.create(jd=CLEAN_JD, company="Beta", role_title="Security Intern")
    assert worker.drain() == 2
    assert jobs.get(first.run_id).status == "tailored", jobs.get(first.run_id).error
    assert jobs.get(second.run_id).status == "tailored", jobs.get(second.run_id).error
    assert store.load_run(first.run_id)[0].company == "Acme"
    assert store.load_run(second.run_id)[0].company == "Beta"

    jobs.create(jd=CLEAN_JD, company="Recovery", role_title="Analyst")
    jobs.claim("owner-a", lease_seconds=-1)
    recovered = jobs.claim("owner-b")
    assert recovered is not None and recovered.queue.attempts == 2
