"""Matching, fit score, skill placement and gaps, and selection."""

import pytest

from tailor import ROOT
from tailor.config import load_settings
from tailor.importer.docx_import import import_docx
from tailor.models import JobRequirements, PlacedSkill
from tailor.pipeline.match import Matcher, fit
from tailor.pipeline.placement import KnownSkill, industry_key, place_skills, skill_line_for
from tailor.pipeline.select import orphan_issues, select
from tailor.validate.lexicon import Lexicon
from tests.fixtures.build_docx import build


@pytest.fixture(scope="module")
def lexicon():
    return Lexicon.load(ROOT / "config" / "tech_lexicon.txt")


@pytest.fixture(scope="module")
def master(tmp_path_factory, lexicon):
    path = build(tmp_path_factory.mktemp("m") / "r.docx")
    return import_docx(path, lexicon).master


@pytest.fixture
def req():
    return JobRequirements(
        tools=["Splunk", "Python", "Kubernetes"],
        frameworks=["PCI DSS"],
        skills=["incident triage"],
        keywords=["firewall"],
        industry="fintech",
    )


@pytest.fixture
def matcher(req, lexicon):
    return Matcher.from_requirements(req, lexicon)


def test_fit_score_and_keyword_lists(master, matcher):
    result = fit(master, matcher)
    assert set(result.matched) == {"Splunk", "Python", "incident triage", "firewall"}
    assert set(result.missing) == {"Kubernetes", "PCI DSS"}
    # 3.5 of 5.5 weighted points (keywords count half).
    assert result.score == pytest.approx(63.6, abs=0.1)
    assert result.coverage == pytest.approx(4 / 6, abs=0.01)


def _place(master, matcher, known=(), industry="fintech", fill_max=0):
    return place_skills(master, matcher, fit(master, matcher), industry, load_settings().frameworks(),
                        known, fill_max)


def test_without_database_skills_everything_missing_is_a_gap(master, matcher):
    placed, gaps = _place(master, matcher)
    assert placed == []
    by_term = {g.term: g for g in gaps}
    assert by_term["Kubernetes"].suggested_by == "jd" and by_term["Kubernetes"].kind == "tool"
    assert by_term["PCI DSS"].suggested_by == "jd"
    assert by_term["SOX"].suggested_by == "industry" and by_term["SOX"].kind == "framework"
    assert len([g for g in gaps if g.term == "PCI DSS"]) == 1  # not listed twice
    assert "Splunk" not in by_term  # on the master already


def test_proven_database_skill_is_placed_unproven_one_is_a_gap(master, matcher):
    known = [KnownSkill(1, "Kubernetes", "Security", proven=True, why="You rated it working."),
             KnownSkill(2, "PCI DSS", "Compliance", proven=False)]
    placed, gaps = _place(master, matcher, known)
    assert [(p.name, p.category, p.suggested_by) for p in placed] == [("Kubernetes", "Security", "jd")]
    assert '"Kubernetes"' in placed[0].reason and "rated it working" in placed[0].reason
    pci = next(g for g in gaps if g.term == "PCI DSS")
    assert pci.skill_id == 2 and "unproven" in pci.reason
    assert "Kubernetes" not in {g.term for g in gaps}


def test_aliases_and_lexicon_find_the_database_skill(master, lexicon):
    m = Matcher.from_requirements(JobRequirements(tools=["K8s", "Entra ID"]), lexicon)
    known = [KnownSkill(1, "Kubernetes", "Security", proven=True),
             KnownSkill(2, "Azure Active Directory", "Security", aliases=("AAD",), proven=True)]
    placed, gaps = _place(master, m, known, industry=None)
    assert {p.name for p in placed} == {"Kubernetes", "Azure Active Directory"} and gaps == []


def test_skills_already_on_master_lines_are_never_placed_again(master, matcher):
    known = [KnownSkill(1, "Splunk", "Security", proven=True),  # same name as a master skill
             KnownSkill(2, "Splunk SIEM", "Security", proven=True, on_master=True)]
    placed, _ = _place(master, matcher, known)
    assert placed == []


def test_unknown_category_goes_to_the_closest_skills_line(master, matcher):
    known = [KnownSkill(1, "Kubernetes", "Containers & Cloud", proven=True)]
    placed, _ = _place(master, matcher, known)
    assert placed[0].category in master.order.skill_categories
    assert placed[0].category != "Soft Skills"  # pinned-last lines are not used for placement
    assert "not one of your skills lines" in placed[0].reason


def test_frameworks_follow_the_same_rule(master, matcher):
    placed, gaps = _place(master, matcher, [KnownSkill(1, "SOX", "Compliance", proven=True)])
    sox = next(p for p in placed if p.name == "SOX")
    assert sox.suggested_by == "industry" and "SOX" not in {g.term for g in gaps}


def test_framework_goes_to_compliance_line_when_one_exists(master):
    m = master.model_copy(deep=True)
    m.order.skill_categories.insert(1, "Governance, Risk & Compliance")
    assert skill_line_for("SOX", "Frameworks", "framework", m)[0] == "Governance, Risk & Compliance"


def test_certifications_are_never_placed_on_skills_lines(master, lexicon):
    m = Matcher.from_requirements(JobRequirements(certifications=["CISSP"]), lexicon)
    placed, gaps = _place(master, m, [KnownSkill(1, "CISSP", "Security", proven=True)], industry=None)
    assert [p for p in placed if p.suggested_by != "fill"] == []
    assert [(g.term, g.kind) for g in gaps] == [("CISSP", "certification")]


def test_page_filler_is_proven_unasked_skills_up_to_the_limit(master, matcher):
    known = [KnownSkill(1, "Terraform", "Development", proven=True, evidence=1),
             KnownSkill(2, "Ansible", "Development", proven=True, evidence=3),
             KnownSkill(3, "Chef", "Development", proven=False)]
    assert _place(master, matcher, known)[0] == []
    placed, _ = _place(master, matcher, known, fill_max=1)
    assert [(p.name, p.suggested_by, p.term) for p in placed] == [("Ansible", "fill", None)]
    placed, _ = _place(master, matcher, known, fill_max=5)
    assert [p.name for p in placed] == ["Ansible", "Terraform"]  # never the unproven one


@pytest.mark.parametrize("word,key", [("Fintech", "finance"), ("hospital network", "healthcare"),
                                      ("federal agency", "government"), ("bakery", None)])
def test_industry_words_map_to_framework_sets(word, key):
    assert industry_key(word, load_settings().frameworks()) == key


def test_bullets_ordered_by_relevance_roles_by_date(master, matcher):
    sel = select(master, matcher, [])
    assert sel.role_ids == [r.source_id for r in master.roles]
    first_role = [b for b in sel.bullets if b.parent_id == master.roles[0].source_id]
    # The Splunk bullet and the Python + firewall bullet outrank the Nessus one.
    assert first_role[-1].original_text.startswith("Ran monthly Nessus")
    assert all(b.final_text == b.original_text for b in sel.bullets)


def test_skill_lines_ordered_with_soft_skills_last(master, matcher):
    sel = select(master, matcher, [])
    assert sel.skill_category_order[-1] == "Soft Skills"
    names = {s.source_id: s.name for s in master.skills}
    security = [names[i] for i in sel.skill_ids if i.startswith("skill.") and
                next(s for s in master.skills if s.source_id == i).category == "Security"]
    assert security[0] in ("Splunk", "SIEM & Log Analysis (Splunk, Wazuh)")


def test_skills_deduplicated_across_lines(tmp_path, lexicon):
    from tests.fixtures.build_docx import default_resume

    fake = default_resume()
    fake.skills.append(("Tools", "Splunk, Git"))
    m = import_docx(build(tmp_path / "r.docx", fake), lexicon).master
    sel = select(m, Matcher.from_requirements(JobRequirements(tools=["Splunk"]), lexicon), [])
    names = [next(s.name for s in m.skills if s.source_id == i) for i in sel.skill_ids]
    assert names.count("Splunk") == 1 and names.count("Git") == 1


def test_placed_skills_join_their_line_and_bold_list(master, matcher):
    placed = [PlacedSkill(skill_id=1, name="Kubernetes", category="Development", term="Kubernetes"),
              PlacedSkill(skill_id=2, name="Ansible", category="Development", suggested_by="fill")]
    sel = select(master, matcher, placed)
    assert "Development" in sel.skill_category_order
    assert "Kubernetes" in sel.ranked_terms and "Ansible" not in sel.ranked_terms


def test_orphan_skills_are_caught(master):
    placed = [PlacedSkill(skill_id=7, name="Kubernetes", category="Development")]
    issues = orphan_issues(master, [master.skills[0].source_id, "skill.made-up"], placed, set())
    assert len(issues) == 2 and all(i.code == "orphan_skill" for i in issues)
    assert orphan_issues(master, [master.skills[0].source_id], placed, {7}) == []
