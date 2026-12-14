// Batch jobs dashboard with durable queue progress, filters, and exports.
import { api, h, mount, pageHead, toast, withBusy } from "../dom.js";
import { currentToken } from "../app.js";

export async function render(view) {
  const token = currentToken();
  let records = [];
  const list = h("div.stack");
  const errors = h("div");
  const status = h("select", { onchange: () => load() },
    ["", "queued", "running", "needs_paste", "tailored", "reviewed", "exported", "error"].map(value =>
      h("option", { value }, value || "All statuses")));
  const minimum = h("input", { type: "number", min: 0, max: 100, value: 0, onchange: () => load() });
  const sort = h("select", { onchange: () => load() },
    [["score", "Highest score"], ["newest", "Newest"], ["company", "Company"]].map(([value, label]) =>
      h("option", { value }, label)));

  async function load() {
    const data = await api(`/api/jobs?status=${status.value}&minimum_score=${minimum.value || 0}&sort=${sort.value}`);
    if (token !== currentToken()) return;
    records = data;
    draw();
  }

  function pasteForm(record) {
    const text = h("textarea.jd", { required: true, minLength: 40, placeholder: "Paste the complete public job description." });
    const save = h("button.primary", { type: "submit" }, "Paste and tailor");
    const form = h("form.stack", { onsubmit: async event => {
      event.preventDefault();
      const out = await withBusy(save, "Queueing", () => api(`/api/jobs/${record.run_id}/paste`, {
        method: "POST", body: { jd: text.value },
      }), errors);
      if (out) await load();
    } }, h("label", "Job description needed", text), h("div.row", h("p.small.muted", record.error), save));
    return form;
  }

  function draw() {
    mount(list,
      records.length === 0 && h("div.card.empty", h("h2", "No jobs found"), h("p", "Add a pasted description or job URLs to begin.")),
      records.map(record => h("article.card.stack",
        h("div.row",
          h("div", h("h2", `${record.company || "Unknown company"} · ${record.role_title || "Role not extracted"}`),
            h("p.small.muted", `${record.platform}${record.location ? ` · ${record.location}` : ""}`)),
          h("span.spacer"),
          record.score !== null && h("span.pill.accent", `${Math.round(record.score)} / 100`),
          h("span.pill", { class: record.status === "error" || record.status === "needs_paste" ? "warn" : "" }, record.status)),
        h("div.progress", { "aria-label": `${record.progress}% complete` },
          h("div.progress-fill", { style: { width: `${record.progress}%` } })),
        record.flags.length > 0 && h("div.chips", record.flags.map(flag => h("span.chip.miss", flag.message))),
        record.error && record.status !== "needs_paste" && h("div.note.bad", record.error),
        record.url && h("a.small", { href: record.url, target: "_blank", rel: "noopener" }, "Open original posting"),
        record.status === "needs_paste" ? pasteForm(record) : h("div.row",
          record.score !== null && h("a.btn.small", { href: `#/run/${record.run_id}/fit` }, "Match and gaps"),
          ["tailored", "reviewed", "exported"].includes(record.status) && h("a.btn.small", { href: `#/run/${record.run_id}/review` }, "Review"),
          ["tailored", "reviewed"].includes(record.status) && h("button.small.primary", { type: "button", onclick: async event => {
            const out = await withBusy(event.currentTarget, "Exporting", () => api(`/api/jobs/${record.run_id}/export`, {
              method: "POST",
            }), errors);
            if (out) { await load(); toast("PDF and DOCX exported"); }
          } }, "Export"),
          record.status === "exported" && h("a.btn.small.primary", { href: `/api/runs/${record.run_id}/files/pdf` }, "PDF"),
          record.status === "exported" && h("a.btn.small", { href: `/api/runs/${record.run_id}/files/docx` }, "DOCX"),
          ["error", "needs_paste"].includes(record.status) && h("button.small", { type: "button", onclick: async () => {
            await api(`/api/jobs/${record.run_id}/tailor`, { method: "POST" });
            await load();
          } }, "Retry")))));
  }

  mount(view,
    pageHead("Jobs", "Every job keeps its own score, flags, tailored resume, review state, and exports.",
      h("a.btn.primary", { href: "#/new" }, "Add jobs"),
      h("a.btn", { href: "/api/jobs/export.zip" }, "Download exported ZIP"),
      h("button", { type: "button", onclick: () => load() }, "Refresh")),
    h("div.card.row", h("label", "Status", status), h("label", "Minimum score", minimum), h("label", "Sort", sort)),
    errors, list);
  await load();
  const timer = setInterval(() => {
    if (token !== currentToken()) { clearInterval(timer); return; }
    if (records.some(record => ["queued", "running"].includes(record.status))) load();
    else clearInterval(timer);
  }, 3000);
}
