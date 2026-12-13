// Fit: score, automatic placements, and gaps that can open the Skills form.
import { api, h, mount, pageHead, withBusy } from "../dom.js";
import { currentToken, stepper } from "../app.js";
import { fitClass } from "./history.js";

export async function render(view, runId) {
  const token = currentToken();
  const data = await api(`/api/runs/${runId}`);
  if (token !== currentToken()) return;
  const run = data.run;
  const rewritten = run.audit_report.checks.some(c => c.check === "rewrite_ids_match");
  const errors = h("div");
  const cont = h("button.primary", { type: "button" }, rewritten ? "Rewrite again" : "Continue to rewrite");
  cont.addEventListener("click", async () => {
    const edited = run.bullets.filter(b => b.status === "edited").length;
    if (edited && !confirm(`Rewriting replaces your ${edited} hand-edited bullet${edited === 1 ? "" : "s"}. Continue?`)) return;
    const out = await withBusy(cont, "Rewriting bullets (this can take a minute)",
      () => api(`/api/runs/${runId}/rewrite`, { method: "POST" }), errors);
    if (out) location.hash = `#/run/${runId}/review`;
  });

  const req = run.requirements;
  mount(view,
    stepper(runId, "fit"),
    pageHead([run.company || "No company", run.role_title && h("span.muted", { style: { fontWeight: 400 } }, ` · ${run.role_title}`)],
      "Review the match, automatic skill placements, and skills that are not backed by your database."),
    h("div.stack",
      h("div.card.fit-top",
        ring(run.fit.score),
        h("div.stack",
          h("div.row",
            h("span.pill", { class: fitClass(run.fit.score) }, `${Math.round(run.fit.coverage * 100)}% of terms covered`),
            req.seniority !== "unknown" && h("span.pill", `Seniority: ${req.seniority}`),
            run.industry && h("span.pill", `Industry: ${run.industry}`)),
          h("div", h("h3", { style: { marginBottom: "8px" } }, `Matched (${run.fit.matched.length})`),
            h("div.chips", run.fit.matched.length ? run.fit.matched.map(t => h("span.chip.hit", t)) : h("span.muted.small", "None"))),
          h("div", h("h3", { style: { marginBottom: "8px" } }, `Missing (${run.fit.missing.length})`),
            h("div.chips", run.fit.missing.length ? run.fit.missing.map(t => h("span.chip.miss", t)) : h("span.muted.small", "None"))))),
      h("div.card",
        h("div.card-head", h("h2", "Automatic skill placements"), h("span.pill.ok", run.skill_placements.length)),
        run.skill_placements.length ? h("ul.checks", run.skill_placements.map(p => h("li",
          h("span.ico.ok", { "aria-label": "Placed" }, "✓"),
          h("div", h("div.name", `${p.term} → ${p.category}`), h("div.detail", p.reason))))) :
          h("p.muted", "No eligible database skills matched this job description.")),
      h("div.card",
        h("div.card-head", h("h2", "Gaps"), h("span.pill.warn", run.gaps.length)),
        h("p.note", "Unknown or unproven items stay off the resume automatically. Adding a skill opens the form; nothing is added until you save it."),
        run.gaps.length ? h("div.review-list", run.gaps.map(gap => h("div.decision",
          h("div",
            h("div.row", h("span.term", gap.term), h("span.pill", gap.kind)),
            h("p.small.muted.why", gap.reason)),
          h("button.small", { type: "button", onclick: () => {
            sessionStorage.setItem("skillDraft", JSON.stringify({
              name: gap.term, canonical_name: gap.term, aliases: [], category: "Skills",
              proficiency: null, first_used: null, last_used: null, notes: "", evidence: [],
            }));
            location.hash = "#/skills";
          } }, "Add to my skills")))) : h("p.muted", "No gaps.")),
      errors,
      h("div.row", h("a.btn", { href: "#/new" }, "Back"), h("span.spacer"),
        rewritten && h("a.btn", { href: `#/run/${runId}/review` }, "Go to review"), cont)));
}

function ring(score) {
  const r = 78, c = 2 * Math.PI * r, pct = Math.max(0, Math.min(100, score)) / 100;
  return h("div.ring", { role: "img", "aria-label": `Fit score ${Math.round(score)} out of 100` },
    svg(`<svg width="180" height="180" viewBox="0 0 180 180" aria-hidden="true">
      <circle cx="90" cy="90" r="${r}" fill="none" stroke="var(--surface-2)" stroke-width="12"/>
      <circle cx="90" cy="90" r="${r}" fill="none" stroke="var(--accent)" stroke-width="12" stroke-linecap="round"
        stroke-dasharray="${c * pct} ${c}"/></svg>`),
    h("div.value", h("div", h("strong", Math.round(score)), h("span", "Fit score"))));
}

function svg(markup) {
  const t = document.createElement("template");
  t.innerHTML = markup.trim();
  return t.content.firstChild;
}
