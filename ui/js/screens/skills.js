// Evidence-backed Skills database: browse, edit, discover, and approve.
import { api, h, mount, pageHead, toast, withBusy } from "../dom.js";

export async function render(view) {
  let data = await api("/api/skills");
  let suggestions = [];
  const list = h("div.stack");
  const formHost = h("div");
  const discoveryHost = h("div.stack");
  const errors = h("div");

  async function reload(query = "", category = "") {
    data = await api(`/api/skills?q=${encodeURIComponent(query)}&category=${encodeURIComponent(category)}`);
    drawList();
  }

  function evidenceRows(skill) {
    return skill.evidence.length ? skill.evidence.map(e => [e.source_id, e.context, e.quote]) : [["", "job", ""]];
  }

  function openForm(skill = null) {
    const source = skill || {
      name: "", canonical_name: "", aliases: [], category: "Skills", proficiency: null,
      first_used: null, last_used: null, notes: "", evidence: [],
    };
    const name = h("input", { type: "text", required: true, maxLength: 120, value: source.name });
    const canonical = h("input", { type: "text", maxLength: 120, value: source.canonical_name,
      placeholder: "Defaults to the display name" });
    const aliases = h("input", { type: "text", value: source.aliases.join(", "), placeholder: "Azure AD, Entra ID" });
    const category = h("input", { type: "text", required: true, maxLength: 120, value: source.category,
      list: "skill-categories" });
    const proficiency = h("select",
      h("option", { value: "", selected: !source.proficiency }, "Not set"),
      ["learning", "working", "strong"].map(p => h("option", { value: p, selected: source.proficiency === p }, p)));
    const firstUsed = h("input", { type: "date", value: source.first_used || "" });
    const lastUsed = h("input", { type: "date", value: source.last_used || "" });
    const notes = h("textarea", { rows: 3, maxLength: 4000, value: source.notes });
    const evidenceHost = h("div.stack");
    const evidence = evidenceRows(source);

    function drawEvidence() {
      mount(evidenceHost, evidence.map((row, index) => {
        const sourceId = h("input", { type: "text", required: true, value: row[0], placeholder: "source_id",
          oninput: e => { row[0] = e.target.value; } });
        const context = h("select", { onchange: e => { row[1] = e.target.value; } },
          ["job", "project", "lab", "coursework", "cert"].map(c =>
            h("option", { value: c, selected: row[1] === c }, c)));
        const quote = h("input", { type: "text", value: row[2], placeholder: "Optional exact evidence quote",
          oninput: e => { row[2] = e.target.value; } });
        return h("div.card.flat.stack",
          h("div.fields",
            h("label", "Evidence source ID", sourceId),
            h("label", "Used in", context)),
          h("label", "Evidence quote", quote),
          h("div.row", h("span.spacer"), h("button.ghost.small.danger", { type: "button", onclick: () => {
            evidence.splice(index, 1);
            if (!evidence.length) evidence.push(["", "job", ""]);
            drawEvidence();
          } }, "Remove evidence")));
      }));
    }
    drawEvidence();

    const form = h("form.stack", { onsubmit: async e => {
      e.preventDefault();
      const payload = {
        name: name.value.trim(), canonical_name: canonical.value.trim() || name.value.trim(),
        aliases: aliases.value.split(",").map(v => v.trim()).filter(Boolean),
        category: category.value.trim(), proficiency: proficiency.value || null,
        first_used: firstUsed.value || null, last_used: lastUsed.value || null, notes: notes.value,
        evidence: evidence.filter(row => row[0].trim()).map(row => ({
          source_id: row[0].trim(), context: row[1], quote: row[2].trim(),
        })),
      };
      const save = form.querySelector("button[type=submit]");
      const out = await withBusy(save, "Saving", () => api(skill ? `/api/skills/${skill.id}` : "/api/skills", {
        method: skill ? "PUT" : "POST", body: payload,
      }), errors);
      if (out) {
        mount(formHost);
        await reload();
        toast(skill ? "Skill updated" : "Skill added");
      }
    } },
      h("div.card.stack",
        h("div.card-head", h("h2", skill ? `Edit ${skill.name}` : "Add a skill"), h("span.spacer"),
          h("button.ghost.small", { type: "button", onclick: () => mount(formHost) }, "Close")),
        h("div.fields", h("label", "Name", name), h("label", "Canonical name", canonical),
          h("label", "Aliases, comma separated", aliases), h("label", "Category", category),
          h("label", "Proficiency", proficiency), h("label", "First used", firstUsed),
          h("label", "Last used", lastUsed)),
        h("datalist", { id: "skill-categories" }, data.categories.map(c => h("option", { value: c }))),
        h("label", "Notes", notes),
        h("div.row", h("h3", "Evidence"), h("span.spacer"), h("button.ghost.small", { type: "button", onclick: () => {
          evidence.push(["", "job", ""]);
          drawEvidence();
        } }, "Add evidence")),
        h("p.small.muted", "Evidence source IDs must exist in your master resume. A quote is checked verbatim when supplied."),
        evidenceHost,
        h("div.row", h("button.primary", { type: "submit" }, skill ? "Save changes" : "Add skill"))));
    mount(formHost, form);
    name.focus();
  }

  function drawList() {
    if (!data.skills.length) {
      mount(list, h("div.card.empty", h("h2", "No matching skills"), h("p", "Add a skill or change the filters.")));
      return;
    }
    mount(list, data.skills.map(skill => h("article.card.stack",
      h("div.row",
        h("h2", skill.name),
        h("span.pill", { class: skill.eligible ? "ok" : "warn" }, skill.eligible ? "Resume eligible" : "Unproven"),
        skill.proficiency && h("span.pill", skill.proficiency),
        h("span.spacer"),
        h("button.small", { type: "button", onclick: () => openForm(skill) }, "Edit"),
        h("button.small.ghost.danger", { type: "button", onclick: async () => {
          if (!confirm(`Delete ${skill.name}?`)) return;
          await api(`/api/skills/${skill.id}`, { method: "DELETE" });
          await reload();
          toast("Skill deleted");
        } }, "Delete")),
      h("p.small.muted", `${skill.category} · Canonical: ${skill.canonical_name}`),
      skill.aliases.length > 0 && h("div.chips", skill.aliases.map(a => h("span.chip", a))),
      (skill.first_used || skill.last_used) && h("p.small", `Used ${skill.first_used || "unknown"} to ${skill.last_used || "present"}`),
      skill.notes && h("p", skill.notes),
      h("div",
        h("h3", `Evidence (${skill.evidence.length})`),
        skill.evidence.length ? h("ul.checks", skill.evidence.map(e => h("li",
          h("div", h("div.name", data.sources[e.source_id] || e.source_id),
            h("div.detail", `${e.context}${e.quote ? ` · “${e.quote}”` : ""}`))))) :
          h("p.small.muted", "No evidence recorded. Set proficiency or add evidence before this can appear on a resume.")))));
  }

  function drawDiscovery() {
    mount(discoveryHost,
      suggestions.length > 0 && h("h2", "Discover suggestions"),
      suggestions.map((suggestion, index) => h("div.card.stack",
        h("div.row", h("h3", suggestion.name), h("span.pill", suggestion.category), h("span.spacer"),
          h("button.primary.small", { type: "button", onclick: async e => {
            const out = await withBusy(e.currentTarget, "Adding", () => api("/api/skills", {
              method: "POST", body: suggestion,
            }), errors);
            if (out) {
              suggestions.splice(index, 1);
              drawDiscovery();
              await reload();
              toast(`${suggestion.name} added with its evidence`);
            }
          } }, "Approve and add")),
        suggestion.aliases.length > 0 && h("p.small.muted", `Aliases: ${suggestion.aliases.join(", ")}`),
        h("ul.checks", suggestion.evidence.map(evidence => h("li", h("div",
          h("div.name", data.sources[evidence.source_id] || evidence.source_id),
          h("div.detail", `${evidence.context} · “${evidence.quote}”`))))))));
  }

  const query = h("input", { type: "search", placeholder: "Search names and aliases", oninput: () => reload(query.value, category.value) });
  const category = h("select", { onchange: () => reload(query.value, category.value) },
    h("option", { value: "" }, "All categories"), data.categories.map(c => h("option", { value: c }, c)));
  const discover = h("button", { type: "button" }, "Discover");
  discover.addEventListener("click", async () => {
    const out = await withBusy(discover, "Reading evidence", () => api("/api/skills/discover", { method: "POST" }), errors);
    if (out) {
      suggestions = out.suggestions;
      drawDiscovery();
      if (!suggestions.length) toast(`No new evidence-backed skills found. ${out.rejected} suggestions rejected.`);
    }
  });

  mount(view,
    pageHead("Skills", "Your evidence-backed skill database. Nothing discovered is added until you approve it.",
      h("button.primary", { type: "button", onclick: () => openForm() }, "Add skill"), discover),
    h("div.card.row", h("label", { style: { flex: 1 } }, "Search", query), h("label", "Category", category)),
    errors, formHost, discoveryHost, list);
  drawList();
  const draft = sessionStorage.getItem("skillDraft");
  if (draft) {
    sessionStorage.removeItem("skillDraft");
    openForm(JSON.parse(draft));
  }
}
