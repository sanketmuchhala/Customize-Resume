"""Skills persistence, evidence validation, aliases, and discovery approval."""

import pytest

from tailor import ROOT
from tailor.db import Database
from tailor.db.discover import discover_skills
from tailor.db.skills import SkillInput, SkillStore
from tailor.importer.docx_import import import_docx
from tailor.llm.base import CachedLLM
from tailor.llm.fake import FakeProvider
from tailor.models import JobRequirements
from tailor.pipeline.match import Matcher
from tailor.pipeline.skills import resolve_placements
from tailor.validate.lexicon import Lexicon
from tests.fixtures.build_docx import build


@pytest.fixture
def setup(tmp_path):
    master = import_docx(build(tmp_path / "master.docx"), Lexicon.load(ROOT / "config" / "tech_lexicon.txt")).master
    store = SkillStore(Database(tmp_path / "data" / "tailor.db"))
    store.sync_master(master)
    return master, store


def test_crud_alias_matching_and_eligibility(setup):
    master, store = setup
    source_id = master.roles[0].bullets[0].source_id
    unproven = store.create(SkillInput(name="Unproven Tool"), master)
    assert not unproven.eligible
    skill = store.create(SkillInput(
        name="Entra ID", canonical_name="Microsoft Entra ID", aliases=["Azure AD"], category="Identity",
        evidence=[{"source_id": source_id, "context": "job", "quote": "Triaged 150+ weekly SIEM alerts"}],
    ), master)
    assert skill.eligible
    assert store.resolve("azure ad").id == skill.id
    assert store.resolve("MICROSOFT ENTRA ID").id == skill.id
    assert store.list(query="Azure AD")[0].id == skill.id
    assert "Identity" in store.categories()

    updated = store.update(skill.id, skill.model_copy(update={"proficiency": "working"}), master)
    assert updated.proficiency == "working"
    store.delete(skill.id)
    assert store.resolve("Azure AD") is None


def test_unknown_evidence_and_alias_collision_are_rejected(setup):
    master, store = setup
    with pytest.raises(ValueError, match="not in the master"):
        store.create(SkillInput(name="Bad evidence", evidence=[{"source_id": "made.up", "context": "job"}]), master)
    with pytest.raises(ValueError, match="not present"):
        store.create(SkillInput(name="Bad quote", evidence=[{
            "source_id": master.roles[0].bullets[0].source_id, "context": "job", "quote": "Managed 900 clouds",
        }]), master)
    with pytest.raises(ValueError, match="already uses"):
        store.create(SkillInput(name="Splunk alias", aliases=["Splunk"]), master)


def test_discover_requires_valid_evidence_and_never_inserts(setup):
    master, store = setup
    source_id = master.projects[0].bullets[0].source_id
    provider = FakeProvider({"skills-discover": {"suggestions": [
        {"name": "VirtualBox", "canonical_name": "VirtualBox", "category": "Security", "evidence": [
            {"source_id": source_id, "context": "lab", "quote": "Built a VirtualBox lab"},
        ]},
        {"name": "Kubernetes", "canonical_name": "Kubernetes", "category": "Security", "evidence": [
            {"source_id": source_id, "context": "lab", "quote": "Built a Kubernetes cluster"},
        ]},
        {"name": "Splunk", "canonical_name": "Splunk", "category": "Security", "evidence": [
            {"source_id": master.roles[0].bullets[0].source_id, "context": "job", "quote": "Splunk"},
        ]},
    ]}})
    result = discover_skills(CachedLLM(provider, None), master, store)
    assert [s["name"] for s in result["suggestions"]] == ["VirtualBox"]
    assert result["rejected"] == 2
    assert store.resolve("VirtualBox") is None
    created = store.create(SkillInput.model_validate(result["suggestions"][0]), master)
    assert created.eligible and store.resolve("VirtualBox").id == created.id



def test_automatic_placement_uses_aliases_ai_categories_and_gaps(setup):
    master, store = setup
    entra = store.create(SkillInput(
        name="Entra ID", canonical_name="Microsoft Entra ID", aliases=["Azure AD"],
        category="Identity", proficiency="working",
    ), master)
    store.create(SkillInput(name="Unproven Cloud"), master)
    master.order.skill_categories.append("Identity & Access")
    matcher = Matcher.from_requirements(JobRequirements(
        tools=["Azure AD", "Kubernetes"], frameworks=["PCI DSS"],
    ), Lexicon.load(ROOT / "config" / "tech_lexicon.txt"))
    provider = FakeProvider({"skill-placement": {"placements": [
        {"source_id": f"db.{entra.id}", "category": "Identity & Access", "reason": "Identity work requested by the JD."},
    ]}})
    result = resolve_placements(master, matcher, CachedLLM(provider, None), store)
    assert [s.name for s in result.skills] == ["Entra ID"]
    assert result.skills[0].category == "Identity & Access"
    assert result.placements[0].reason == "Identity work requested by the JD."
    assert {g.term for g in result.gaps} == {"Kubernetes", "PCI DSS"}
    assert all(skill.name != "Unproven Cloud" for skill in result.skills)
