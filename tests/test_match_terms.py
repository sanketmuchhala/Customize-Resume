"""Job match: bundled JD terms, degrees in either education field, years as a guide.

Regression for a real case: a JD listing "Docker/Kubernetes", "Amazon Web Services (AWS)"
and "retrieval-augmented generation (RAG)/retrieval" matched almost nothing, a bachelor's
stored in the institution field was reported missing, and 3.1 of 4 years read as short.
"""

from datetime import date

import pytest

from tailor import ROOT
from tailor.models import Education, JobRequirements
from tailor.pipeline.match import Matcher, all_words_in, term_alternatives
from tailor.pipeline.score import education_level, score_match, years_credit
from tailor.validate.lexicon import Lexicon
from tests.fixtures.resumes import master

TODAY = date(2026, 12, 19)


@pytest.fixture(scope="module")
def lexicon():
    return Lexicon.load(ROOT / "config" / "tech_lexicon.txt")


# ---------- term alternatives ----------

@pytest.mark.parametrize("term, expected", [
    ("Docker/Kubernetes", {"Docker", "Kubernetes"}),
    ("Terraform/CloudFormation", {"Terraform", "CloudFormation"}),
    ("Amazon Web Services (AWS)", {"Amazon Web Services", "AWS"}),
    ("tool/function calling", {"tool calling", "function calling"}),
    ("retrieval-augmented generation (RAG)/retrieval", {"RAG", "retrieval-augmented generation"}),
    ("application programming interface (API) design", {"API design"}),
    ("Claude/GPT(Codex)/Gemini-class models", {"Claude", "GPT", "Codex"}),
    ("LLMOps/MLOps capabilities", {"LLMOps", "MLOps"}),
])
def test_bundled_terms_expand(term, expected):
    alts = term_alternatives(term)
    assert alts[0] == term
    assert expected <= set(alts), alts


@pytest.mark.parametrize("term", ["CI/CD", "TCP/IP", "UI/UX", "A/B testing", "Splunk"])
def test_real_slash_terms_stay_whole(term):
    assert term_alternatives(term) == [term]


def test_matcher_finds_bundled_terms_in_resume_text(lexicon):
    req = JobRequirements(tools=["Docker/Kubernetes", "Amazon Web Services (AWS)"],
                          skills=["retrieval-augmented generation (RAG)/retrieval", "tool/function calling"])
    mt = Matcher.from_requirements(req, lexicon)
    text = "Built a RAG service on AWS, packaged with Docker, using function calling for tools"
    assert {r.term for r in mt.text_hits(text)} == set(req.tools + req.skills)
    rag = next(r for r in mt.requirements if r.term.startswith("retrieval"))
    assert mt.shown_as(rag, text) == "RAG"  # the rewrite is told the resume's own wording


def test_skill_names_match_bundled_terms(lexicon):
    mt = Matcher.from_requirements(JobRequirements(tools=["Docker/Kubernetes"]), lexicon)
    assert mt.names_term(mt.requirements[0], "Docker") and not mt.names_term(mt.requirements[0], "Podman")


def test_multi_word_phrase_needs_every_word_in_one_line():
    assert all_words_in("API design", "Designed REST APIs in Flask for 4 client apps")
    assert all_words_in("data modeling", "Modeled customer data in PostgreSQL")
    assert not all_words_in("API design", "Designed the login page")  # no API
    assert not all_words_in("Kubernetes", "Ran workloads on Kubernetes")  # single words are never loosened
    assert not all_words_in("security efforts", "Patched security holes")  # "efforts" is filler, one word left


# ---------- degree and years ----------

def test_degree_found_when_import_put_it_in_the_institution_field():
    swapped = Education(source_id="e", degree="Northwind College of Engineering (State University) - City",
                        institution="Bachelor of Technology in Information Technology")
    assert education_level(swapped) == 2
    assert education_level(Education(source_id="e", degree="B.E. in Computer Engineering", institution="X")) == 2
    assert education_level(Education(source_id="e", degree="B.Tech. in IT", institution="X")) == 2
    assert education_level(Education(source_id="e", degree="M.S. Data Science", institution="X")) == 3


def test_bachelor_asked_is_met_by_swapped_fields(lexicon):
    m = master()
    m.education[0] = m.education[0].model_copy(update={
        "degree": "Northwind College (State University) - City", "institution": "Bachelor of Science in IT"})
    req = JobRequirements(tools=["Python"], education="bachelor")
    s = score_match(m, req, Matcher.from_requirements(req, lexicon), today=TODAY)
    assert next(f for f in s.flags if f.code == "education").status == "ok"
    assert next(p for p in s.parts if p.key == "education").score == 1.0


def test_years_asked_are_a_guide_not_a_cutoff(lexicon):
    assert years_credit(3.1, 4, 0.75) == 1.0
    assert years_credit(2.0, 4, 0.75) == pytest.approx(2 / 3)
    m = master(dates="Nov 2023 - Present", second_dates="Jan 2023 - Nov 2023")  # about 3.9 years
    req = JobRequirements(tools=["Python"], years_required=5)
    s = score_match(m, req, Matcher.from_requirements(req, lexicon), today=TODAY)
    flag = next(f for f in s.flags if f.code == "years")
    assert flag.status == "ok" and "guide" in flag.detail
    assert "experience against" not in s.reason  # no nagging when close enough


def test_missing_degree_lowers_the_score_but_never_forces_long_shot(lexicon):
    m = master()
    m.education = []
    req = JobRequirements(tools=["Splunk"], education="bachelor")
    s = score_match(m, req, Matcher.from_requirements(req, lexicon), today=TODAY)
    assert next(f for f in s.flags if f.code == "education").status == "fail"
    assert s.verdict != "Long shot"  # weighted, like years
