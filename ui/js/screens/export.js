// Export: a live preview of the real document next to an editor, a chat, and the
// version history. Every change (typed, or proposed by the chat) is checked on the
// server first; a refused change comes back with the closest version that passes.
// Undo and redo work across the page (Ctrl+Z, Ctrl+Shift+Z), and any saved
// version can be restored or exported on its own.
import { api, emptyState, fmtDate, h, mount, pageHead, toast, withBusy } from "../dom.js";
import { currentToken, refreshStatus, stepper } from "../app.js";

const CHECK_NAMES = {
  jd_hidden_text_removed: "Hidden text stripped from the job description",
  jd_isolated: "Job description kept away from your resume text",
  rewrite_ids_match: "Rewrite returned exactly the bullets it was given",
  facts_and_lint: "No new facts, banned phrases or buzzwords",
  no_orphan_skills: "Every skill is backed or approved",
  bold_rules: "Bold limited to approved terms",
  llm_errors: "Model calls",
  page_count: "Fits the page limit",
  layout_locked: "Layout matches your master",
  header_footer_unchanged: "Header and footer unchanged",
  fonts_embedded: "Fonts embedded in the PDF",
  pdf_created: "PDF created",
  pdf_metadata: "PDF metadata cleaned",
  docx_core_properties: "Document properties blanked",
  docx_company_blank: "Company field blanked",
  docx_no_comments: "No comments",
  docx_no_tracked_changes: "No tracked changes",
  docx_no_watermark: "No watermark",
  no_empty_bullets: "No empty bullets",
  no_em_dashes: "No em dashes",
  headings_kept_with_next: "No heading stranded at the bottom of a page",
  skill_placement: "Skills placed from your Skills page",
  line_fit: "Bullets fill their lines",
};
const TABS = [["edit", "Edit"], ["chat", "Chat"], ["history", "History"], ["files", "Download and audit"]];
const EXAMPLES = ["Put my strongest Splunk line first", "Make the lines of my first job shorter",
  "Remove the weakest project line"];

export async function render(view, runId) {
  const token = currentToken();
  const [data, status] = await Promise.all([api(`/api/runs/${runId}?editor=true`), refreshStatus()]);
  if (token !== currentToken()) return;
  let run = data.run, files = data.files, hist = data.history;
  let notShown = data.not_shown || [], canAdd = data.can_add || [];
  const parents = data.parents, skills = data.skills;
  const live = () => token === currentToken();
  const rewritten = run.audit_report.checks.some(c => c.check === "rewrite_ids_match");
  let tab = sessionStorage.getItem("exportTab") || "edit";
  let editedSinceExport = false;

  if (!rewritten) {
    mount(view, stepper(runId, "export"), pageHead("Export"),
      emptyState("Not rewritten yet", "Run the rewrite and review the bullets before exporting.",
        h("a.btn.primary", { href: `#/run/${runId}/fit` }, "Go to fit")));
    return;
  }

  // ---------- applying changes ----------
  /** Send ops. Returns {ok, results}; refused ops come back with their reasons and alternatives. */
  async function send(ops, label = "") {
    try {
      const out = await api(`/api/runs/${runId}/edits`, { method: "POST", body: { ops, label } });
      await took(out);
      return { ok: true, results: out.results };
    } catch (e) {
      if (e.status === 422 && e.data && e.data.results) return { ok: false, results: e.data.results };
      toast(e.message, "bad");
      return { ok: false, results: [] };
    }
  }
  /** Take a new state from the server and redraw everything that shows it. */
  async function took(out) {
    run = out.run; hist = out.history || hist;
    editedSinceExport = true;
    const fresh = await api(`/api/runs/${runId}?editor=true`).catch(() => null);
    if (!live()) return;
    if (fresh) { notShown = fresh.not_shown || []; canAdd = fresh.can_add || []; hist = fresh.history || hist; }
    drawHead(); drawPanel(); refreshPreview();
  }
  async function step(path, button) {
    const run_ = () => api(path, { method: "POST" });
    const out = button ? await withBusy(button, "", run_) : await run_().catch(e => toast(e.message, "bad"));
    if (out) {
      await took(out);
      toast(path.endsWith("undo") ? "Undone" : path.endsWith("redo") ? "Redone" : "Moved to that step");
    }
  }

  // ---------- live preview ----------
  const pages = h("div.preview-pages", { "aria-label": "Live preview of your resume" });
  const pvState = h("div.row.small.muted", { role: "status", "aria-live": "polite" });
  let pvBusy = false, pvAgain = false, pvKey = "";
  async function refreshPreview() {
    if (!status || !status.libreoffice) {
      mount(pvState, "LibreOffice was not found, so there is no live preview. Edits still apply to the .docx.");
      return;
    }
    if (pvBusy) { pvAgain = true; return; }
    pvBusy = true;
    pages.classList.add("stale");
    mount(pvState, h("span.spinner", { "aria-hidden": "true" }), "Updating the preview from the real document");
    try {
      const d = await api(`/api/runs/${runId}/draft`, { method: "POST" });
      if (!live()) return;
      if (d.key !== pvKey) {
        pvKey = d.key;
        mount(pages, Array.from({ length: d.pages || 1 }, (_, i) => h("img.preview-page", {
          src: `/api/runs/${runId}/draft/${i + 1}.png?k=${d.key}`, alt: `Page ${i + 1} of the preview`,
          width: 1224, height: 1584 })));
      }
      const fill = d.fill ? `${d.fill.toFixed(2)} pages` : `${d.pages} page${d.pages === 1 ? "" : "s"}`;
      mount(pvState, h("span.pill.ok", "Up to date"), h("span", fill),
        d.dropped.length > 0 && h("span", `${d.dropped.length} item${d.dropped.length === 1 ? "" : "s"} left out to fit`),
        d.failed.length > 0 && h("span.pill.bad", { title: d.failed.map(c => CHECK_NAMES[c] || sentence(c)).join("; ") },
          `${d.failed.length} check${d.failed.length === 1 ? "" : "s"} failing: ${d.failed.map(c => CHECK_NAMES[c] || sentence(c)).join("; ")}`));
    } catch (e) {
      if (live()) mount(pvState, h("span.pill.bad", "Preview failed"), e.message);
    } finally {
      pvBusy = false;
      pages.classList.remove("stale");
      if (pvAgain && live()) { pvAgain = false; refreshPreview(); }
    }
  }

  // ---------- header: undo, redo, export ----------
  const undoBtn = h("button", { type: "button", title: "Undo (Ctrl+Z)",
    onclick: e => step(`/api/runs/${runId}/undo`, e.currentTarget) }, "Undo");
  const redoBtn = h("button", { type: "button", title: "Redo (Ctrl+Shift+Z)",
    onclick: e => step(`/api/runs/${runId}/redo`, e.currentTarget) }, "Redo");
  const go = h("button.primary", { type: "button" });
  const errors = h("div", { style: { marginBottom: "14px" } });
  function drawHead() {
    undoBtn.disabled = !hist.can_undo;
    redoBtn.disabled = !hist.can_redo;
    mount(go, files.some(f => f.endsWith(".docx")) ? "Export again" : "Export");
  }
  go.addEventListener("click", async () => {
    const out = await withBusy(go, "Exporting", () => api(`/api/runs/${runId}/export`, { method: "POST" }), errors);
    if (out) {
      run = out.run; files = out.files; editedSinceExport = false;
      toast(`Exported: ${out.pages ?? "?"} page${out.pages === 1 ? "" : "s"}`);
      tab = "files"; drawHead(); drawPanel();
    }
  });
  const onKey = e => {
    if (!live()) { document.removeEventListener("keydown", onKey); return; }
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    if (e.target.closest && e.target.closest("input, textarea, select, [contenteditable]")) return;
    const k = e.key.toLowerCase();
    if (k === "z" && !e.shiftKey && hist.can_undo) { e.preventDefault(); step(`/api/runs/${runId}/undo`); }
    else if ((k === "y" || (k === "z" && e.shiftKey)) && hist.can_redo) { e.preventDefault(); step(`/api/runs/${runId}/redo`); }
  };
  document.addEventListener("keydown", onKey);

  // ---------- the side panel ----------
  const panel = h("div.stack.collab-panel");
  function drawPanel() {
    sessionStorage.setItem("exportTab", tab);
    const bar = h("div.tabs", { role: "tablist", "aria-label": "Export tools" },
      TABS.map(([id, label]) => h("button.tab", {
        type: "button", role: "tab", "aria-selected": String(id === tab), class: id === tab ? "on" : null,
        onclick: () => { tab = id; drawPanel(); } }, label)));
    const body = { edit: editTab, chat: chatTab, history: historyTab, files: filesTab }[tab]();
    mount(panel, bar, h("div", { role: "tabpanel" }, body));
  }

  // ----- Edit -----
  function editTab() {
    const gone = new Set(run.excluded_ids || []);
    const trimmed = new Set(run.dropped_ids || []);
    const out = [];
    const summary = run.bullets.filter(b => b.parent_id === "summary");
    if (summary.length) out.push(h("section.edit-sec", h("h3", "Summary"), summary.map(b => lineRow(b, gone, trimmed))));
    const group = (title, ids, removable) => ids.length > 0 && h("div.stack", h("h3.edit-group", title), ids.map(pid => {
      const extra = notShown.filter(n => n.parent === pid);
      const off = gone.has(pid);
      return h("section.edit-sec", { class: off ? "off" : null },
        h("div.row", h("h4", parents[pid] || pid), h("span.spacer"),
          removable && (off
            ? h("button.small", { type: "button", onclick: () => send([{ op: "restore", id: pid }]) }, "Restore")
            : h("button.ghost.small.danger", { type: "button", onclick: () => send([{ op: "remove", id: pid }]) }, "Remove all"))),
        !off && run.bullets.filter(b => b.parent_id === pid).map(b => lineRow(b, gone, trimmed)),
        !off && extra.length > 0 && h("details.not-shown",
          h("summary.small", `${extra.length} more line${extra.length === 1 ? "" : "s"} in your master`),
          extra.map(n => h("div.row.add-back", h("span.small", n.text), h("span.spacer"),
            h("button.small", { type: "button", onclick: () => send([{ op: "restore", id: n.id }]) }, "Add")))));
    }));
    out.push(group("Experience", run.role_ids, true), group("Projects", run.project_ids, true),
      group("Education", run.education_ids.filter(id => run.bullets.some(b => b.parent_id === id)), false));
    return h("div.stack",
      h("p.small.muted", "Edit a line, then press Ctrl+Enter or click away to check and apply it. A change that adds anything not in your master resume is refused and the closest version that passes is offered."),
      out, skillsEditor(gone));
  }

  function lineRow(b, gone, trimmed) {
    const removed = gone.has(b.source_id);
    const siblings = run.bullets.filter(x => x.parent_id === b.parent_id);
    const pos = siblings.indexOf(b);
    const box = h("textarea.line-edit", { rows: 1, value: b.final_text, disabled: removed, spellcheck: true,
      "aria-label": `Line ${pos + 1} of ${parents[b.parent_id] || "the summary"}` });
    const note = h("div");
    const grow = () => { box.style.height = "auto"; box.style.height = `${box.scrollHeight + 2}px`; };
    requestAnimationFrame(grow);
    box.addEventListener("input", grow);
    // The text rewraps when the box's width changes (layout settles, window resized,
    // tab shown again), so grow again then; only on width, to avoid a resize loop.
    let lastWidth = 0;
    new ResizeObserver(([e]) => {
      const w = Math.round(e.contentRect.width);
      if (w && w !== lastWidth) { lastWidth = w; grow(); }
    }).observe(box);
    let busy = false, refused = "";
    async function commit() {
      const text = box.value.replace(/\s+/g, " ").trim();
      // Clicking "Use this instead" blurs the box first; do not check the refused text twice.
      if (busy || removed || text === b.final_text || text === refused) return;
      busy = true;
      box.classList.add("checking");
      const out = await send([{ op: "set_bullet", id: b.source_id, text }]);
      busy = false;
      box.classList.remove("checking");
      if (out.ok || !live() || !out.results[0]) return;
      refused = text;
      mount(note, refusal(out.results[0], async alt => {
        const again = await send([alt]);
        if (!again.ok) toast("That did not pass either.", "bad");
      }, () => { box.value = b.final_text; grow(); mount(note); }));
    }
    box.addEventListener("keydown", e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); commit(); } });
    box.addEventListener("blur", commit);
    const warnings = (b.issues || []).filter(i => i.severity !== "error");
    const isTrimmed = trimmed.has(b.source_id) && !removed;
    return h("div.line-row", { class: removed ? "off" : isTrimmed ? "trimmed" : null },
      box,
      h("div.row.line-tools",
        b.status === "edited" && h("span.pill.accent", "Edited by you"),
        b.status === "rewritten" && h("span.pill", "Rewritten"),
        isTrimmed && h("span.pill.warn", { title: "Left out of the last export to fit the page limit" }, "Trimmed to fit"),
        b.lines != null && h("span.small.muted", `${b.lines} line${b.lines === 1 ? "" : "s"}`),
        h("span.spacer"),
        !removed && siblings.length > 1 && h("button.ghost.small.icon", { type: "button", disabled: pos === 0,
          "aria-label": "Move up", title: "Move up", onclick: () => send([{ op: "move", id: b.source_id, to: pos - 1 }]) }, "↑"),
        !removed && siblings.length > 1 && h("button.ghost.small.icon", { type: "button", disabled: pos === siblings.length - 1,
          "aria-label": "Move down", title: "Move down", onclick: () => send([{ op: "move", id: b.source_id, to: pos + 1 }]) }, "↓"),
        !removed && b.final_text !== b.original_text && h("button.ghost.small", { type: "button", title: b.original_text,
          onclick: () => send([{ op: "revert_bullet", id: b.source_id }]) }, "Master wording"),
        removed
          ? h("button.small", { type: "button", onclick: () => send([{ op: "restore", id: b.source_id }]) }, "Restore")
          : h("button.ghost.small.danger", { type: "button", onclick: () => send([{ op: "remove", id: b.source_id }]) }, "Remove")),
      warnings.length > 0 && h("ul.small.warn-list", warnings.map(i => h("li", i.message))),
      note);
  }

  function skillsEditor(gone) {
    const lines = run.skill_category_order.map(cat => {
      const master = run.skill_ids.filter(id => skills[id] && skills[id].category === cat);
      const placed = run.placed_skills.filter(p => p.category === cat);
      const chip = (id, name, i) => h("span.skill-chip", { class: gone.has(id) ? "off" : null },
        i > 0 && h("button.chip-x", { type: "button", "aria-label": `Move ${name} earlier`, title: "Move earlier",
          onclick: () => send([{ op: "move", id, to: i - 1 }]) }, "‹"),
        h("span", name),
        gone.has(id)
          ? h("button.chip-x", { type: "button", "aria-label": `Restore ${name}`, onclick: () => send([{ op: "restore", id }]) }, "+")
          : h("button.chip-x", { type: "button", "aria-label": `Remove ${name}`, onclick: () => send([{ op: "remove", id }]) }, "×"));
      return h("div.skill-line", h("strong.small", cat),
        h("div.chips", master.map((id, i) => chip(id, skills[id].name, i)),
          placed.map(p => chip(`dbskill:${p.skill_id}`, p.name, 0))));
    });
    const input = h("input", { type: "text", list: "can-add-skills", placeholder: "Add a skill from your master or Skills page",
      "aria-label": "Skill to add" });
    const add = h("button.small", { type: "submit" }, "Add");
    const out = h("div");
    return h("section.edit-sec",
      h("h3", "Skills"),
      lines,
      h("form.row.inline-form", { onsubmit: async e => {
        e.preventDefault();
        if (!input.value.trim()) return;
        const r = await withBusy(add, "", () => send([{ op: "add_skill", name: input.value.trim() }]));
        if (r && !r.ok && r.results[0]) mount(out, h("div.note.warn", r.results[0].reason));
      } }, input, add, h("datalist#can-add-skills", canAdd.map(n => h("option", { value: n })))),
      out,
      h("p.small.muted", "Only skills on your master skills lines, or proven on your ", h("a", { href: "#/skills" }, "Skills page"), ", can be added."));
  }

  // ----- Chat -----
  const chatKey = `chat:${runId}`;
  let log = JSON.parse(sessionStorage.getItem(chatKey) || "[]");
  let thinking = false;
  const saveLog = () => sessionStorage.setItem(chatKey, JSON.stringify(log.slice(-30)));
  function chatTab() {
    const box = h("textarea", { rows: 3, placeholder: "Ask for a change, e.g. “Make the Nessus line fit on one line”",
      "aria-label": "Ask for a change", maxLength: 2000 });
    const sendBtn = h("button.primary", { type: "submit", disabled: thinking }, thinking ? "Thinking" : "Ask");
    const list = h("div.chat-log", { "aria-live": "polite" }, log.map((m, i) => message(m, i)),
      thinking && h("div.msg-app.muted", h("span.spinner", { "aria-hidden": "true" }), "Working out the changes"));
    const ask = async text => {
      if (!text.trim() || thinking) return;
      log.push({ who: "you", text: text.trim() });
      thinking = true; saveLog(); drawPanel();
      let out;
      try {
        out = await api(`/api/runs/${runId}/chat`, { method: "POST", body: { message: text.trim() } });
      } catch (e) {
        out = { reply: `That did not work: ${e.message}`, results: [] };
      }
      thinking = false;
      if (!live()) return;
      log.push({ who: "app", text: out.reply, results: out.results, errors: out.errors || [], request: text.trim() });
      saveLog();
      if (tab === "chat") drawPanel();
    };
    box.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(box.value); } });
    requestAnimationFrame(() => { list.scrollTop = list.scrollHeight; if (tab === "chat" && !thinking) box.focus(); });
    return h("div.stack",
      h("p.small.muted", "The chat sees your resume lines and skills, never the job posting. It can reword, remove, restore and reorder lines, and add skills from your Skills page. It cannot add facts, and nothing changes until you apply it."),
      log.length ? list : h("div.chips", EXAMPLES.map(x => h("button.small.ghost", { type: "button", onclick: () => ask(x) }, x))),
      h("form.stack", { onsubmit: e => { e.preventDefault(); ask(box.value); } },
        box, h("div.row", log.length > 0 && h("button.ghost.small", { type: "button",
          onclick: () => { log = []; saveLog(); drawPanel(); } }, "Clear chat"), h("span.spacer"), sendBtn)));
  }

  function message(m, idx) {
    if (m.who === "you") return h("div.msg-you", m.text);
    const results = m.results || [];
    const picks = results.map(r => r.ok ? r.op : r.alternative);
    const chosen = picks.map(p => !!p);
    const apply = h("button.primary.small", { type: "button" }, "Apply selected");
    const cards = results.map((r, i) => h("div.proposal", { class: r.ok ? null : "refused" },
      h("div.row", { style: { alignItems: "flex-start", flexWrap: "nowrap" } },
        picks[i] && !m.applied && h("input", { type: "checkbox", checked: true,
          "aria-label": r.ok ? `Apply: ${r.summary}` : `Apply the closest version that passes: ${r.summary}`,
          onchange: e => { chosen[i] = e.target.checked; apply.disabled = !chosen.some(Boolean); } }),
        h("div.stack", { style: { gap: "4px", flex: "1" } },
          h("strong.small", r.ok ? r.summary : `${r.summary}: refused`),
          r.ok ? (r.diff.length > 0 && h("div.diff", diffNodes(r.diff)))
            : [h("div.small.bad-text", r.reason),
              r.alternative ? [h("div.small.muted", "Closest version that passes. ", r.alternative_note),
                h("div.diff", diffNodes(r.alternative_diff))]
                : r.alternative_note && h("div.small.muted", r.alternative_note)],
          (r.issues || []).filter(x => x.severity !== "error").map(x => h("div.small.muted", "Note: ", x.message))))));
    apply.addEventListener("click", async () => {
      const ops = picks.filter((p, i) => p && chosen[i]);
      const out = await withBusy(apply, "Applying", () => send(ops, `Chat: ${m.request.slice(0, 80)}`));
      if (out && out.ok) {
        log[idx].applied = true; saveLog();
        toast(`Applied ${ops.length} change${ops.length === 1 ? "" : "s"}`);
        drawPanel();
      } else if (out) toast("The resume changed since this was proposed. Ask again.", "bad");
    });
    return h("div.msg-app",
      h("p", m.text),
      cards,
      (m.errors || []).map(e => h("p.small.muted", e)),
      picks.some(Boolean) && (m.applied ? h("span.pill.ok", "Applied") : h("div.row", h("span.spacer"), apply)));
  }

  // ----- History -----
  function historyTab() {
    const name = h("input", { type: "text", placeholder: "Name this version, e.g. “Short, Splunk first”",
      maxLength: 100, "aria-label": "Snapshot name" });
    const save = h("button.small", { type: "submit" }, "Save snapshot");
    const versions = h("div", h("p.small.muted", "Loading saved versions"));
    api(`/api/runs/${runId}/history`).then(hv => { if (live()) mount(versions, versionList(hv.versions)); },
      e => mount(versions, h("p.small", e.message)));
    const steps = [...(hist.steps || [])].reverse();
    return h("div.stack",
      h("div.card.flat.stack",
        h("div.row", h("h3", "Edits"), h("span.spacer"),
          h("button.small", { type: "button", disabled: !hist.can_undo, onclick: e => step(`/api/runs/${runId}/undo`, e.currentTarget) }, "Undo"),
          h("button.small", { type: "button", disabled: !hist.can_redo, onclick: e => step(`/api/runs/${runId}/redo`, e.currentTarget) }, "Redo")),
        steps.length ? h("ol.history-steps", steps.map(s => h("li", { class: s.current ? "current" : null },
          h("div", h("div.small", s.label), h("div.small.muted", fmtDate(s.created_at))),
          s.current ? h("span.pill.accent", "Now")
            : h("button.ghost.small", { type: "button", onclick: e => step(`/api/runs/${runId}/history/${s.seq}`, e.currentTarget) }, "Go here"))))
          : h("p.small.muted", "No edits yet. Every change you make shows up here and can be undone.")),
      h("div.card.flat.stack",
        h("h3", "Saved versions"),
        h("p.small.muted", "Saved after each step, and whenever you save a snapshot. Restore one to keep working from it, or export it on its own without changing the current resume."),
        h("form.row.inline-form", { onsubmit: async e => {
          e.preventDefault();
          const out = await withBusy(save, "Saving", () => api(`/api/runs/${runId}/snapshots`, { method: "POST", body: { name: name.value } }));
          if (out) { name.value = ""; mount(versions, versionList(out.versions)); toast("Snapshot saved"); }
        } }, name, save),
        versions));
  }

  function versionList(vs) {
    if (!vs.length) return h("p.small.muted", "No saved versions yet.");
    return h("ol.history-steps", [...vs].reverse().map(v => h("li",
      h("div", h("div.small", v.label),
        h("div.small.muted", fmtDate(v.created_at), v.score != null ? ` · match ${Math.round(v.score)}` : "")),
      h("span.row", { style: { gap: "4px", justifyContent: "flex-end" } },
        v.files.some(f => f.endsWith(".pdf")) && h("a.btn.small.ghost", { href: `/api/runs/${runId}/versions/${v.id}/files/pdf` }, "PDF"),
        v.files.some(f => f.endsWith(".docx")) && h("a.btn.small.ghost", { href: `/api/runs/${runId}/versions/${v.id}/files/docx` }, ".docx"),
        h("button.ghost.small", { type: "button", title: "Make this version the current one (can be undone)",
          onclick: async e => {
            const out = await withBusy(e.currentTarget, "", () => api(`/api/runs/${runId}/versions/${v.id}/restore`, { method: "POST" }));
            if (out) { await took(out); toast(`Back to “${v.label}”`); }
          } }, "Restore"),
        h("button.small", { type: "button", title: "Render this version on its own; the current resume is not changed",
          onclick: async e => {
            const out = await withBusy(e.currentTarget, "Exporting", () => api(`/api/runs/${runId}/versions/${v.id}/export`, { method: "POST" }));
            if (out) { toast("Exported that version"); drawPanel(); }
          } }, v.files.length ? "Export again" : "Export")))));
  }

  // ----- Download and audit -----
  function filesTab() {
    const hasPdf = files.some(f => f.endsWith(".pdf"));
    const hasDocx = files.some(f => f.endsWith(".docx"));
    const checks = run.audit_report.checks;
    const failed = checks.filter(c => !c.passed).length;
    return h("div.stack",
      !hasDocx ? h("div.note", "Not exported yet. Export builds the .docx from your master's own styles",
        status && status.libreoffice ? " and a matching PDF" : "", `, trimmed to ${status ? status.max_pages : 2} pages if needed.`)
        : editedSinceExport && h("div.note.warn", "You changed the resume after the last export. Export again to include the changes."),
      hasDocx && h("div.card.flat",
        h("div.card-head", h("h3", "Download")),
        h("div.row",
          h("a.btn.primary", { href: `/api/runs/${runId}/files/docx` }, ".docx"),
          hasPdf && h("a.btn.primary", { href: `/api/runs/${runId}/files/pdf` }, ".pdf"),
          h("a.btn", { href: `/api/runs/${runId}/files/json` }, ".json")),
        h("p.small.muted", { style: { marginTop: "10px" } }, files.join(", ")),
        hasPdf && h("p.small", h("a", { href: `/api/runs/${runId}/files/pdf?inline=true`, target: "_blank", rel: "noopener" },
          "Open the exported PDF in a new tab"))),
      h("div.card.flat.row", { style: { gap: "28px" } },
        h("div.stat", h("strong", run.page_count ?? "?"), h("span", run.page_count === 1 ? "Page" : "Pages")),
        h("div.stat", h("strong", Math.round(run.match ? run.match.score : run.fit.score)), h("span", "Match")),
        h("div.stat", h("strong", checks.length - failed, h("span.muted", { style: { fontSize: "18px" } }, ` / ${checks.length}`)),
          h("span", "Checks passed"))),
      scoreCards(),
      h("details.card.flat.audit", { open: failed > 0 },
        h("summary.card-head", h("h3", "Audit"), h("span.spacer"),
          h("span.pill", { class: failed ? "bad" : "ok" }, failed ? `${failed} failed` : "All passed")),
        h("ul.checks", [...checks].sort((a, b) => a.passed - b.passed).map(c => h("li",
          h("span.ico", { class: c.passed ? "ok" : "bad", "aria-label": c.passed ? "Passed" : "Failed" }, c.passed ? "✓" : "✕"),
          h("div", h("div.name", CHECK_NAMES[c.check] || sentence(c.check)), c.detail && h("div.detail", c.detail)))))));
  }

  // ----- Layer A (quality, never uses the job) and Layer C (ATS parse audit): separate cards -----
  function scoreCards() {
    const quality = h("div.card.flat.score-card", h("p.small.muted", "Scoring resume quality…"));
    const ats = h("div.card.flat.score-card", h("p.small.muted", "Reading the exported files…"));
    api(`/api/runs/${runId}/quality`).then(q => { if (live()) mount(quality, ...qualityCard(q)); },
      e => { if (live()) mount(quality, h("p.small.muted", `Quality score unavailable: ${e.message}`)); });
    api(`/api/runs/${runId}/ats-audit`).then(a => { if (live()) mount(ats, ...atsCard(a)); },
      e => { if (live()) mount(ats, h("p.small.muted", `ATS audit unavailable: ${e.message}`)); });
    return h("div.stack", quality, ats);
  }

  mount(view,
    stepper(runId, "export"),
    pageHead("Export", [run.company, run.role_title].filter(Boolean).join(" · ") || "Untitled run",
      h("a.btn", { href: `#/run/${runId}/review` }, "Back to review"), undoBtn, redoBtn, go),
    errors,
    h("div.export-grid.collab",
      h("div.stack.preview-col", h("div.card.flat.preview-bar", pvState), pages),
      panel));
  drawHead();
  drawPanel();
  refreshPreview();
}

function refusal(r, useAlt, discard) {
  return h("div.note.warn.stack", { role: "alert", style: { gap: "6px" } },
    h("div", h("strong", "Not applied. "), r.reason),
    r.alternative && [h("div.small", "Closest version that passes. ", r.alternative_note),
      h("div.diff", diffNodes(r.alternative_diff))],
    !r.alternative && r.alternative_note && h("div.small", r.alternative_note),
    h("div.row", r.alternative && h("button.small.primary", { type: "button", onclick: () => useAlt(r.alternative) }, "Use this instead"),
      h("button.small.ghost", { type: "button", onclick: discard }, "Discard my change")));
}

function diffNodes(diff) {
  return diff.map(([kind, text]) => kind === "ins" ? h("ins", text) : kind === "del" ? h("del", text) : text);
}

function sentence(key) {
  const s = key.replace(/_/g, " ");
  return s[0].toUpperCase() + s.slice(1);
}

// ---------- score cards ----------
const PILL = { pass: "ok", warn: "warn", fail: "bad" };

function qualityCard(q) {
  const band = q.score >= 85 ? "ok" : q.score >= 80 ? "warn" : "bad";
  const top = q.deductions.slice(0, 8);
  return [
    h("div.card-head", h("h3", "Resume quality"), h("span.small.muted", "Layer A · same for every job"),
      h("span.spacer"), h("span.pill", { class: band }, `${Math.round(q.score)} / 100 · ${q.band}`)),
    h("ul.score-cats", q.categories.map(c => h("li",
      h("span", c.label), h("span.muted", `${c.points.toFixed(1)} / ${c.max_points.toFixed(1)}`)))),
    top.length > 0 && h("details",
      h("summary.small", `Biggest deductions (${q.deductions.length})`),
      h("ul.checks", top.map(d => h("li",
        h("span.ico", { class: d.severity === "error" ? "bad" : "warn" }, d.point_delta.toFixed(1)),
        h("div", h("div.name", d.reason), d.fix_hint && h("div.detail", d.fix_hint)))))),
    q.notes.length > 0 && h("p.small.muted", q.notes.join(" ")),
  ];
}

function atsCard(a) {
  const head = (pill) => h("div.card-head", h("h3", "ATS parse audit"),
    h("span.small.muted", "Layer C · checks, not a percentage"), h("span.spacer"), pill);
  if (!a.audit) return [head(h("span.pill", "Not run")), h("p.small.muted", a.detail)];
  const reports = a.audit.reports;
  const fmts = Object.keys(reports);
  const texts = [];
  if (reports.pdf) {
    texts.push(["PDF, stream order (what a simple parser reads)", reports.pdf.raw_extracted_text]);
    texts.push(["PDF, visual order", reports.pdf.spatial_extracted_text]);
  }
  if (reports.docx) texts.push([".docx, document order", reports.docx.raw_extracted_text]);
  return [
    head(h("span.pill", { class: PILL[a.audit.overall_status] }, a.audit.overall_status.toUpperCase())),
    ...fmts.map(f => {
      const r = reports[f];
      return h("div.ats-format",
        h("div.row", h("strong", f === "pdf" ? "PDF" : ".docx"), h("span.spacer"),
          h("span.pill", { class: PILL[r.overall_status] }, r.findings.length ? `${r.findings.length} to review` : "Pass")),
        r.findings.length > 0 && h("ul.checks", r.findings.map(x => h("li",
          h("span.ico", { class: x.severity === "fail" ? "bad" : "warn" }, x.severity === "fail" ? "✕" : "!"),
          h("div", h("div.name", x.title), h("div.detail", x.detail), h("div.detail", x.fix_hint))))));
    }),
    reports.docx && h("p.small.muted", "Word decides .docx page breaks when it opens the file, so page fit is checked on the PDF."),
    h("details.rawtext",
      h("summary.small", "Raw extracted text, side by side"),
      h("div.rawtext-grid", texts.map(([label, text]) => h("div",
        h("div.small.muted", label), h("pre", text || "(no text extracted)"))))),
    h("p.small.muted", "Heuristic checks on your own files. No ATS vendor publishes a pass score, so none is shown."),
  ];
}
