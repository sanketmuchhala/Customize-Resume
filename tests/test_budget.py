"""Phase 1: page length and bullets per role.

Unit tests check selection and the removal order without rendering. The
LibreOffice tests render real PDFs: a long resume is trimmed to two pages, a
shorter one keeps its optional content so it reaches at least 1.5 pages, and
the bullets per role always stay inside the budget.
"""

import json

import pytest

from tailor import ROOT
from tailor.config import Budget, RoleBudget, load_settings
from tailor.importer.docx_import import import_docx
from tailor.llm.base import CachedLLM
from tailor.llm.fake import FakeProvider
from tailor.models import JobRequirements
from tailor.pipeline import run
from tailor.pipeline.match import Matcher
from tailor.pipeline.placement import KnownSkill
from tailor.pipeline.select import select
from tailor.render.fit import drop_sequence, export, role_counts
from tailor.validate.lexicon import Lexicon
from tests.fixtures.build_docx import FakeResume, FakeRole, build
from tests.fixtures.jds import CLEAN_JD

BUDGET = Budget(max_pages=2, min_pages=1.5,
                roles=(RoleBudget(5, 5), RoleBudget(4, 4), RoleBudget(3, 4)),
                default_role=RoleBudget(2, 4), fill_relevance=0.5)


@pytest.fixture(scope="module")
def lexicon():
    return Lexicon.load(ROOT / "config" / "tech_lexicon.txt")


def three_roles() -> FakeResume:
    """Seven, six and five bullets: more than each role's budget allows."""
    na = [
        "Triaged 150+ weekly SIEM alerts in Splunk and escalated confirmed incidents to the lead",
        "Wrote Python scripts that pulled firewall logs into a daily Splunk report for the team",
        "Ran monthly Nessus scans across 4 subnets and tracked every fix through to closure",
        "Managed Active Directory accounts and access groups for 50 employees across 2 sites",
        "Documented network changes in the ticketing system and kept diagrams current",
        "Reviewed VPN access requests and removed stale accounts each quarter",
        "Answered phone calls from staff about printer problems",
    ]
    py = [
        "Built REST APIs in Python and Flask for 4 client web applications",
        "Designed PostgreSQL schemas and wrote indexed queries for reporting",
        "Automated test runs in GitHub Actions so every push ran 120 unit tests",
        "Packaged Python services in Docker images for staging and production",
        "Attended weekly planning meetings with the product owner",
        "Fixed small layout bugs in HTML templates",
    ]
    it = [
        "Patched 40 Windows workstations each month and logged results with a Python checklist",
        "Reset passwords in Active Directory and reviewed failed logins in Splunk each week",
        "Wrote a Python script that checked disk space on file servers every night",
        "Set up Splunk forwarders on 3 servers so logs reached the central index",
        "Moved furniture during the office relocation",
    ]
    return FakeResume(
        roles=[
            FakeRole("Network Analyst", "Northwind Labs", "Columbus, Ohio", "June 2023 - Present", na),
            FakeRole("Python Developer", "Northwind Labs", "Columbus, Ohio", "Jan 2022 - May 2023", py),
            FakeRole("IT Support Intern", "Contoso Print", "Dayton, Ohio", "May 2021 - Dec 2021", it),
        ],
        skills=[
            ("Security", "Splunk, Nessus, Wireshark, SIEM & Log Analysis (Splunk, Wazuh)"),
            ("Development", "Python (Automation, Flask), Bash, Git, Docker"),
            ("Soft Skills", "Technical Documentation, Incident Triage"),
        ],
    )


def identity(step, messages):
    return {"bullets": [{"id": b["id"], "text": b["text"]} for b in json.loads(messages[1]["content"])["bullets"]]}


def extractor(step, messages):
    return {"tools": ["Splunk", "Python", "Kubernetes"], "frameworks": ["PCI DSS"]}


def tailored(master, settings, known=()):
    llm = CachedLLM(FakeProvider({"extract": extractor, "rewrite": identity}), None)
    t = run.analyze(master, CLEAN_JD, llm, settings, ctx=run.Context(known=known))
    run.rewrite(t, master, llm, settings, ctx=run.Context(known=known))
    return t


# Proven on the Skills page, but the JD above does not ask for them: page filler.
FILLER = [KnownSkill(901, "Terraform", "Development", proven=True, evidence=2),
          KnownSkill(902, "Ansible", "Development", proven=True, evidence=1)]


def docx_text(path) -> str:
    from docx import Document

    return "\n".join(p.text for p in Document(str(path)).paragraphs)


def counts_by_title(t, master):
    by_id = role_counts(t, master)
    return {r.title: by_id[r.source_id] for r in master.roles}


# ---------- selection, no rendering ----------


def test_selection_cuts_each_role_to_its_budget(tmp_path, lexicon):
    master = import_docx(build(tmp_path / "m.docx", three_roles()), lexicon).master
    matcher = Matcher.from_requirements(JobRequirements(tools=["Splunk", "Python"]), lexicon)
    sel = select(master, matcher, [], BUDGET)
    per_role = {r.title: [b for b in sel.bullets if b.parent_id == r.source_id] for r in master.roles}

    assert len(per_role["Network Analyst"]) == 5
    assert len(per_role["Python Developer"]) == 4
    # Third role: its 3 best, plus a 4th that mentions a JD term (optional, for fill only).
    it = per_role["IT Support Intern"]
    assert len(it) == 4
    assert sel.optional_ids == [it[3].source_id]
    # The weakest bullets never make it in.
    texts = [b.original_text for b in sel.bullets]
    assert not any("printer problems" in x or "furniture" in x or "planning meetings" in x for x in texts)
    # The 5 Network Analyst bullets are its 5 most relevant, and those mentioning
    # a JD term come first.
    assert "Splunk" in per_role["Network Analyst"][0].original_text


def test_irrelevant_optional_bullet_is_left_out(tmp_path, lexicon):
    master = import_docx(build(tmp_path / "m.docx", three_roles()), lexicon).master
    # Nothing in the third role's 4th and 5th bullets matches this JD.
    matcher = Matcher.from_requirements(JobRequirements(tools=["Nessus"]), lexicon)
    sel = select(master, matcher, [], BUDGET)
    it = [b for b in sel.bullets if b.parent_id == master.roles[2].source_id]
    assert len(it) == 3 and not sel.optional_ids


def test_removal_order_projects_first_then_optional_and_never_below_minimum(tmp_path, lexicon):
    master = import_docx(build(tmp_path / "m.docx", three_roles(), extra_projects=3), lexicon).master
    settings = load_settings()
    t = tailored(master, settings)
    seq = drop_sequence(t, master, settings)
    flat = [i for group in seq for i in group]
    project_ids = set(t.project_ids)
    project_bullets = {b.source_id for b in t.bullets if b.parent_id in project_ids}
    optional = set(t.optional_ids)
    assert optional, "the third role should have an optional 4th bullet"

    # Every project item is removed before any optional role bullet.
    first_optional = min(flat.index(i) for i in optional)
    assert all(flat.index(i) < first_optional for i in project_bullets | project_ids)
    # No required role bullet is ever in the removal order.
    role_ids = {r.source_id for r in master.roles}
    required = {b.source_id for b in t.bullets if b.parent_id in role_ids} - optional
    assert not required & set(flat)


def test_page_filler_skills_are_the_first_thing_removed(tmp_path, lexicon):
    master = import_docx(build(tmp_path / "m.docx", three_roles(), extra_projects=3), lexicon).master
    t = tailored(master, load_settings(), FILLER)
    assert [p.suggested_by for p in t.placed_skills] == ["fill", "fill"]
    seq = drop_sequence(t, master, load_settings())
    assert seq[0] == ["dbskill:901", "dbskill:902"]
    assert not any(i.startswith("dbskill:") for group in seq[1:] for i in group)


# ---------- rendered PDFs ----------


@pytest.mark.libreoffice
def test_page_filler_is_used_only_when_page_two_is_short(tmp_path, lexicon):
    settings = load_settings()
    short = import_docx(build(tmp_path / "s.docx", three_roles(), extra_projects=0), lexicon).master
    t = tailored(short, settings, FILLER)
    res = export(t, short, settings, tmp_path / "short")
    assert res.fill < settings.budget.min_pages  # short even with everything
    assert not any(i.startswith("dbskill:") for i in t.dropped_ids)
    assert "Terraform" in docx_text(res.docx) and "Ansible" in docx_text(res.docx)

    full = import_docx(build(tmp_path / "f.docx", three_roles(), extra_projects=9), lexicon).master
    t = tailored(full, settings, FILLER)
    res = export(t, full, settings, tmp_path / "full")
    assert res.fill >= settings.budget.min_pages
    assert {"dbskill:901", "dbskill:902"} <= set(t.dropped_ids)
    assert "Terraform" not in docx_text(res.docx)


@pytest.mark.libreoffice
def test_over_long_resume_is_trimmed_to_two_pages(tmp_path, lexicon):
    master = import_docx(build(tmp_path / "long.docx", three_roles(), extra_projects=16), lexicon).master
    settings = load_settings()
    t = tailored(master, settings)

    res = export(t, master, settings, tmp_path / "run")

    assert res.pages == 2
    assert res.dropped, "16 extra projects should not fit"
    assert counts_by_title(t, master)["Network Analyst"] == 5
    assert counts_by_title(t, master)["Python Developer"] == 4
    assert counts_by_title(t, master)["IT Support Intern"] in (3, 4)
    checks = {c.check: c for c in t.audit_report.checks}
    assert checks["bullet_budget"].passed, checks["bullet_budget"].detail
    assert checks["page_count"].passed
    # Trimming took project bullets before the optional role bullet.
    if t.optional_ids[0] in t.dropped_ids:
        assert all(p in t.dropped_ids for p in t.project_ids[1:])


@pytest.mark.libreoffice
def test_short_resume_is_filled_to_at_least_one_and_a_half_pages(tmp_path, lexicon):
    master = import_docx(build(tmp_path / "short.docx", three_roles(), extra_projects=9), lexicon).master
    settings = load_settings()
    t = tailored(master, settings)

    res = export(t, master, settings, tmp_path / "run")

    assert res.pages == 2
    assert res.fill >= 1.5, res.fill
    # Nothing was trimmed, and the optional 4th bullet was used to fill the page.
    assert not res.dropped
    assert counts_by_title(t, master) == {"Network Analyst": 5, "Python Developer": 4, "IT Support Intern": 4}
    checks = {c.check: c for c in t.audit_report.checks}
    assert checks["page_fill"].passed and checks["bullet_budget"].passed
    assert t.page_fill == res.fill


def test_role_budget_by_title_and_company_wins_over_position():
    b = Budget.from_toml({"roles": [
        {"min": 5, "max": 5},
        {"title": "intern", "company": "matangi", "min": 3, "max": 4},
        {"min": 4, "max": 4},
    ]})
    # A named rule applies wherever the role sits, case-insensitively.
    assert b.for_role(0, 9, "IT Support Intern", "Matangi Printing Press") == RoleBudget(3, 4)
    # Unnamed rules count by position among themselves: the named rule is skipped.
    assert b.for_role(0, 9, "Network Analyst", "Way to Web") == RoleBudget(5, 5)
    assert b.for_role(1, 9, "Python Developer", "Way to Web") == RoleBudget(4, 4)
    # Both parts must match; with no rule left the default applies.
    assert b.for_role(2, 9, "IT Support Intern", "Other Co") == b.default_role
    # Still clamped to the bullets the role has.
    assert b.for_role(5, 2, "Support Intern", "Matangi") == RoleBudget(2, 2)


def test_role_budget_with_only_a_title_matches_any_company():
    b = Budget.from_toml({"roles": [{"title": "Python Developer", "min": 0, "max": 2}]})
    assert b.for_role(3, 5, "Python Developer", "Anywhere") == RoleBudget(0, 2)
    assert b.for_role(0, 5, "Analyst", "Anywhere") == b.default_role
