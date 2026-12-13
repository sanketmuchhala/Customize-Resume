"""Run the three sanitized JD quality reviews with real rendering."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

from tailor import ROOT
from tailor.config import load_settings
from tailor.db import Database
from tailor.db.skills import SkillStore
from tailor.importer.docx_import import import_docx
from tailor.llm.base import CachedLLM
from tailor.llm.openrouter import make_provider
from tailor.pipeline import run
from tailor.render.fit import export, export_basename
from tailor.render.pdf import page_image
from tailor.store import Store
from tests.fixtures.build_docx import build


def main() -> int:
    base = load_settings()
    work = ROOT / "data" / "quality" / "samples"
    work.mkdir(parents=True, exist_ok=True)
    master_docx = build(work / "synthetic-master.docx")
    settings = replace(
        base,
        master_docx=master_docx,
        master_json=work / "master_resume.json",
        runs_dir=work / "runs",
        cache_dir=work / "cache",
        database_path=work / "tailor.db",
        worker_enabled=False,
    )
    store = Store(settings.master_json, settings.runs_dir)
    master = import_docx(master_docx, settings.lexicon(), settings.lint_rules()).master
    store.save_master(master, from_import=True)
    skills = SkillStore(Database(settings.database_path))
    skills.sync_master(master)
    llm = CachedLLM(make_provider(settings), settings.cache_dir)
    samples = [
        ("soc_analyst", "SOC Analyst", "Harborline Health"),
        ("grc_analyst", "GRC Analyst", "Civic Compliance"),
        ("it_systems_administrator", "IT Systems Administrator", "Nexus Systems"),
    ]
    failed = False
    selected = set(sys.argv[1:])
    for slug, role, company in samples:
        if selected and slug not in selected:
            continue
        jd = (ROOT / "samples" / f"{slug}_jd.txt").read_text(encoding="utf-8")
        tailored = run.analyze(master, jd, llm, settings, company=company, role_title=role, skill_store=skills)
        run.rewrite(tailored, master, llm, settings, skill_store=skills)
        directory = store.run_dir(tailored)
        result = export(tailored, master, settings, directory, basename=export_basename(master, tailored))
        store.save_run(tailored)
        print(f"\n=== {role} at {company}: {result.pages} page, fit {tailored.fit.score} ===")
        for bullet in tailored.bullets:
            if bullet.source_id not in tailored.dropped_ids and bullet.parent_id != "summary":
                print(f"- {bullet.final_text}")
        for check in tailored.audit_report.checks:
            if not check.passed:
                failed = True
                print(f"FAIL {check.check}: {check.detail}")
        if result.pdf:
            image = ROOT / "docs" / "images" / f"quality-{slug}-1.png"
            page_image(result.pdf, 1, image)
            print(f"Image: {image}")
        print("Placements:", json.dumps([p.model_dump() for p in tailored.skill_placements], indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
