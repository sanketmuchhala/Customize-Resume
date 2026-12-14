"""Structured edits, validation, proposals, and resume versions."""

import pytest

from tailor.config import load_settings
from tailor.db import Database
from tailor.db.jobs import JobStore
from tailor.db.skills import SkillStore
from tailor.db.versions import VersionStore
from tailor.editor import EditOperation, VersionedEditor, apply_operations
from tailor.importer.docx_import import import_docx
from tailor.llm.base import CachedLLM
from tailor.llm.fake import FakeProvider
from tailor.models import Bullet
from tailor.pipeline import run
from tailor.store import Store
from tailor.validate.lexicon import Lexicon
from tests.fixtures.build_docx import build
from tests.fixtures.jds import CLEAN_JD


@pytest.fixture
def setup(tmp_path):
    settings = load_settings()
    master = import_docx(build(tmp_path / "master.docx"), Lexicon()).master
    store = Store(tmp_path / "data" / "master" / "master_resume.json", tmp_path / "data" / "runs")
    database = Database(tmp_path / "data" / "tailor.db")
    skills = SkillStore(database)
    skills.sync_master(master)
    provider = FakeProvider({
        "extract": {"tools": ["Splunk", "Python"]},
        "rewrite": lambda step, messages: {"bullets": []},
        "skill-placement": {"placements": []},
    })
    llm = CachedLLM(provider, None)
    tailored = run.analyze(master, CLEAN_JD, llm, settings, skill_store=skills)
    store.save_run(tailored, master, CLEAN_JD)
    JobStore(database).record(tailored)
    versions = VersionStore(database)
    versions.ensure_initial(store, tailored.run_id)
    editor = VersionedEditor(settings, store, versions)
    return tailored, master, store, versions, editor, provider


def test_skill_operations_stay_within_categories(setup):
    tailored, master, _, _, editor, _ = setup
    if not tailored.skill_ids:
        return
    skill_id = tailored.skill_ids[0]
    reordered = apply_operations(tailored, master, editor.settings, [
        EditOperation(op="reorder_skill", source_id=skill_id, position=1),
    ])
    assert reordered.skill_ids.count(skill_id) == 1


@pytest.mark.libreoffice
def test_chat_proposal_does_not_apply_until_approved(setup):
    tailored, master, store, versions, editor, provider = setup
    target = tailored.bullets[0]
    provider._responder["structured-edit"] = {"operations": [
        {"op": "rewrite_bullet", "source_id": target.source_id, "text": target.original_text},
    ]}
    proposal = editor.chat(tailored.run_id, "Keep this bullet grounded and concise", CachedLLM(provider, None))
    assert proposal["valid"] and proposal["diff"]
    assert store.load_run(tailored.run_id)[0].bullets[0].status == target.status
    candidate, _, version, directory = editor.apply(proposal["token"])
    assert version == 2 and candidate.run_id == tailored.run_id
    assert (directory / "resume.pdf").exists()
    assert len(versions.list(tailored.run_id)) == 2


@pytest.mark.libreoffice
def test_invalid_edit_has_original_version_alternative(setup):
    tailored, _, _, _, editor, _ = setup
    target = tailored.bullets[0]
    proposal = editor.propose(tailored.run_id, [
        EditOperation(op="rewrite_bullet", source_id=target.source_id, text="Automated 900 new clouds"),
    ])
    assert not proposal["valid"]
    assert proposal["alternative"]["valid"]


@pytest.mark.libreoffice
def test_replacement_uses_master_evidence_and_creates_version(setup):
    tailored, master, store, versions, editor, _ = setup
    target = tailored.bullets[0]
    replacement = Bullet(source_id="role.northwind-labs.security-analyst.extra",
                         text="Reviewed Splunk firewall logs and documented confirmed incidents")
    master.roles[0].bullets.append(replacement)
    store.save_run(tailored, master)
    proposal = editor.propose(tailored.run_id, [
        EditOperation(op="replace_bullet", source_id=target.source_id,
                      replacement_source_id=replacement.source_id),
    ])
    assert proposal["valid"], proposal["issues"]
    candidate, _, version, _ = editor.apply(proposal["token"])
    assert version == 2
    assert candidate.bullets[0].source_id == replacement.source_id


def test_remove_and_restore_bullet_round_trip(setup):
    tailored, master, _, _, editor, _ = setup
    target = next(b for b in tailored.bullets if b.parent_id.startswith("role."))
    removed = apply_operations(tailored, master, editor.settings, [
        EditOperation(op="remove_bullet", source_id=target.source_id)])
    assert target.source_id in removed.dropped_ids
    restored = apply_operations(removed, master, editor.settings, [
        EditOperation(op="restore_bullet", source_id=target.source_id)])
    assert target.source_id not in restored.dropped_ids
    assert target.source_id in restored.pinned_ids


def test_fit_never_drops_a_pinned_bullet(setup):
    from tailor.render.fit import drop_sequence

    tailored, master, _, _, editor, _ = setup
    target = next(b for b in tailored.bullets if b.parent_id.startswith("role."))
    tailored.pinned_ids = [target.source_id]
    assert all(target.source_id not in group for group in drop_sequence(tailored, master, editor.settings))
