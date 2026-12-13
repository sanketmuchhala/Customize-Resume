// Jobs: every job you are applying to, from links or pasted postings. The background
// queue reads links, scores each job, and (when asked) tailors and exports it.
// Sort, filter, act on one job or many, and download every resume as one zip.
import { api, emptyState, fmtDate, h, mount, pageHead, toast, withBusy } from "../dom.js";
import { currentToken } from "../app.js";
import { fitClass } from "./history.js";

const STATUS = {
  queued: ["", "Queued"], fetching: ["accent", "Reading link"], analyzing: ["accent", "Scoring"],
  tailoring: ["accent", "Tailoring"], ready: ["", "Ready"], done: ["ok", "Exported"],
  needs_paste: ["warn", "Needs paste"], error: ["bad", "Error"],
};
const ACTIVE = new Set(["queued", "fetching", "analyzing", "tailoring"]);
const FILTERS = [["", "All statuses"], ["working", "Working"], ["ready", "Ready"], ["done", "Exported"],
  ["needs_paste", "Needs paste"], ["error", "Error"]];
const SORTS = [["new", "Newest first"], ["score", "Best match first"], ["company", "Company A to Z"]];
const PREFS = "jobsView";

export async function render(view) {
  const token = currentToken();
  let data = await api("/api/jobs");
  if (token !== currentToken()) return;
  const prefs = JSON.parse(sessionStorage.getItem(PREFS) || "{}");
  let q = "", status = prefs.status || "", sort = prefs.sort || "new";
  const picked = new Set();

  if (!data.jobs.length) {
    mount(view, pageHead("Jobs"),
      emptyState("No jobs yet", "Paste job links (one per line) and each one is read, scored and kept here with its own resume and history.",
        h("a.btn.primary", { href: "#/new?links" }, "Add job links")));
    return;
  }

  const save = () => sessionStorage.setItem(PREFS, JSON.stringify({ status, sort }));
  const search = h("input", { type: "search", placeholder: "Search company or title", "aria-label": "Search jobs",
    oninput: e => { q = e.target.value; draw(); } });
  const statusSel = h("select", { "aria-label": "Status", onchange: e => { status = e.target.value; save(); draw(); } },
    FILTERS.map(([v, l]) => h("option", { value: v, selected: v === status }, l)));
  const sortSel = h("select", { "aria-label": "Sort", onchange: e => { sort = e.target.value; save(); draw(); } },
    SORTS.map(([v, l]) => h("option", { value: v, selected: v === sort }, l)));
  const count = h("span.small.muted");
  const progress = h("div");
  const tbody = h("tbody");
  const all = h("input", { type: "checkbox", "aria-label": "Select all shown jobs" });
  const tailorSel = h("button.small", { type: "button" }, "Tailor selected");
  const zipSel = h("a.btn.small", { href: "#" }, "Download selected");
  const zipAll = h("a.btn", { href: "/api/jobs/download.zip?kind=pdf", download: "" }, "Download all PDFs");

  function shown() {
    const key = q.trim().toLowerCase();
    let rows = data.jobs.filter(j =>
      (!key || `${j.company} ${j.title} ${j.url}`.toLowerCase().includes(key)) &&
      (!status || (status === "working" ? ACTIVE.has(j.status) : j.status === status)));
    const by = {
      new: (a, b) => b.id - a.id,
      score: (a, b) => (b.score ?? -1) - (a.score ?? -1),
      company: (a, b) => (a.company || "~").localeCompare(b.company || "~"),
    }[sort];
    return rows.sort(by);
  }

  function drawProgress() {
    const total = data.jobs.length, active = data.jobs.filter(j => ACTIVE.has(j.status));
    if (!active.length) { mount(progress); return; }
    const now = active.find(j => j.status !== "queued");
    const doneShare = 1 - active.length / Math.max(1, total);
    mount(progress, h("div.card.flat.job-progress", { role: "status", "aria-live": "polite" },
      h("div.row", h("strong", `${active.length} job${active.length === 1 ? "" : "s"} in the queue`),
        h("span.small.muted", now ? `Now: ${now.stage || STATUS[now.status][1]} for ${now.company || now.url || "a job"}` : "Starting"),
        h("span.spacer"), h("span.small.muted", "One at a time; the free model can take a few minutes per job.")),
      h("div.qbar", { role: "progressbar", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(Math.round(doneShare * 100)),
        "aria-label": "Jobs finished" }, h("div.qbar-fill", { style: { width: `${Math.round(doneShare * 100)}%` } }))));
  }

  function flagCell(j) {
    if (j.score == null) return h("span.muted", "–");
    const fail = j.flags.filter(f => f.status === "fail"), check = j.flags.filter(f => f.status === "check");
    if (!fail.length && !check.length) return j.flags.length ? h("span.small.muted", "All met") : h("span.small.muted", "None");
    return h("span.row", { style: { gap: "4px" } },
      fail.length > 0 && h("span.pill.bad", { title: fail.map(f => f.label).join(", ") }, h("span", { "aria-hidden": "true" }, "✕ "), `${fail.length} not met`),
      check.length > 0 && h("span.pill", { title: check.map(f => f.label).join(", ") }, h("span", { "aria-hidden": "true" }, "? "), `${check.length} to check`));
  }

  function actions(j) {
    const out = [];
    if (j.status === "needs_paste" || (j.status === "error" && !j.run_id)) {
      out.push(h("button.small.accent", { type: "button", onclick: () => pasteDialog(j, refresh) }, "Paste posting"));
    }
    if (j.status === "error") {
      out.push(h("button.small", { type: "button", onclick: e => act(e.target, `/api/jobs/${j.id}/retry`) }, "Retry"));
    }
    if (j.status === "ready") {
      out.push(h("button.small", { type: "button", onclick: e => act(e.target, "/api/jobs/tailor", { ids: [j.id] }) }, "Tailor"));
    }
    if (j.run_id) out.push(h("a.btn.small.ghost", { href: `#/run/${j.run_id}/${j.status === "done" ? "export" : "fit"}` }, "Open"));
    if (j.status === "done") out.push(h("a.btn.small.ghost", { href: `/api/runs/${j.run_id}/files/pdf` }, "PDF"));
    if (!ACTIVE.has(j.status) || j.status === "queued") {
      out.push(h("button.ghost.small.danger", { type: "button", "aria-label": `Delete ${j.company || "job"}`,
        onclick: async () => {
          if (!confirm(`Delete ${j.company || "this job"}${j.run_id ? " and its tailored resume" : ""}?`)) return;
          await api(`/api/jobs/${j.id}`, { method: "DELETE" }).then(() => refresh(), e => toast(e.message, "bad"));
        } }, "Delete"));
    }
    return h("div.row.job-actions", out);
  }

  async function act(button, path, body) {
    const out = await withBusy(button, "", () => api(path, { method: "POST", body }));
    if (out) refresh();
  }

  function draw() {
    const rows = shown();
    count.textContent = `${rows.length} of ${data.jobs.length} jobs`;
    for (const id of [...picked]) if (!data.jobs.some(j => j.id === id)) picked.delete(id);
    all.checked = rows.length > 0 && rows.every(j => picked.has(j.id));
    const ids = [...picked];
    tailorSel.disabled = !ids.length;
    tailorSel.textContent = ids.length ? `Tailor ${ids.length} selected` : "Tailor selected";
    zipSel.href = ids.length ? `/api/jobs/download.zip?kind=pdf&ids=${ids.join(",")}` : "#";
    zipSel.classList.toggle("disabled", !ids.length);
    zipSel.setAttribute("aria-disabled", String(!ids.length));
    mount(tbody, rows.length ? rows.map(j => {
      const [cls, label] = STATUS[j.status] || ["", j.status];
      const name = j.company || j.title ? [j.company || h("span.muted", "Unknown company"), j.title && h("div.small.muted", j.title)]
        : h("span.muted.small.url", j.url || "Pasted posting");
      return h("tr",
        h("td", h("input", { type: "checkbox", checked: picked.has(j.id), "aria-label": `Select ${j.company || "job"}`,
          onchange: e => { e.target.checked ? picked.add(j.id) : picked.delete(j.id); draw(); } })),
        h("td", j.run_id ? h("a", { href: `#/run/${j.run_id}/fit` }, name) : name,
          j.url && (j.company || j.title) && h("div.small", h("a.muted.url", { href: j.url, target: "_blank", rel: "noopener noreferrer" }, hostOf(j.url)))),
        h("td", j.score != null
          ? h("span.fit-cell", { class: fitClass(j.score), title: `Match ${Math.round(j.score)} of 100` },
            h("strong", Math.round(j.score)),
            h("span.fit-bar", { "aria-hidden": "true" }, h("span", { style: { width: `${Math.max(0, Math.min(100, j.score))}%` } })))
          : h("span.muted", "–"),
          j.verdict && h("div.small.muted", j.verdict)),
        h("td", flagCell(j)),
        h("td", h("span.pill", { class: cls }, ACTIVE.has(j.status) && j.status !== "queued" ? h("span.dot-spin", { "aria-hidden": "true" }) : null, label),
          (j.stage && ACTIVE.has(j.status)) && h("div.small.muted", j.stage),
          j.error && h("div.small.job-error", j.error)),
        h("td.small.muted.col-date", fmtDate(j.created_at)),
        h("td", actions(j)));
    }) : h("tr", h("td", { colSpan: 7 }, h("p.muted", "No job matches."))));
    drawProgress();
  }

  all.addEventListener("change", () => {
    for (const j of shown()) all.checked ? picked.add(j.id) : picked.delete(j.id);
    draw();
  });
  tailorSel.addEventListener("click", async () => {
    const out = await withBusy(tailorSel, "Queuing", () => api("/api/jobs/tailor", { method: "POST", body: { ids: [...picked] } }));
    if (out) {
      toast(out.queued.length ? `${out.queued.length} queued to tailor and export` : "Nothing to tailor: pick jobs that are ready or exported");
      picked.clear();
      refresh();
    }
  });
  zipSel.addEventListener("click", e => { if (!picked.size) e.preventDefault(); });

  let timer = null;
  async function refresh() {
    try {
      data = await api("/api/jobs");
    } catch (e) {
      toast(e.message, "bad");
      return;
    }
    if (token !== currentToken()) return;
    draw();
    schedule();
  }
  function schedule() {
    clearTimeout(timer);
    if (data.active && token === currentToken()) timer = setTimeout(() => { if (token === currentToken()) refresh(); }, 2500);
  }

  mount(view,
    pageHead("Jobs", "Each job keeps its own score, tailored resume and history. Links are read and scored in the background, one at a time.",
      h("a.btn", { href: "#/new?links" }, "Add job links"), zipAll),
    progress,
    h("div.card.flat.toolbar.jobs-toolbar", h("div.row", search, statusSel, sortSel, h("span.spacer"), count, tailorSel, zipSel)),
    h("div.card.flat", { style: { padding: 0, overflowX: "auto" } },
      h("table.runs.jobs",
        h("thead", h("tr", h("th", { scope: "col" }, all),
          ["Job", "Match", "Hard requirements", "Status", "Added", ""].map(t => h("th", { scope: "col", class: t === "Added" ? "col-date" : null }, t)))),
        tbody)));
  draw();
  schedule();
}

function hostOf(url) {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; }
}

function pasteDialog(job, done) {
  const company = h("input", { type: "text", value: job.company || "", maxLength: 120 });
  const role = h("input", { type: "text", value: job.title || "", maxLength: 120 });
  const jd = h("textarea.jd", { rows: 12, required: true, minLength: 40, maxLength: 60000, placeholder: "Paste the whole posting here." });
  const save = h("button.primary", { type: "submit" }, "Score it");
  const dlg = h("dialog.skill-dialog",
    h("form", { method: "dialog", onsubmit: async e => {
      e.preventDefault();
      const out = await withBusy(save, "Queuing", () => api(`/api/jobs/${job.id}/paste`, { method: "POST",
        body: { jd: jd.value, company: company.value, role_title: role.value } }));
      if (out) { dlg.close(); toast("Queued"); done(); }
    } },
      h("div.dlg-head", h("h2", "Paste the posting")),
      h("div.dlg-body",
        job.error && h("p.small.muted", job.error),
        job.url && h("p.small", h("a", { href: job.url, target: "_blank", rel: "noopener noreferrer" }, "Open the link"), " and copy the posting text."),
        h("div.fields", h("label", "Company", company), h("label", "Role title", role)),
        h("label", "Job description", jd)),
      h("div.dlg-foot", h("button", { type: "button", onclick: () => dlg.close() }, "Cancel"), save)));
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
  jd.focus();
}
