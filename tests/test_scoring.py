"""Fixed-sample scoring math and pipeline integration."""

from datetime import date, timedelta

import pytest

from tailor import ROOT
from tailor.config import load_settings
from tailor.db import Database
from tailor.db.jobs import JobStore
from tailor.db.skills import SkillInput, SkillStore
from tailor.importer.docx_import import import_docx
from tailor.llm.base import CachedLLM
from tailor.llm.fake import FakeProvider
from tailor.models import JobRequirements
from tailor.pipeline import run
from tailor.pipeline.match import Matcher
from tailor.scoring import RelevanceEngine, candidate_years
from tailor.validate.lexicon import Lexicon
from tests.fixtures.build_docx import build
from tests.fixtures.jds import CLEAN_JD


@pytest.fixture
def setup(tmp_path):
    settings = load_settings()
    master = import_docx(build(tmp_path / "master.docx"), Lexicon.load(ROOT / "config" / "tech_lexicon.txt")).master
    database = Database(tmp_path / "tailor.db")
    skills = SkillStore(database)
    skills.sync_master(master)
    return settings, master, skills, JobStore(database)


def test_skill_score_math_with_fixed_sample(setup):
    settings, master, skills, jobs = setup
    record = skills.create(SkillInput(
        name="Entra ID", canonical_name="Microsoft Entra ID", aliases=["Azure AD"], proficiency="strong",
        last_used=date(2026, 12, 13) - timedelta(days=365),
        evidence=[
            {"source_id": master.roles[0].source_id, "context": "job"},
            {"source_id": master.projects[0].source_id, "context": "project"},
        ],
    ), master)
    jobs.record_requirements("job-1", JobRequirements(tools=["Azure AD"]))
    jobs.record_requirements("job-2", JobRequirements(tools=["Azure AD"]))
    jobs.record_requirements("job-3", JobRequirements(tools=["Python"]))
    engine = RelevanceEngine(settings, jobs.demand(), date(2026, 12, 13))
    score = engine.score_skill(record)
    assert score.recency == pytest.approx(0.8001, abs=0.0002)
    assert score.proficiency == 1.0
    assert score.evidence == 1.0
    assert score.demand == 1.0
    assert score.overall == pytest.approx(94.0, abs=0.02)
    assert "2 saved JD(s)" in score.reason


def test_job_match_components_flags_and_verdict(setup):
    settings, master, skills, jobs = setup
    requirements = JobRequirements(
        skills=["Splunk"], preferred_skills=["Nessus"], tools=["Python", "Kubernetes"],
        certifications=["CompTIA Security+"], years_required=8,
        education_required="Bachelor of Science", location="Columbus, Ohio", remote_policy="onsite",
        clearance_required=True, citizenship_required=True, industry="fintech",
    )
    matcher = Matcher.from_requirements(requirements, Lexicon.load(ROOT / "config" / "tech_lexicon.txt"))
    result = RelevanceEngine(settings, jobs.demand(), date(2026, 12, 13)).job_match(
        master, matcher, [record for record in skills.list() if record.eligible], requirements)
    breakdown = result.fit.breakdown
    assert breakdown.overall == round(sum(c.points for c in breakdown.components), 1)
    assert len(breakdown.components) == 9
    assert 0 <= result.fit.coverage <= 1
    assert {flag.code for flag in breakdown.flags} == {"clearance", "citizenship", "years", "location"}
    assert breakdown.verdict in {"strong fit", "worth applying", "stretch", "not a fit"}
    assert len(breakdown.strengths) <= 5 and len(breakdown.gaps) <= 5
    assert "Kubernetes" in result.fit.missing
    assert candidate_years(master, date(2026, 12, 13)) == pytest.approx(4.67, abs=0.01)


def test_pipeline_uses_same_skill_scores_for_bullet_selection(setup):
    _, master, skills, _ = setup
    provider = FakeProvider({
        "extract": {"tools": ["Splunk", "Python"], "skills": ["incident triage"]},
        "rewrite": lambda step, messages: {"bullets": []},
        "skill-placement": {"placements": []},
    })
    tailored = run.analyze(master, CLEAN_JD, CachedLLM(provider, None), load_settings(), skill_store=skills)
    assert tailored.fit.breakdown is not None
    assert tailored.skill_relevance
    assert tailored.database_skills
    assert all(b.score >= 0 for b in tailored.bullets)
    assert any(c.check.startswith("skill_placement_") for c in tailored.audit_report.checks)
