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
      "How well you match this job, what it strictly requires, which skills were placed, and what is missing."),
    h("div.stack",
      matchCard(run),
      flagsCard(run, () => render(view, runId)),
      notesCard(run),
      placedCard,
      gapsCard,
      errors,
      h("div.row", h("a.btn", { href: "#/new" }, "Back"), h("span.spacer"),
        rewritten && h("a.btn", { href: `#/run/${runId}/review` }, "Go to review"), cont)));
}

// ----- match score -----
const FLAG = { ok: ["ok", "✓", "Met"], warn: ["warn", "!", "Close"], fail: ["bad", "✕", "Not met"], check: ["", "?", "Check"] };

function matchCard(run) {
  const m = run.match, req = run.requirements;
  const score = m ? m.score : run.fit.score;
  const terms = h("details.terms",
    h("summary", `All job terms: ${run.fit.matched.length} on your master, ${run.fit.missing.length} not`),
    h("div.stack", { style: { marginTop: "10px" } },
      h("div.chips", run.fit.matched.map(t => h("span.chip.hit", t))),
      h("div.chips", run.fit.missing.map(t => h("span.chip.miss", t)))));
  return h("div.card.fit-top",
    ring(score, m ? "Match" : "Fit score"),
    h("div.stack",
      m && h("div", h("h2.verdict", { class: verdictClass(m.verdict) }, m.verdict), h("p.muted", m.reason)),
      h("div.row",
        h("span.pill", `${Math.round(run.fit.coverage * 100)}% of terms on your master`),
        m && h("span.pill", `${m.years} years of experience`),
        req.seniority !== "unknown" && h("span.pill", `Seniority: ${req.seniority}`),
        run.industry && h("span.pill", `Industry: ${run.industry}`)),
      m && breakdown(m),
      terms));
}

// A failed deal-breaker (clearance, citizenship, work setup) makes the verdict "Long shot"
// even with a high score, so colour follows the verdict, not the number.
function verdictClass(v) {
  return /strong|good/i.test(v) ? "ok" : /long/i.test(v) ? "warn" : "accent";
}

// One bar per part of the score: length is the part's score (0 to 100), the text
// says its weight and the points it adds. One series, so no legend.
function breakdown(m) {
  return h("div.breakdown", { role: "table", "aria-label": "Score breakdown" },
    m.parts.map(p => {
      const pts = p.score * p.weight * 100;
      const tip = `${p.label}: ${Math.round(p.score * 100)} of 100, weight ${Math.round(p.weight * 100)}%, adds ${pts.toFixed(1)} points. ${p.detail}.`;
      return h("div.bd-row", { role: "row", title: tip },
        h("span.bd-label", { role: "rowheader" }, p.label, h("span.muted", ` · ${Math.round(p.weight * 100)}%`)),
        h("span.bd-track", { role: "cell", "aria-label": tip },
          h("span.bd-fill", { style: { width: `${Math.max(0, Math.min(100, p.score * 100))}%` } })),
        h("span.bd-value", { role: "cell" }, Math.round(p.score * 100)),
        h("span.bd-detail.small.muted", { role: "cell" }, `${p.detail}; +${pts.toFixed(1)} points`));
    }));
}

function flagsCard(run, rerender) {
  const flags = run.match ? run.match.flags : [];
  return h("div.card",
    h("div.card-head", h("h2", "Hard requirements"), h("span.spacer"),
      h("button.ghost.small", { type: "button", onclick: () => detailsDialog(rerender) }, "Your details")),
    h("p.note", { style: { marginBottom: "12px" } },
      "Shown apart from the score. A requirement you do not meet makes this a long shot whatever the score."),
    flags.length
      ? h("div.review-list", flags.map(f => {
        const [cls, icon, word] = FLAG[f.status];
        return h("div.decision.gap.flag", { class: f.status },
          h("div.row", { style: { gap: "10px" } },
            h("span.pill", { class: cls }, h("span", { "aria-hidden": "true" }, `${icon} `), word),
            h("strong", f.label), h("span.small.muted", f.detail)));
      }))
      : h("p.muted", "The job description states no clearance, citizenship, work setup, years or degree requirement."));
}

function notesCard(run) {
  const m = run.match;
  if (!m) return null;
  const list = (items, empty) => items.length
    ? h("ol.term-notes", items.map(n => h("li",
      h("div.row", { style: { gap: "8px" } }, h("strong", n.term), h("span.pill", n.kind),
        !n.required && h("span.pill", "preferred")),
      h("div.small.muted", n.note))))
    : h("p.muted", empty);
  return h("div.grid-2",
    h("div.card", h("h2", "Top strengths"), list(m.strengths, "Nothing the job asks for is shown on your resume yet.")),
    h("div.card", h("h2", "Top gaps"), list(m.gaps, "No gaps: your resume shows every term the job asks for.")));
}

async function detailsDialog(rerender) {
  const p = await api("/api/profile");
  const clearance = h("select",
    [["", "Not set"], ["none", "None"], ["Public Trust", "Public Trust"], ["Secret", "Secret"],
      ["Top Secret", "Top Secret"], ["TS/SCI", "TS/SCI"]].map(([v, l]) => h("option", {
      value: v, selected: v === (p.has_no_clearance ? "none" : (p.clearance || "")) }, l)));
  const citizen = h("select", [["", "Not set"], ["yes", "Yes"], ["no", "No"]].map(([v, l]) => h("option", {
    value: v, selected: v === (p.us_citizen == null ? "" : p.us_citizen ? "yes" : "no") }, l)));
  const setups = ["onsite", "hybrid", "remote"].map(s => h("label.check-row",
    h("input", { type: "checkbox", value: s, checked: p.work_setups.includes(s) }), s));
  const places = h("input", { type: "text", value: p.locations.join(", "), placeholder: "e.g. Columbus, Ohio, Remote US" });
  const save = h("button.primary", { type: "submit" }, "Save");
  const dlg = h("dialog",
    h("form", { method: "dialog", onsubmit: async e => {
      e.preventDefault();
      const c = clearance.value;
      const body = { clearance: c && c !== "none" ? c : null, has_no_clearance: c === "none",
        us_citizen: citizen.value === "" ? null : citizen.value === "yes",
        work_setups: setups.map(l => l.querySelector("input")).filter(i => i.checked).map(i => i.value),
        locations: places.value.split(",").map(x => x.trim()).filter(Boolean) };
      const out = await withBusy(save, "Saving", () => api("/api/profile", { method: "PUT", body }));
      if (out) { dlg.close(); toast("Saved"); rerender(); }
    } },
      h("div.dlg-head", h("h2", "Your details")),
      h("div.dlg-body",
        h("p.small.muted", "Used only to check hard requirements. Kept in data/profile.json on this computer; never put on a resume."),
        h("div.fields", h("label", "Security clearance", clearance), h("label", "US citizen", citizen)),
        h("fieldset.plain", h("legend", "Work setups you accept"), h("div.row", setups)),
        h("label", "Places you can work (comma separated)", places)),
      h("div.dlg-foot", h("button", { type: "button", onclick: () => dlg.close() }, "Cancel"), save)));
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
}

function ring(score, label = "Fit score") {
  const r = 78, c = 2 * Math.PI * r, pct = Math.max(0, Math.min(100, score)) / 100;
  return h("div.ring", { role: "img", "aria-label": `${label} ${Math.round(score)} out of 100` },
    svg(`<svg width="180" height="180" viewBox="0 0 180 180" aria-hidden="true">
      <circle cx="90" cy="90" r="${r}" fill="none" stroke="var(--surface-2)" stroke-width="12"/>
      <circle cx="90" cy="90" r="${r}" fill="none" stroke="var(--accent)" stroke-width="12" stroke-linecap="round"
        stroke-dasharray="${c * pct} ${c}"/></svg>`),
    h("div.value", h("div", h("strong", Math.round(score)), h("span", label))));
}

function svg(markup) {
  const t = document.createElement("template");
  t.innerHTML = markup.trim();
  return t.content.firstChild;
}
