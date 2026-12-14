// Collaborative export: real PDF preview, chat proposals, inline edits, and versions.
import { api, emptyState, h, mount, pageHead, toast, withBusy, wordDiff } from "../dom.js";
import { currentToken, refreshStatus, stepper } from "../app.js";

export async function render(view, runId) {
  const token = currentToken();
  let [data, status, versions] = await Promise.all([
    api(`/api/runs/${runId}`), refreshStatus(), api(`/api/jobs/${runId}/versions`),
  ]);
  if (token !== currentToken()) return;
  let run = data.run, files = data.files, dropped = run.dropped_ids || [];
  let editMap = files.some(f => f.endsWith(".pdf")) ? await api(`/api/runs/${runId}/edit-map`) : [];
  const body = h("div");
  const errors = h("div", { style: { marginBottom: "14px" } });
  const proposalHost = h("div");
  const chatMessages = h("div.stack");

  async function refresh() {
    [data, versions] = await Promise.all([api(`/api/runs/${runId}`), api(`/api/jobs/${runId}/versions`)]);
    run = data.run; files = data.files; dropped = run.dropped_ids || [];
    editMap = files.some(f => f.endsWith(".pdf")) ? await api(`/api/runs/${runId}/edit-map`) : [];
    mount(proposalHost);
    draw();
  }

  // ----- editing on the page -----
  // `editing` is the line open in the on-page editor; `previewing` is a proposal whose
  // rendered page replaces the preview until it is applied or discarded.
  let editing = null, previewing = null;
  const removed = () => new Set([...(run.dropped_ids || []), ...(run.policy_dropped_ids || [])]);

  function closeEditor() {
    editing = null; previewing = null;
    mount(proposalHost);
    draw();
  }

  function lineLabel(point) {
    if (point.kind === "summary") return "Summary";
    if (point.kind === "skill") return point.category;
    const bullet = run.bullets.find(b => b.source_id === point.source_id);
    return bullet && bullet.parent_id.startsWith("edu.") ? "Education detail" : "Bullet";
  }

  async function propose(operations, button, label = "Checking") {
    const proposal = await withBusy(button, label, () => api(`/api/runs/${runId}/operations`, {
      method: "POST", body: operations,
    }), errors);
    if (proposal) { previewing = proposal; draw(); }
    return proposal;
  }

  function autoGrow(area) {
    area.style.height = "auto";
    area.style.height = `${area.scrollHeight + 2}px`;
  }

  function lineEditor(point) {
    const bullet = run.bullets.find(b => b.source_id === point.source_id);
    const text = h("textarea.inline-text", { rows: 2, maxLength: 1000, value: bullet.final_text,
      oninput: e => autoGrow(e.target),
      onkeydown: e => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) check.click(); } });
    const check = h("button.primary.small", { type: "button" }, "Preview change");
    const remove = h("button.small", { type: "button" }, "Remove line");
    const reset = bullet.final_text !== bullet.original_text &&
      h("button.ghost.small", { type: "button", onclick: () => { text.value = bullet.original_text; autoGrow(text); text.focus(); } },
        "Back to master text");
    check.addEventListener("click", () => {
      if (text.value.trim() === bullet.final_text) { text.focus(); return; }
      propose([{ op: "rewrite_bullet", source_id: bullet.source_id, text: text.value }], check);
    });
    remove.addEventListener("click", () => propose([{ op: "remove_bullet", source_id: bullet.source_id }], remove, "Removing"));
    requestAnimationFrame(() => { autoGrow(text); text.focus(); text.setSelectionRange(text.value.length, text.value.length); });
    return [text,
      h("p.small.muted", "Same facts only; numbers, tools and outcomes are checked. ⌘/Ctrl + Enter to preview."),
      h("div.row", check, remove, reset)];
  }

  function skillEditor(point) {
    const category = point.category;
    const skills = run.database_skills.filter(s => s.category === category);
    const chips = skills.map(skill => {
      const box = h("input", { type: "checkbox", value: skill.source_id, checked: run.skill_ids.includes(skill.source_id) });
      return h("label.chip-check", box, skill.name);
    });
    const check = h("button.primary.small", { type: "button" }, "Preview change");
    check.addEventListener("click", () => {
      const selected = chips.map(c => c.querySelector("input")).filter(b => b.checked).map(b => b.value);
      propose([{ op: "set_skill_line", category, skill_ids: selected }], check);
    });
    return [
      skills.length ? h("div.chips", chips) : h("p.small.muted", "No proven skills in this category. Add evidence on the Skills page."),
      h("p.small.muted", "Only skills with evidence in your Skills database can be shown."),
      h("div.row", check)];
  }

  function proposalView(proposal, onDiscard) {
    const apply = h("button.primary.small", { type: "button" }, "Apply");
    apply.addEventListener("click", async () => {
      const out = await withBusy(apply, "Applying", () => api(`/api/proposals/${proposal.token}/apply`, { method: "POST" }), errors);
      if (out) { editing = null; previewing = null; await refresh(); toast(`Applied as version ${out.version}`); }
    });
    const keep = proposal.alternative && proposal.alternative.valid && h("button.small", { type: "button", onclick: onDiscard },
      "Keep current version");
    return [
      h("div.card-head", h("strong", proposal.valid ? "Preview of your change" : "Can't apply this"), h("span.spacer"),
        h("span.pill", { class: proposal.valid ? "ok" : "warn" }, proposal.valid ? "Checks passed" : "Blocked")),
      proposal.message && h("p.small", proposal.message),
      (proposal.diff || []).map(change => h("div.text.small",
        change.after === "" ? h("span.muted", "Removed: ") : change.before === "" ? h("span.muted", "Added back: ") : null,
        Array.isArray(change.after) ? "Skill line updated"
          : wordDiff(String(change.before || change.after), String(change.after || change.before)))),
      (proposal.issues || []).map(issue => h("div.note.bad.small", issue.detail)),
      (proposal.warnings || []).length > 0 && h("details.small",
        h("summary.muted", `${proposal.warnings.length} style note${proposal.warnings.length > 1 ? "s" : ""} (won't block)`),
        proposal.warnings.map(w => h("div.note.warn.small", w.detail))),
      proposal.valid && proposal.pages && h("p.small.muted", "The page on the left shows the result. Nothing changes until you apply."),
      h("div.row", proposal.valid && apply, keep,
        h("button.ghost.small", { type: "button", onclick: onDiscard }, proposal.valid ? "Discard" : "Back"))];
  }

  function popover(point) {
    const below = point.y < 62;
    const style = { left: `${Math.min(point.x, 40)}%` };
    if (below) style.top = `calc(${point.y + point.height}% + 6px)`;
    else style.bottom = `calc(${100 - point.y}% + 6px)`;
    const content = previewing
      ? proposalView(previewing, () => { previewing = null; draw(); })
      : point.kind === "skill" ? skillEditor(point) : lineEditor(point);
    return h("div.line-popover", { style, role: "dialog", "aria-label": `Edit ${lineLabel(point)}`,
      onclick: e => e.stopPropagation() },
      h("div.popover-head", h("span.pill.accent", lineLabel(point)), h("span.spacer"),
        h("button.ghost.small", { type: "button", "aria-label": "Close", onclick: closeEditor }, "✕")),
      content);
  }

  function previewPages() {
    const pageCount = (previewing && previewing.pages) || run.page_count || 1;
    return Array.from({ length: pageCount }, (_, index) => {
      const page = index + 1;
      const src = previewing && previewing.preview
        ? previewing.preview.replace(/\/1\.png$/, `/${page}.png`)
        : `/api/runs/${runId}/preview/${page}.png`;
      const points = editMap.filter(point => point.page === page);
      return h("div.edit-page", { class: previewing ? "is-previewing" : "" },
        previewing && previewing.preview && h("div.preview-banner", "Preview: not applied yet"),
        h("img.preview-page", { src: `${src}?v=${Date.now()}`, alt: `Page ${page} of the PDF`, width: 1224, height: 1584 }),
        !previewing && points.map(point => h("button.edit-hotspot", {
          type: "button",
          class: editing && editing.source_id === point.source_id ? "active" : "",
          title: `Edit ${lineLabel(point)}`,
          style: { left: `${point.x}%`, top: `${point.y}%`, width: `${point.width}%`, height: `${point.height}%` },
          onclick: () => { editing = point; previewing = null; mount(proposalHost); draw(); },
        })),
        editing && editing.page === page && popover(editing));
    });
  }

  function leftOut() {
    const gone = removed();
    const parents = new Set([...(run.project_ids || []), ...(run.education_ids || [])]);
    const items = run.bullets.filter(b => gone.has(b.source_id) && !parents.has(b.source_id));
    if (!items.length) return null;
    return h("div.card.stack",
      h("div.card-head", h("h2", "Left out"), h("span.spacer"), h("span.pill", `${items.length}`)),
      h("p.small.muted", "Cut to fit one page, or removed by you. Add one back and the lowest-value line makes room."),
      h("ul.left-out", items.map(b => {
        const add = h("button.small", { type: "button" }, "Add back");
        add.addEventListener("click", async () => {
          const proposal = await propose([{ op: "restore_bullet", source_id: b.source_id }], add, "Fitting");
          if (proposal) {
            editing = null;
            mount(proposalHost, h("div.card.stack", proposalView(proposal, () => { previewing = null; mount(proposalHost); draw(); })));
            draw();
          }
        });
        return h("li", h("span.small", b.parent_id === "summary" ? "Summary" : b.final_text), add);
      })));
  }

  function showProposal(proposal) {
    previewing = proposal; editing = null;
    mount(proposalHost, h("div.card.stack", proposalView(proposal, () => { previewing = null; mount(proposalHost); draw(); })));
    draw();
  }

  function draw() {
    const hasPdf = files.some(f => f.endsWith(".pdf"));
    const hasDocx = files.some(f => f.endsWith(".docx"));
    if (!hasDocx) {
      mount(body, emptyState("Ready to export",
        "Build the real DOCX and one-page PDF, then edit through chat or directly in the preview.",
        h("button.primary", { type: "button", onclick: doExport }, "Export")));
      return;
    }
    const versionSelect = h("select", versions.map(version => h("option", { value: version.version },
      `v${version.version}${version.name ? ` · ${version.name}` : ""}`)));
    mount(body, h("div.export-grid",
      h("div", { onclick: e => { if (editing && !e.target.closest(".line-popover, .edit-hotspot")) closeEditor(); } },
        hasPdf && h("p.edit-hint.small.muted", previewing ? "Showing the proposed page."
          : "Click any line on the page to edit or remove it."),
        hasPdf ? previewPages() : h("div.card.empty", h("h2", "No PDF preview"))),
      h("div.stack",
        h("div.card.stack",
          h("div.card-head", h("h2", "Document"), h("span.spacer"),
            h("span.pill.ok", `${run.page_count || 1} page`),
          ),
          h("div.row",
            h("button.small", { type: "button", onclick: e => step(e.currentTarget, "undo") }, "Undo"),
            h("button.small", { type: "button", onclick: e => step(e.currentTarget, "redo") }, "Redo"),
            h("button.small", { type: "button", onclick: async () => {
              const name = prompt("Snapshot name");
              if (name) { await api(`/api/jobs/${runId}/versions`, { method: "POST", body: { name } }); await refresh(); }
            } }, "Named snapshot")),
          h("div.row",
            hasDocx && h("a.btn.primary", { href: `/api/runs/${runId}/files/docx` }, ".docx"),
            hasPdf && h("a.btn.primary", { href: `/api/runs/${runId}/files/pdf` }, ".pdf"),
            h("button", { type: "button", onclick: doExport }, "Export again")),
          dropped.length > 0 && h("p.small.muted", `${dropped.length} low-relevance items were left out to fit one page. See "Left out" below.`)),
        h("div.card.stack",
          h("h2", "Ask for a change"),
          chatMessages,
          h("form.stack", { onsubmit: async event => {
            event.preventDefault();
            const input = event.target.elements.message;
            const send = event.target.querySelector("button");
            const out = await withBusy(send, "Thinking", () => api(`/api/runs/${runId}/chat`, {
              method: "POST", body: { message: input.value },
            }), errors);
            if (out) {
              input.value = "";
              mount(chatMessages, h("p.small.muted", out.message));
              showProposal(out);
            }
          } },
            h("textarea", { name: "message", required: true, rows: 3,
              placeholder: "Swap a bullet, tighten wording, or move a skill." }),
            h("button.primary", { type: "submit" }, "Propose change"))),
        proposalHost,
        leftOut(),
        h("div.card.stack",
          h("h2", "Version history"),
          h("div.row", versionSelect,
            h("button.small", { type: "button", onclick: async () => {
              const version = versionSelect.value;
              await api(`/api/jobs/${runId}/versions/${version}/export`, { method: "POST" });
              toast(`Version ${version} exported`);
            } }, "Export version")),
          h("div.row",
            h("a.small", { href: `/api/jobs/${runId}/versions/${versionSelect.value}/files/pdf`, target: "_blank" }, "Version PDF"),
            h("a.small", { href: `/api/jobs/${runId}/versions/${versionSelect.value}/files/docx`, target: "_blank" }, "Version DOCX"))))));
  }

  async function step(button, which) {
    const out = await withBusy(button, which === "undo" ? "Undoing" : "Redoing",
      () => api(`/api/jobs/${runId}/${which}`, { method: "POST" }), errors);
    if (out) { editing = null; previewing = null; await refresh(); toast(which === "undo" ? "Undone" : "Redone"); }
  }

  document.addEventListener("keydown", function onKey(e) {
    if (token !== currentToken()) { document.removeEventListener("keydown", onKey); return; }
    if (e.key === "Escape" && (editing || previewing)) closeEditor();
  });

  async function doExport(event) {
    const button = event?.currentTarget || event;
    const out = await withBusy(button, "Rendering and validating", () => api(`/api/runs/${runId}/export`, { method: "POST" }), errors);
    if (out) await refresh();
  }

  mount(view,
    stepper(runId, "export"),
    pageHead("Export and edit", [run.company, run.role_title].filter(Boolean).join(" · ") || "Untitled run",
      h("a.btn", { href: `#/run/${runId}/review` }, "Back to review"),
      h("button.primary", { type: "button", onclick: doExport }, files.length ? "Export again" : "Export")),
    errors, body);
  draw();
}
