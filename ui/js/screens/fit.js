// Fit: score ring, matched and missing keywords, skills placed from your Skills page,
// and gaps. Nothing is approved here: a skill reaches the resume only from your master
// skills lines or as a proven skill on the Skills page.
import { api, h, mount, pageHead, toast, withBusy } from "../dom.js";
import { currentToken, stepper } from "../app.js";
import { fitClass } from "./history.js";

export async function render(view, runId) {
  const token = currentToken();
  let run;
  try {
    // Place again first, so skills added or proven since the last visit count.
    run = await api(`/api/runs/${runId}/placement`, { method: "POST" });
  } catch (e) {
    toast(e.message, "bad");
    run = (await api(`/api/runs/${runId}`)).run;
  }
  if (token !== currentToken()) return;
  const rewritten = run.audit_report.checks.some(c => c.check === "rewrite_ids_match");
  const back = encodeURIComponent(runId);

  const asked = run.placed_skills.filter(p => p.suggested_by !== "fill");
  const filler = run.placed_skills.filter(p => p.suggested_by === "fill");
  const placedRow = p => h("div.decision.approved",
    h("div",
      h("div.row", { style: { gap: "8px" } }, h("span.term", p.name), h("span.pill", p.category),
        p.term && p.term.toLowerCase() !== p.name.toLowerCase() && h("span.small.muted", `for "${p.term}"`)),
      h("p.small.muted.why", p.reason)));
  const placedCard = h("div.card",
    h("div.card-head", h("h2", "Placed from your Skills page"), h("span.spacer"),
      h("span.small.muted", `${asked.length} for this job` + (filler.length ? `, ${filler.length} page filler` : ""))),
    h("p.note", { style: { marginBottom: "14px" } },
      "Proven skills the job asks for go on the matching skills line automatically, with no duplicates. Skills already on your master lines are not listed here."),
    h("div.review-list",
      asked.length ? asked.map(placedRow) : h("p.muted", "None needed: your master skills lines already cover every proven skill this job asks for."),
      filler.length > 0 && h("h3", { style: { marginTop: "14px" } }, "Page filler, used only if page 2 is short"),
      filler.map(placedRow)));

  // The usual reason is said once in the note; only an unproven Skills-page entry gets its own.
  const gapRow = g => h("div.decision.gap",
    h("div",
      h("div.row", { style: { gap: "8px" } }, h("span.term", g.term), h("span.pill", g.kind)),
      g.skill_id != null && h("p.small.muted.why", g.reason)),
    g.kind === "certification"
      ? h("span.small.muted", "Add it to your master resume once you hold it")
      : h("a.btn.small", { href: g.skill_id != null
          ? `#/skills?edit=${g.skill_id}&run=${back}`
          : `#/skills?add=${encodeURIComponent(g.term)}&run=${back}` },
        g.skill_id != null ? "Prove it" : "Add to my skills"));
  const jdGaps = run.gaps.filter(g => g.suggested_by === "jd");
  const indGaps = run.gaps.filter(g => g.suggested_by === "industry");
  const gapsCard = h("div.card",
    h("div.card-head", h("h2", "Gaps"), h("span.spacer"), h("span.small.muted", `${run.gaps.length} left out`)),
    h("p.note", { style: { marginBottom: "14px" } },
      "Not on your resume or your Skills page, so these stay off your resume. Add one to your skills only if you can back it up in an interview; once it is proven, it is placed automatically."),
    h("div.review-list",
      !run.gaps.length && h("p.muted", "No gaps. Every requirement is backed by your resume or your Skills page."),
      jdGaps.length > 0 && h("h3", { style: { marginTop: "4px" } }, "Named in the job description"),
      jdGaps.map(gapRow),
      indGaps.length > 0 && h("h3", { style: { marginTop: "14px" } }, `Common in ${run.industry || "this industry"}`),
      indGaps.map(gapRow)));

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
      "How well your resume covers this job, which skills were placed, and what is missing."),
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
      placedCard,
      gapsCard,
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
