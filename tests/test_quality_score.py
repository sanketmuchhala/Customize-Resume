"""Layer A: resume quality score. Deterministic, local, and blind to the job description."""

import inspect
import json
import socket
import time

import pytest

from tailor import ROOT
from tailor.ats_audit import ATSAuditReport, AuditFinding
from tailor.config import load_settings
from tailor.design import Design, json_schema, recommend_pages
from tailor.models import TailoredResume
from tailor.rubric import Rubric, RubricError
from tailor.scoring.ats_audit import RunAudit
from tailor.scoring.quality import ResumeView, score_master, score_quality, score_run, view_from_tailored
from tests.fixtures.resumes import STRONG, WEAK, jd, master, tailored

S = load_settings()
RULES, RUBRIC = S.lint_rules(), S.rubric()


def checks(q, check_id):
    return [d for d in q.deductions if d.check_id == check_id]


def test_rubric_rescales_to_100_for_every_seniority():
    for s in ("entry", "mid", "senior", "exec"):
        assert sum(RUBRIC.category_points(s).values()) == pytest.approx(100)
    assert RUBRIC.band(92) == "Exceptional" and RUBRIC.band(86) == "Strong"
    assert RUBRIC.band(80) == "Solid" and RUBRIC.band(79.9) == "Needs Work"
    with pytest.raises(RubricError):
        Rubric({"layer_a": {"bands": {}}})


def test_strong_resume_scores_high_and_weak_one_low():
    strong = score_master(master(STRONG), RULES, RUBRIC)
    weak = score_master(master(WEAK), RULES, RUBRIC)
    assert strong.score >= 85, strong.deductions
    assert weak.score < strong.score - 10
    assert strong.band in ("Exceptional", "Strong")


def test_weak_openers_are_tied_to_their_lines():
    q = score_master(master(WEAK), RULES, RUBRIC)
    ids = {d.bullet_id for d in checks(q, "weak_opener")}
    assert ids == {"role.a.b1", "role.a.b2", "role.a.b3", "role.a.b4"}
    d = checks(q, "weak_opener")[0]
    assert d.category == "impact" and d.point_delta < 0 and d.reason and d.fix_hint


def test_missing_metrics_ask_only_for_verified_numbers():
    q = score_master(master(WEAK), RULES, RUBRIC)
    missing = checks(q, "missing_metric")
    assert {d.bullet_id for d in missing} >= {"role.a.b1", "role.a.b2"}
    for d in missing:
        assert "never estimate" in d.fix_hint.lower()
        assert not any(ch.isdigit() for ch in d.fix_hint)  # never proposes a number
    assert not checks(score_master(master(STRONG), RULES, RUBRIC), "missing_metric")


def test_years_alone_do_not_count_as_metrics():
    from tailor.scoring.quality import _has_metric

    assert not _has_metric("Migrated the help desk to a new ticketing system in 2022")
    assert _has_metric("Migrated 3 help desks to a new ticketing system in 2022")
    assert _has_metric("Cut alert noise by 40% across the SOC")


def test_tense_and_pronouns_and_passive():
    lines = STRONG[:3] + ["Manages the weekly patch window for 80 servers with WSUS",
                          "I was tasked to review logs, which were analyzed by my team"]
    q = score_master(master(lines, dates="Jun 2022 - Dec 2023"), RULES, RUBRIC)  # a past role
    assert "role.a.b4" in {d.bullet_id for d in checks(q, "tense")}
    assert "role.a.b5" in {d.bullet_id for d in checks(q, "pronoun")}
    assert "role.a.b5" in {d.bullet_id for d in checks(q, "passive")}


def test_mixed_date_formats_and_missing_contact():
    q = score_master(master(dates="06/2023 - Present", second_dates="Jan 2021 - Apr 2023"), RULES, RUBRIC)
    assert checks(q, "mixed_dates")
    none = score_master(master(email=None, phone=None), RULES, RUBRIC)
    cap = RUBRIC.category_points("entry")["ats_hygiene"] * RUBRIC.critical_cap
    assert next(c for c in none.categories if c.key == "ats_hygiene").points <= cap + 0.05


def test_nonstandard_heading_is_flagged():
    q = score_master(master(headings={"experience": "Where I've Been"}), RULES, RUBRIC)
    assert any("Where I've Been" in d.reason for d in checks(q, "nonstandard_heading"))


def test_critical_ats_failure_caps_the_ats_category():
    finding = AuditFinding("selectable_text", "fail", "No extractable text", "image only", "Export text.")
    audit = RunAudit({"pdf": ATSAuditReport("fail", [finding], "")})
    q = score_master(master(), RULES, RUBRIC, ats=audit)
    ats = next(c for c in q.categories if c.key == "ats_hygiene")
    assert ats.points <= RUBRIC.category_points("entry")["ats_hygiene"] * RUBRIC.critical_cap + 0.05
    assert checks(q, "ats_critical_cap")


def test_page_fill_against_target():
    m = master()
    on = score_run(tailored(m, design=Design(page_target=1), page_fill=0.95), m, RULES, RUBRIC)
    spill = score_run(tailored(m, design=Design(page_target=1), page_fill=1.2), m, RULES, RUBRIC)
    assert not checks(on, "page_fit") and checks(spill, "page_fit")
    assert "onto page 2" in checks(spill, "page_fit")[0].reason


def test_hidden_bullets_are_not_scored():
    m = master(STRONG[:4] + ["Responsible for monitoring alerts"])
    t = tailored(m)
    assert checks(score_run(t, m, RULES, RUBRIC), "weak_opener")
    t.design.hidden_bullets = ["role.a.b5"]
    assert not checks(score_run(t, m, RULES, RUBRIC), "weak_opener")


def test_job_description_never_changes_the_score():
    m = master(WEAK + STRONG[:2])
    a = score_run(tailored(m, requirements=jd("Splunk", "Python")), m, RULES, RUBRIC)
    b = score_run(tailored(m, requirements=jd("Kubernetes", "Go", "Terraform", "AWS")), m, RULES, RUBRIC)
    c = score_run(tailored(m), m, RULES, RUBRIC)
    assert a.model_dump() == b.model_dump() == c.model_dump()
    # And by construction: what Layer A sees has no JD in it.
    assert not {"requirements", "match", "fit", "gaps", "placed_skills"} & set(ResumeView.model_fields)
    assert "requirements" not in inspect.signature(score_quality).parameters


def test_rescore_is_fast_and_never_calls_a_model_or_the_network(monkeypatch):
    def no(*a, **k):
        raise AssertionError("Layer A must not call a model or the network")

    monkeypatch.setattr(socket.socket, "connect", no)
    from tailor.llm import openrouter

    monkeypatch.setattr(openrouter.OpenAICompatibleProvider, "complete", no)
    m = master(STRONG * 3)
    t = tailored(m, page_fill=1.4)
    view_from_tailored(t, m)
    start = time.perf_counter()
    for _ in range(10):
        score_run(t, m, RULES, RUBRIC)
    assert (time.perf_counter() - start) / 10 < 1.0


def test_old_runs_without_a_design_still_load():
    m = master()
    data = json.loads(tailored(m).model_dump_json())
    data.pop("design")
    t = TailoredResume.model_validate(data)
    assert t.design.template_id == "master_fidelity" and t.design.page_target == "auto"


def test_design_schema_file_is_current():
    path = ROOT / "tailor" / "schema" / "design.schema.json"
    assert json.loads(path.read_text(encoding="utf-8")) == json_schema(), "run: uv run python -m tailor.design"


def test_auto_page_recommendation():
    assert recommend_pages(2, 420).pages == 1
    assert recommend_pages(8, 800).pages == 2
    assert recommend_pages(5, 600).compare is True
    assert recommend_pages(3, 500, spill=0.3).pages == 1
    assert recommend_pages(9, 900, career_change=True).pages == 1
