"""Phase 9: writing quality rules and the quality report."""

from datetime import datetime, timezone

from tailor.config import load_settings
from tailor.models import BulletStatus, FitResult, JobRequirements, LayoutTokens, TailoredBullet, TailoredResume
from tailor.pipeline.placement import KnownSkill
from tailor.pipeline.run import bold_candidates, skill_term_set
from tailor.quality import report, score_card, summary
from tailor.validate.lint import check_outcomes, lint_bullet

S = load_settings()
RULES, LEX = S.lint_rules(), S.lexicon()


def codes(text):
    return [i.code for i in lint_bullet(text, RULES, "b")]


def test_weak_openings_are_flagged():
    for text in ("Responsible for SIEM alerts", "Worked on firewall rules", "Used Splunk to triage alerts",
                 "Helped the team patch servers", "Successfully configured VLANs", "Was the on-call analyst"):
        assert "weak_verb" in codes(text), text
    for text in ("Triaged 150+ weekly SIEM alerts in Splunk", "Configured VLANs on 12 switches",
                 "Wrote Python scripts that pulled firewall logs"):
        assert "weak_verb" not in codes(text), text


def test_results_must_come_from_the_master_line():
    src = "Ran monthly Nessus scans across 4 subnets and tracked fixes to closure"
    bad = check_outcomes(src, "Ran monthly Nessus scans across 4 subnets, reducing risk and tracking fixes", RULES)
    assert [i.code for i in bad] == ["new_outcome"] and "reducing" in bad[0].message
    src2 = "Automated log reports, reducing manual work by 5 hours a week"
    assert check_outcomes(src2, "Reduced manual work by 5 hours a week by automating log reports, reducing toil",
                          RULES) == []


def test_rewrite_validator_includes_outcomes_and_weak_verbs():
    from tailor.pipeline.rewrite import validate_rewrite

    src = "Ran monthly Nessus scans across 4 subnets and tracked fixes to closure"
    found = {i.code for i in validate_rewrite(src, "Handled monthly Nessus scans across 4 subnets, ensuring closure",
                                              [], LEX, RULES, "b")}
    assert {"weak_verb", "new_outcome"} <= found


def test_rewrite_prompt_names_weak_verbs_and_the_results_rule():
    from tailor.pipeline.rewrite import PROMPT_VERSION, _system

    text = _system(RULES, ["triaged"])
    assert PROMPT_VERSION == "rewrite-v5"
    assert "Never start with: handled" in text and "Never add a result" in text and "Substance first" in text


def test_bold_only_for_skills(tmp_path):
    from tailor.importer.docx_import import import_docx
    from tests.fixtures.build_docx import build

    master = import_docx(build(tmp_path / "m.docx"), LEX).master
    ranked = ["Splunk", "incident response", "Kubernetes", "Nessus"]
    assert bold_candidates(ranked, master, [], LEX) == ["Splunk", "Nessus"]
    k8s = KnownSkill(id=7, name="Kubernetes", category="Development", aliases=("k8s",), proven=True)
    assert bold_candidates(ranked, master, [k8s], LEX) == ["Splunk", "Kubernetes", "Nessus"]
    unproven = KnownSkill(id=7, name="Kubernetes", category="Development")
    assert "kubernetes" not in skill_term_set(master, [unproven], LEX)
    assert {"splunk", "wazuh"} <= skill_term_set(master, [], LEX)  # from "SIEM & Log Analysis (Splunk, Wazuh)"


def tailored(bullets):
    return TailoredResume(run_id="r", created_at=datetime.now(timezone.utc), jd_hash="j", master_hash="m",
                          prompt_version="p", model="m", requirements=JobRequirements(), fit=FitResult(),
                          layout=LayoutTokens(), bullets=bullets)


def test_score_card_counts_what_a_recruiter_would_notice(tmp_path):
    from tailor.importer.docx_import import import_docx
    from tests.fixtures.build_docx import build

    master = import_docx(build(tmp_path / "m.docx"), LEX).master
    b = lambda sid, parent, orig, final, bold=(): TailoredBullet(  # noqa: E731
        source_id=sid, parent_id=parent, original_text=orig, final_text=final, bold_terms=list(bold),
        status=BulletStatus.rewritten if orig != final else BulletStatus.original)
    t = tailored([
        b("a1", "role.a", "Triaged alerts in Splunk", "Triaged alerts in Splunk, ensuring coverage", ["Splunk"]),
        b("a2", "role.a", "Triaged phishing reports", "Triaged phishing reports"),
        b("a3", "role.a", "Used Nessus for scans", "Used Nessus for scans", ["Nessus", "scans", "Splunk"]),
    ])
    card = score_card("soc", t, master, RULES, skill_term_set(master, [], LEX))
    assert len(card.invented_outcomes) == 1 and len(card.weak_openings) == 1
    assert len(card.repeated_verbs) == 1 and card.bold_over and card.bold_not_skill == ['a3: "scans"']
    text = report(card, t, master, [])
    assert "Opening verbs: triaged x2, used" in text and "  - master: Triaged alerts in Splunk" in text
    assert "| soc |" in summary([card])


def test_a_line_may_not_repeat_itself_to_get_longer():
    from tailor.validate.lint import check_repeats

    src = "Wrote a backup script for the district file servers and print queues"
    padded = src + ", checking restores of the district file servers and print queues."
    found = check_repeats(src, padded, "b")
    assert [i.code for i in found] == ["repeated_phrase"]
    assert '"district file servers and print queues"' in found[0].message
    assert check_repeats(src, src + ", checking restores weekly.") == []
    # A repeat already in the master line is not the rewrite's fault.
    twice = "Patched Windows servers weekly and Windows laptops weekly"
    assert check_repeats(twice, twice) == []


def test_past_tense_lines_keep_parallel_grammar():
    assert "mixed_tense" in codes("Inspected HTTP flows during API integration, and validating secure data")
    assert "mixed_tense" not in codes("Inspected HTTP flows during API integration, validating secure data")
    assert "mixed_tense" not in codes("Inspected HTTP flows and validated secure data")
