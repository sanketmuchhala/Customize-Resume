"""End to end: export a fictional resume through the app, then score it.

- The exported PDF and .docx pass Codex's audit_resume_file (Layer C).
- Changing the run's job description never changes Layer A.
- config/rubric.yaml drives Layer A: change a weight there and the score moves.

The fixture resume is built with Carlito (open, metric-compatible with Calibri)
so the export runs on machines without Microsoft fonts.
"""

from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from tailor.api import create_app
from tailor.ats_audit import audit_resume_file
from tailor.config import load_settings
from tailor.llm.base import CachedLLM
from tailor.llm.fake import FakeProvider
from tailor.rubric import load_rubric
from tailor.scoring.quality import score_master
from tailor.store import Store
from tests.fixtures import build_docx
from tests.fixtures.resumes import STRONG, WEAK, jd, master
from tests.test_api import extractor, new_run, rewriter, setup_master


def make_env(tmp_path, monkeypatch, *, contact_in_header: bool = True):
    monkeypatch.setattr(build_docx, "FONT", "Carlito")
    docx = build_docx.build(tmp_path / "data" / "master" / "Master.docx", contact_in_header=contact_in_header)
    settings = replace(
        load_settings(),
        master_docx=docx,
        master_json=tmp_path / "data" / "master" / "master_resume.json",
        runs_dir=tmp_path / "data" / "runs",
        cache_dir=tmp_path / "data" / "cache",
    )
    provider = FakeProvider({"extract": extractor, "rewrite": rewriter})
    app = create_app(settings, llm_factory=lambda s: CachedLLM(provider, s.cache_dir))
    return TestClient(app), settings


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    return make_env(tmp_path, monkeypatch)


def export(client, settings) -> Path:
    setup_master(client)
    rid = new_run(client)["run_id"]
    client.post(f"/api/runs/{rid}/rewrite")
    r = client.post(f"/api/runs/{rid}/export")
    if r.status_code == 400 and "font" in r.json().get("detail", "").lower():
        pytest.skip("Carlito is not installed; LibreOffice will not export without the resume's font")
    assert r.status_code == 200, r.text
    return rid, Store(settings.master_json, settings.runs_dir).load_run(rid)[2]


@pytest.mark.libreoffice
def test_exported_pdf_and_docx_pass_the_ats_audit(tmp_path, monkeypatch):
    client, settings = make_env(tmp_path, monkeypatch, contact_in_header=False)
    rid, d = export(client, settings)
    rubric = settings.config_dir / "rubric.yaml"
    files = [*d.glob("*.pdf"), *d.glob("*.docx")]
    assert len(files) == 2
    for path in files:
        report = audit_resume_file(path, rubric)
        assert not [f for f in report.findings if f.severity == "fail"], (path.suffix, report.findings)
        assert "Alex Rivera" in report.raw_extracted_text and "alex@example.com" in report.raw_extracted_text

    a = client.get(f"/api/runs/{rid}/ats-audit").json()["audit"]
    assert set(a["reports"]) == {"pdf", "docx"} and a["overall_status"] in ("pass", "warn")
    q = client.get(f"/api/runs/{rid}/quality").json()
    assert any("File checks" in n for n in q["notes"])
    assert not [d for d in q["deductions"] if d["check_id"] == "ats_critical_cap"]


@pytest.mark.libreoffice
def test_master_with_contact_in_word_header_fails_docx_audit_honestly(app_env):
    """master_fidelity copies the master's Word header; Layer C must say the .docx hides the contact."""
    client, settings = app_env
    rid, d = export(client, settings)
    docx = next(d.glob("*.docx"))
    report = audit_resume_file(docx, settings.config_dir / "rubric.yaml")
    assert [f.check_id for f in report.findings if f.severity == "fail"] == ["contact_in_body"]
    q = client.get(f"/api/runs/{rid}/quality").json()
    assert any(d["check_id"] == "ats_critical_cap" for d in q["deductions"])


def test_changing_the_job_description_never_changes_layer_a(app_env):
    client, settings = app_env
    setup_master(client)
    rid = new_run(client)["run_id"]
    before = client.get(f"/api/runs/{rid}/quality").json()
    store = Store(settings.master_json, settings.runs_dir)
    t, m, _ = store.load_run(rid)
    for req in (jd("Kubernetes", "Go", "Terraform"), jd(), jd("Splunk", "Python", "Nessus", "AWS")):
        t.requirements = req
        store.save_run(t, m)
        assert client.get(f"/api/runs/{rid}/quality").json() == before


def test_rubric_yaml_drives_layer_a(tmp_path):
    src = load_settings().config_dir / "rubric.yaml"
    data = yaml.safe_load(src.read_text(encoding="utf-8"))
    base = load_rubric(src)
    m = master(WEAK + STRONG[:2])

    # Category weights: move 20 points from impact to ATS; the category maxima follow.
    data["layer_a"]["category_weights"] |= {"impact": 15, "ats_hygiene": 40}
    p = tmp_path / "a.yaml"
    p.write_text(yaml.safe_dump(data), encoding="utf-8")
    changed = load_rubric(p)
    assert changed.category_points("mid")["ats_hygiene"] > base.category_points("mid")["ats_hygiene"]
    q = score_master(m, load_settings().lint_rules(), changed)
    assert next(c for c in q.categories if c.key == "impact").max_points < 20

    # Word lists: a weak opener that only the YAML knows about.
    data = yaml.safe_load(src.read_text(encoding="utf-8"))
    probe = master(STRONG[:3] + ["Spearheaded weekly SIEM triage for 150 alerts across 3 teams"])
    rules = load_settings().lint_rules()
    assert not [d for d in score_master(probe, rules, base).deductions if d.check_id == "weak_opener"]
    data["layer_a"]["deterministic_lists"]["weak_duty_openers"].append("Spearheaded")
    p2 = tmp_path / "b.yaml"
    p2.write_text(yaml.safe_dump(data), encoding="utf-8")
    hits = [d for d in score_master(probe, rules, load_rubric(p2)).deductions if d.check_id == "weak_opener"]
    assert [d.bullet_id for d in hits] == ["role.a.b4"]


def test_no_duplicate_rubric_file_or_layer_c_parser():
    root = Path(__file__).resolve().parents[1]
    assert sorted(p.name for p in (root / "config").glob("rubric*")) == ["rubric.yaml"]
    src = (root / "tailor" / "scoring" / "ats_audit.py").read_text(encoding="utf-8")
    assert "pdfminer" not in src and "pdfplumber" not in src  # Codex's tailor/ats_audit is the parser
