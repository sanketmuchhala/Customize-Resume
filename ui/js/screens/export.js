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

  function bulletEditor(bullet) {
    const text = h("textarea", { rows: 5, maxLength: 1000, value: bullet.final_text });
    const save = h("button.primary", { type: "button" }, "Review edit");
    const host = h("div.card.stack",
      h("h3", `Edit ${bullet.source_id}`), text,
      h("p.small.muted", "Facts, writing rules, measured line width, bullet budgets, and one-page rendering are checked before anything applies."),
      h("div.row", save));
    save.addEventListener("click", async () => {
      const proposal = await withBusy(save, "Validating", () => api(`/api/runs/${runId}/operations`, {
        method: "POST", body: [{ op: "rewrite_bullet", source_id: bullet.source_id, text: text.value }],
      }), errors);
      if (proposal) showProposal(proposal);
    });
    mount(proposalHost, host);
  }

  function skillEditor(category) {
    const skills = run.database_skills.filter(s => s.category === category);
    const boxes = skills.map(skill => h("input", { type: "checkbox", value: skill.source_id,
      checked: run.skill_ids.includes(skill.source_id), id: `skill-${skill.source_id}` }));
    const save = h("button.primary", { type: "button" }, "Review skill line");
    save.addEventListener("click", async () => {
      const selected = boxes.filter(box => box.checked).map(box => box.value);
      const proposal = await withBusy(save, "Validating", () => api(`/api/runs/${runId}/operations`, {
        method: "POST", body: [{ op: "set_skill_line", category, skill_ids: selected }],
      }), errors);
      if (proposal) showProposal(proposal);
    });
    mount(proposalHost, h("div.card.stack", h("h3", `Edit ${category}`),
      skills.map((skill, index) => h("label.check-row", boxes[index], skill.name)),
      h("div.row", save)));
  }

  function showProposal(proposal) {
    const apply = h("button.primary", { type: "button" }, "Apply");
    apply.addEventListener("click", async () => {
      const out = await withBusy(apply, "Applying", () => api(`/api/proposals/${proposal.token}/apply`, { method: "POST" }), errors);
      if (out) { await refresh(); toast(`Version ${out.version} applied`); }
    });
    mount(proposalHost, h("div.card.stack",
      h("div.card-head", h("h2", proposal.valid ? "Review proposed changes" : "Edit blocked"), h("span.spacer"),
        h("span.pill", { class: proposal.valid ? "ok" : "warn" }, proposal.valid ? "All checks passed" : "Validation failed")),
      proposal.message && h("p", proposal.message),
      proposal.diff.map(change => h("div",
        h("div.side-label", change.operation),
        h("div.text", wordDiff(String(change.before), String(change.after))))),
      proposal.issues.map(issue => h("div.note.warn", h("strong", issue.check), `: ${issue.detail}`)),
      proposal.preview && h("img.preview-page", { src: `${proposal.preview}?v=${Date.now()}`, alt: "Proposed PDF preview" }),
      h("div.row", proposal.valid && apply,
        proposal.alternative && proposal.alternative.valid && h("button", { type: "button", onclick: async () => {
          const out = await api(`/api/proposals/${proposal.alternative.token}/apply`, { method: "POST" });
          if (out) await refresh();
        } }, proposal.alternative.label),
        h("button.ghost", { type: "button", onclick: () => mount(proposalHost) }, "Dismiss"))));
  }

  function previewPages() {
    const pageCount = run.page_count || 1;
    return Array.from({ length: pageCount }, (_, index) => {
      const page = index + 1;
      return h("div.edit-page",
        h("img.preview-page", { src: `/api/runs/${runId}/preview/${page}.png?v=${Date.now()}`,
          alt: `Page ${page} of the exported PDF`, width: 1224, height: 1584 }),
        editMap.filter(point => point.page === page).map(point => h("button.edit-hotspot", {
          type: "button",
          title: point.kind === "bullet" ? `Edit ${point.source_id}` : `Edit ${point.category}`,
          style: { left: `${point.x}%`, top: `${point.y}%`, width: `${point.width}%`, height: `${point.height}%` },
          onclick: () => point.kind === "bullet"
            ? bulletEditor(run.bullets.find(b => b.source_id === point.source_id))
            : skillEditor(point.category),
        })));
    });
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
      h("div", hasPdf ? previewPages() : h("div.card.empty", h("h2", "No PDF preview"))),
      h("div.stack",
        h("div.card.stack",
          h("div.card-head", h("h2", "Document"), h("span.spacer"),
            h("span.pill.ok", `${run.page_count || 1} page`),
          ),
          h("div.row",
            h("button.small", { type: "button", onclick: async () => { await api(`/api/jobs/${runId}/undo`, { method: "POST" }); await refresh(); } }, "Undo"),
            h("button.small", { type: "button", onclick: async () => { await api(`/api/jobs/${runId}/redo`, { method: "POST" }); await refresh(); } }, "Redo"),
            h("button.small", { type: "button", onclick: async () => {
              const name = prompt("Snapshot name");
              if (name) { await api(`/api/jobs/${runId}/versions`, { method: "POST", body: { name } }); await refresh(); }
            } }, "Named snapshot")),
          h("div.row",
            hasDocx && h("a.btn.primary", { href: `/api/runs/${runId}/files/docx` }, ".docx"),
            hasPdf && h("a.btn.primary", { href: `/api/runs/${runId}/files/pdf` }, ".pdf"),
            h("button", { type: "button", onclick: doExport }, "Export again")),
          dropped.length > 0 && h("p.small.muted", `${dropped.length} low-relevance lines were left out to fit one page.`)),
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
