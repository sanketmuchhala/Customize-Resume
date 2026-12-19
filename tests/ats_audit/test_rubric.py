from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tailor.ats_audit import audit_resume_file, load_rubric, normalize_skill
from tailor.ats_audit.checks import contacts, date_styles

from .fixtures import build_docx


def test_rubric_has_transparent_layers_and_valid_weights():
    rubric = load_rubric()
    a, b, c = (rubric[f"layer_{layer}"] for layer in "abc")
    assert a["bands"] == {"exceptional": 90, "strong": 85, "solid": 80, "needs_work": 0}
    assert a["category_weights"] == {"impact": 35, "brevity_style": 25, "growth_competency": 20, "ats_hygiene": 20}
    assert sum(a["category_weights"].values()) == 100
    assert a["ats_parse_failure_cap_pct"] == 40
    assert set(a["seniority_profiles"]) == {"entry", "mid", "senior", "exec"}
    for weights in b["presets"].values():
        assert sum(weights.values()) == 100
    assert b["guardrails"]["missing_required_tech_skills_cap"] == 79
    assert b["guardrails"]["missing_required_tech_skills_trigger"] == 2
    assert b["guardrails"]["score_divergence_threshold"] == 30
    assert c["max_file_size_mb"] == 2.5
    assert len(c["standard_section_headings"]) == 6


@pytest.mark.parametrize("alias, expected", [
    (" JS ", "JavaScript"), ("ＴＳ", "TypeScript"), ("K8S", "Kubernetes"),
    ("py", "Python"), ("postgres", "PostgreSQL"), ("AWS", "Amazon Web Services"),
    ("gcp", "Google Cloud Platform"), ("sklearn", "scikit-learn"), ("tf", "TensorFlow"),
    ("ml", "Machine Learning"), ("react.js", "React"), ("C#", "C#"),
    ("Unlisted  Tool", "Unlisted Tool"),
])
def test_skill_aliases(alias, expected):
    rubric = load_rubric()
    assert normalize_skill(alias, rubric) == expected
    assert normalize_skill(expected, rubric) == expected


def test_all_aliases_are_idempotent():
    rubric = load_rubric()
    for alias, canonical in rubric["layer_b"]["skill_aliases"].items():
        assert normalize_skill(alias, rubric) == canonical
        assert normalize_skill(canonical, rubric) == canonical


def test_date_style_matching_does_not_double_count_nested_years():
    patterns = load_rubric()["layer_c"]["accepted_date_formats"]
    assert set(date_styles("Jan 2024 - December 2025", patterns)) == {"month_year"}
    assert set(date_styles("01/2024 - 12/2025", patterns)) == {"numeric_month_year"}
    assert set(date_styles("2024-01 - 2025-12", patterns)) == {"iso_year_month"}
    assert set(date_styles("2022 - 2024", patterns)) == {"year_only"}
    assert set(date_styles("Jan 2024 - 05/2023", patterns)) == {"month_year", "numeric_month_year"}
    assert set(date_styles("Jan 2024 - 2025", patterns)) == {"month_year", "year_only"}


def test_phone_detection_does_not_accept_date_ranges():
    assert contacts("2024-01 - 2025-01") == set()
    assert contacts("2020 - 2024") == set()
    assert contacts("alex@example.test | +44 20 7946 0123") == {"email", "phone"}


def test_default_rubric_is_independent_of_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert load_rubric()["schema_version"] == 1


def test_custom_rubric_changes_file_size_threshold(tmp_path):
    rubric = load_rubric()
    rubric["layer_c"]["max_file_size_mb"] = 0.001
    custom = tmp_path / "custom.yaml"
    custom.write_text(yaml.safe_dump(rubric), encoding="utf-8")
    path = tmp_path / "small.docx"
    build_docx(path)
    assert audit_resume_file(path).overall_status == "pass"
    report = audit_resume_file(path, custom)
    assert report.overall_status == "fail"
    assert report.findings[0].check_id == "file_size_limit"


@pytest.mark.parametrize("change", ["weights", "negative_limit", "bad_regex", "alias_conflict", "wrong_version"])
def test_invalid_rubric_is_a_configuration_error(tmp_path, change):
    rubric = load_rubric()
    if change == "weights":
        rubric["layer_a"]["category_weights"]["impact"] = 36
    elif change == "negative_limit":
        rubric["layer_c"]["max_file_size_mb"] = -1
    elif change == "bad_regex":
        rubric["layer_c"]["accepted_date_formats"]["bad"] = "["
    elif change == "alias_conflict":
        rubric["layer_b"]["skill_aliases"][" JS "] = "Java"
    else:
        rubric["schema_version"] = 999
    path = tmp_path / "bad.yaml"
    path.write_text(yaml.safe_dump(rubric), encoding="utf-8")
    with pytest.raises(ValueError):
        load_rubric(path)


def test_missing_rubric_is_not_misreported_as_a_bad_resume(tmp_path):
    with pytest.raises(FileNotFoundError):
        audit_resume_file(tmp_path / "resume.docx", tmp_path / "missing.yaml")


def test_config_can_be_parsed_directly_as_yaml():
    path = Path(__file__).resolve().parents[2] / "config/rubric.yaml"
    assert yaml.safe_load(path.read_text())["schema_version"] == 1
