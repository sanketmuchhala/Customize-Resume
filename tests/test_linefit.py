"""Phase 2: bullet line length measured from the docx and the real font files."""

import json

import pytest

from tailor import ROOT
from tailor.config import load_settings
from tailor.importer.docx_import import import_docx
from tailor.llm.base import CachedLLM
from tailor.llm.fake import FakeProvider
from tailor.models import BulletStatus, JobRequirements, Severity, TailoredBullet
from tailor.pipeline.match import Matcher
from tailor.pipeline.rewrite import rewrite_bullets
from tailor.render.linefit import FontFileError, LineFitter, find_font_file
from tailor.validate.lexicon import Lexicon
from tests.fixtures.build_docx import build, default_resume

FILLER = ("and kept clear written notes on each step for the help desk team so that later "
          "shifts could follow the same checks without asking").split()


@pytest.fixture(scope="module")
def lexicon():
    return Lexicon.load(ROOT / "config" / "tech_lexicon.txt")


@pytest.fixture(scope="module")
def master(tmp_path_factory, lexicon):
    try:
        find_font_file("Calibri")
    except FontFileError:
        pytest.skip("needs the Calibri font installed")
    return import_docx(build(tmp_path_factory.mktemp("lf") / "r.docx"), lexicon).master


@pytest.fixture(scope="module")
def fitter(master):
    return LineFitter.from_master(master, min_last_line=0.40)


def grow(fitter, start: str, until) -> str:
    """Add filler words to start until until(fit) is true."""
    text = start
    for word in FILLER * 6:
        text = f"{text} {word}"
        if until(fitter.measure(text)):
            return text
    raise AssertionError("filler ran out")


def test_width_comes_from_the_docx(master, fitter):
    m = fitter.metrics("role_bullet")
    assert m.regular.name.lower().startswith("calibri") and m.bold != m.regular
    assert m.size == master.layout.style("role_bullet").run("main").size
    # Page text width minus the bullet indent from the docx.
    assert 0 < m.width < master.layout.text_width


def test_three_line_bullet_is_rejected(fitter):
    text = grow(fitter, "Reviewed firewall rules", lambda f: f.lines == 3)
    issues = fitter.issues(text, "role_bullet", "b1")
    assert [i.code for i in issues] == ["too_long"]
    assert issues[0].severity == Severity.error
    assert "Cut about" in issues[0].message


def test_one_word_last_line_is_a_widow(fitter):
    text = grow(fitter, "Reviewed firewall rules", lambda f: f.lines == 2)  # first word to wrap
    fit = fitter.measure(text)
    assert len(fit.lines_text[-1].split()) == 1 and fit.last_fill < 0.40
    issues = fitter.issues(text, "role_bullet", "b1")
    assert [i.code for i in issues] == ["widow"]


def test_one_line_and_full_two_line_bullets_pass(fitter):
    one = "Reviewed firewall rules every week"
    assert fitter.measure(one).lines == 1 and not fitter.issues(one, "role_bullet", "b")
    two = grow(fitter, "Reviewed firewall rules", lambda f: f.lines == 2 and f.last_fill >= 0.6)
    assert not fitter.issues(two, "role_bullet", "b")


def test_bold_runs_are_measured_wider(fitter):
    text = "Reviewed Splunk dashboards and Wireshark captures every week"
    plain = fitter.measure(text).last_fill
    bold = fitter.measure(text, bold=["Splunk", "Wireshark"]).last_fill
    assert bold > plain


def _run_rewrite(fitter, lexicon, original, responder):
    b = TailoredBullet(source_id="role.x.b1", parent_id="role.x", original_text=original, final_text=original)
    llm = CachedLLM(FakeProvider({"rewrite": responder}), None)
    matcher = Matcher.from_requirements(JobRequirements(tools=["Splunk"]), lexicon)
    rules = load_settings().lint_rules()
    out = rewrite_bullets([b], llm, matcher, lexicon, rules, approved_for_bullets=[], bold_terms=[],
                          fitter=fitter, max_bold=2)
    return out, out.bullets[0], llm


def test_widow_rewrite_is_sent_back_and_reworked(fitter, lexicon):
    original = "Reviewed firewall rules every week for the help desk team"
    widow = grow(fitter, original, lambda f: f.lines == 2)
    good = "Reviewed firewall rules for the help desk team every week"
    seen = []

    def responder(step, messages):
        items = json.loads(messages[1]["content"])["bullets"]
        seen.append(items)
        retry = "problems_with_your_last_version" in items[0]
        return {"bullets": [{"id": items[0]["id"], "text": good if retry else widow}]}

    out, b, _ = _run_rewrite(fitter, lexicon, original, responder)
    assert len(seen) == 2
    assert any("second line is only" in p for p in seen[1][0]["problems_with_your_last_version"])
    assert b.status == BulletStatus.rewritten and b.final_text == good
    assert not b.issues


def test_bullet_that_never_fits_keeps_closest_valid_text_and_is_flagged(fitter, lexicon):
    original = grow(fitter, "Reviewed firewall rules", lambda f: f.lines == 3)

    def responder(step, messages):  # always hands the same 3-line text back
        items = json.loads(messages[1]["content"])["bullets"]
        return {"bullets": [{"id": i["id"], "text": i["text"]} for i in items]}

    out, b, _ = _run_rewrite(fitter, lexicon, original, responder)
    assert b.final_text == original and b.status == BulletStatus.original
    assert [i.code for i in b.issues] == ["too_long"]
    assert b.issues[0].severity == Severity.warning  # flagged, export still allowed
    assert b.source_id not in out.fell_back


def test_master_text_that_breaks_the_rule_gets_a_line_target(fitter, lexicon):
    original = grow(fitter, "Reviewed firewall rules", lambda f: f.lines == 3)
    sent = []

    def responder(step, messages):
        items = json.loads(messages[1]["content"])["bullets"]
        sent.append(items)
        return {"bullets": [{"id": i["id"], "text": i["text"]} for i in items]}

    _run_rewrite(fitter, lexicon, original, responder)
    assert "line_target" in sent[0][0] and "Cut about" in sent[0][0]["line_target"]


@pytest.mark.libreoffice
def test_predicted_breaks_match_libreoffice(tmp_path, master, fitter):
    from tailor.render.docx_render import render_docx, untailored
    from tailor.render.linefit import calibrate
    from tailor.render.pdf import docx_to_pdf_many

    soffice = load_settings().soffice()
    if not soffice:
        pytest.skip("needs LibreOffice")
    # Add 2-line bullets so the wrap point itself is tested, not only one-liners.
    fake = default_resume()
    fake.roles[0].bullets += [
        "Built a Splunk dashboard that tracked failed logins, firewall denies and VPN sessions for 3 offices "
        "and shared it with the network team every Monday morning",
        "Moved 40 user mailboxes to a new tenant over two weekends, checked forwarding rules and shared "
        "calendars for each one, and wrote a short guide for the help desk",
    ]
    lex = Lexicon.load(ROOT / "config" / "tech_lexicon.txt")
    master = import_docx(build(tmp_path / "long.docx", fake), lex).master
    fitter = LineFitter.from_master(master, min_last_line=0.40)
    pdf = docx_to_pdf_many([render_docx(untailored(master), master, tmp_path / "u.docx")], soffice)[0]
    cal = calibrate(master, fitter, pdf)
    assert cal.rows and cal.matched == len(cal.rows), [(r.source_id, r.predicted.lines, r.actual_lines)
                                                        for r in cal.rows]
    assert cal.pillow_max_diff_pt is not None and cal.pillow_max_diff_pt < 1.0


def test_inline_project_line_is_not_held_to_bullet_rules(master, fitter):
    inline = [p.source_id for p in master.projects if p.inline]
    assert inline, "the synthetic resume has an inline labs line"
    assert not fitter.applies(inline[0])
    assert fitter.applies(master.roles[0].source_id)
    assert not fitter.applies("summary")


def test_master_text_that_breaks_a_writing_rule_never_wins_on_length(fitter, lexicon):
    # Found in the Phase 9 review: a clean rewrite that missed only the line rule lost to the master
    # text "Utilized ...", which fits the line but uses a buzzword.
    original = "Utilized firewall rules every week for the help desk team"
    words = ("comparing each change request against the approved baseline while noting every exception "
             "inside a shared tracker, confirming owners before closing tickets, then summarizing open items "
             "during weekly review meetings alongside networking leads plus documenting lessons learned").split()
    long_ok = "Reviewed firewall rules every week for the help desk team"
    for w in words:
        long_ok += " " + w
        if fitter.measure(long_ok).lines == 3:
            break
    assert fitter.measure(long_ok).lines == 3

    def responder(step, messages):
        items = json.loads(messages[1]["content"])["bullets"]
        return {"bullets": [{"id": i["id"], "text": long_ok} for i in items]}

    _, b, _ = _run_rewrite(fitter, lexicon, original, responder)
    assert b.final_text == long_ok and b.status == BulletStatus.rewritten
    assert [i.code for i in b.issues] == ["too_long"]
