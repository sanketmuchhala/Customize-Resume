// Skills: your skills database. Browse, search, filter, add, edit, delete, see where
// each skill is proven, and let Discover suggest skills your resume already shows.
import { api, h, mount, pageHead, toast, withBusy } from "../dom.js";

const PROFICIENCY = ["learning", "working", "strong"];
const USED_IN = ["job", "project", "lab", "coursework", "cert"];
const STATUS = {
  proven: ["ok", "Proven"],
  skills_line: ["accent", "Skills line"],
  unproven: ["warn", "Unproven"],
};

// opts (from the link, e.g. a run's Gaps panel): { add, category, edit, run }.
// With run set, saving goes back to that run's Fit screen, which places skills again.
export async function render(view, opts = {}) {
  let q = "", category = "", status = "";
  let data = await api("/api/skills");
  const list = h("div.skill-groups");
  const count = h("span.small.muted");

  const search = h("input", { type: "search", placeholder: "Search skills and aliases", "aria-label": "Search skills",
    oninput: e => { q = e.target.value; draw(); } });
  const catSel = h("select", { "aria-label": "Category", onchange: e => { category = e.target.value; draw(); } });
  const statusSel = h("select", { "aria-label": "Status", onchange: e => { status = e.target.value; draw(); } },
    h("option", { value: "" }, "Any status"),
    Object.entries(STATUS).map(([k, [, label]]) => h("option", { value: k }, label)));

  async function reload() {
    data = await api("/api/skills");
    draw();
  }

  function draw() {
    mount(catSel, h("option", { value: "" }, "All categories"),
      data.categories.map(c => h("option", { value: c, selected: c === category }, c)));
    const key = q.trim().toLowerCase();
    const rows = data.skills.filter(s =>
      (!category || s.category === category) && (!status || s.status === status) &&
      (!key || [s.name, s.canonical, ...s.aliases, s.notes].some(x => (x || "").toLowerCase().includes(key))));
    const n = { proven: 0, skills_line: 0, unproven: 0 };
    for (const s of data.skills) n[s.status]++;
    count.textContent = `${data.skills.length} skills: ${n.proven} proven, ${n.skills_line} on skills lines only, ${n.unproven} unproven`;
    if (!rows.length) {
      mount(list, h("p.muted.empty", data.skills.length ? "No skill matches." : "No skills yet. Add one, or use Discover."));
      return;
    }
    const groups = new Map();
    for (const s of rows) {
      if (!groups.has(s.category)) groups.set(s.category, []);
      groups.get(s.category).push(s);
    }
    const order = [...data.categories.filter(c => groups.has(c)), ...[...groups.keys()].filter(c => !data.categories.includes(c))];
    mount(list, order.map(c => h("section.card.flat.skill-group",
      h("h2.group-title", c, h("span.muted", `${groups.get(c).length}`)),
      h("div.skill-rows", groups.get(c).map(row)))));
  }

  function row(s) {
    const [cls, label] = STATUS[s.status];
    const details = h("div.skill-evidence", { hidden: true });
    const toggle = h("button.ghost.small", { type: "button", "aria-expanded": "false" }, "Where it's proven");
    toggle.addEventListener("click", async () => {
      const open = details.hidden;
      details.hidden = !open;
      toggle.setAttribute("aria-expanded", String(open));
      if (open && !details.dataset.loaded) {
        mount(details, h("span.muted.small", "Loading"));
        const items = await api(`/api/skills/${s.id}/evidence`).catch(e => { toast(e.message, "bad"); return []; });
        details.dataset.loaded = "1";
        mount(details, items.length ? h("ul.evidence-list", items.map(evidenceLine))
          : h("p.small.muted", "Nothing on your resume points to this skill yet."));
      }
    });
    const del = h("button.ghost.small.danger", { type: "button" }, "Delete");
    del.addEventListener("click", async () => {
      if (!confirm(`Delete "${s.name}" from your skills?`)) return;
      const ok = await withBusy(del, "", () => api(`/api/skills/${s.id}`, { method: "DELETE" }));
      if (ok) { toast(`Deleted ${s.name}`); reload(); }
    });
    return h("article.skill-row", { class: s.status },
      h("div.skill-main",
        h("div.row", { style: { gap: "8px" } },
          h("strong", s.name),
          h("span.pill", { class: cls, title: s.status_reason }, label),
          s.proficiency && h("span.pill", s.proficiency),
          s.used_in.map(u => h("span.tag", u))),
        s.aliases.length > 0 && h("div.small.muted", "Also: ", s.aliases.join(", ")),
        h("div.small.muted", s.status_reason,
          (s.first_used || s.last_used) && ` Used ${s.first_used || "?"} to ${s.last_used || "?"}.`),
        details),
      h("div.skill-actions", toggle,
        h("button.ghost.small", { type: "button", onclick: () => openForm(s) }, "Edit"), del));
  }

  function evidenceLine(it) {
    return h("li", h("span.tag", it.kind.replace("_", " ")), " ", h("span.muted", it.parent), h("div", it.text));
  }

  // ----- add and edit -----
  let evidenceCache = null;
  async function openForm(skill, preset = {}) {
    evidenceCache = evidenceCache || await api("/api/evidence-items").catch(() => []);
    const s = skill || { name: "", aliases: [], category: data.categories[0] || "Skills", proficiency: null,
      used_in: [], evidence: [], first_used: "", last_used: "", notes: "",
      ...Object.fromEntries(Object.entries(preset).filter(([, v]) => v != null)) };
    const chosen = new Set(s.evidence);
    const f = {
      name: h("input", { type: "text", value: s.name, required: true, maxLength: 120 }),
      aliases: h("input", { type: "text", value: s.aliases.join(", "), placeholder: "e.g. Azure AD, Entra ID" }),
      category: h("input", { type: "text", value: s.category, list: "skill-cats", required: true }),
      proficiency: h("select", h("option", { value: "" }, "Not set"),
        PROFICIENCY.map(p => h("option", { value: p, selected: s.proficiency === p }, p))),
      first: h("input", { type: "text", value: s.first_used || "", placeholder: "2023 or 2023-04" }),
      last: h("input", { type: "text", value: s.last_used || "", placeholder: "2025 or 2025-01" }),
      notes: h("textarea", { rows: 2, value: s.notes || "" }),
    };
    const used = USED_IN.map(u => h("label.check-row", h("input", { type: "checkbox", value: u, checked: s.used_in.includes(u) }), u));
    const evSearch = h("input", { type: "search", placeholder: "Find a bullet, project or cert", "aria-label": "Find evidence" });
    const evList = h("div.evidence-pick");
    const drawEv = () => {
      const key = evSearch.value.trim().toLowerCase();
      const items = evidenceCache.filter(it => chosen.has(it.source_id) || !key ||
        (it.text + " " + it.parent).toLowerCase().includes(key)).slice(0, 80);
      mount(evList, items.map(it => h("label.check-row",
        h("input", { type: "checkbox", checked: chosen.has(it.source_id),
          onchange: e => { e.target.checked ? chosen.add(it.source_id) : chosen.delete(it.source_id); } }),
        h("span", h("span.tag", it.kind), " ", h("span.muted.small", it.parent), h("div.small", it.text)))));
    };
    evSearch.addEventListener("input", drawEv);
    drawEv();

    const save = h("button.primary", { type: "submit" }, skill ? "Save" : "Add skill");
    const dlg = h("dialog.skill-dialog",
      h("form", { method: "dialog", onsubmit: async e => {
        e.preventDefault();
        const body = {
          name: f.name.value, category: f.category.value,
          aliases: f.aliases.value.split(",").map(x => x.trim()).filter(Boolean),
          proficiency: f.proficiency.value || null,
          used_in: used.map(l => l.querySelector("input")).filter(i => i.checked).map(i => i.value),
          evidence: [...chosen], first_used: f.first.value.trim() || null, last_used: f.last.value.trim() || null,
          notes: f.notes.value,
        };
        const out = await withBusy(save, "Saving", () => api(skill ? `/api/skills/${skill.id}` : "/api/skills",
          { method: skill ? "PUT" : "POST", body }));
        if (out) {
          dlg.close(); toast(skill ? "Saved" : `Added ${out.name}`);
          if (opts.run) { location.hash = `#/run/${opts.run}/fit`; return; }
          reload();
        }
      } },
        h("div.dlg-head", h("h2", skill ? `Edit ${skill.name}` : "Add a skill")),
        h("div.dlg-body",
          h("div.fields", h("label", "Name", f.name), h("label", "Category", f.category)),
          h("datalist#skill-cats", data.categories.map(c => h("option", { value: c }))),
          h("label", "Aliases (other names, comma separated)", f.aliases),
          h("div.fields", h("label", "Proficiency", f.proficiency), h("label", "First used", f.first), h("label", "Last used", f.last)),
          h("fieldset.plain", h("legend", "Used in"), h("div.row", used)),
          h("fieldset.plain", h("legend", "Evidence on your resume"),
            h("p.small.muted", "Pick the bullets, projects or certifications that show this skill. A skill with no evidence and no proficiency stays unproven and is never put on a resume."),
            evSearch, evList),
          h("label", "Notes", f.notes)),
        h("div.dlg-foot", h("button.ghost", { type: "button", onclick: () => dlg.close() }, "Cancel"), save)));
    dlg.addEventListener("close", () => dlg.remove());
    document.body.append(dlg);
    dlg.showModal();
    f.name.focus();
  }

  // ----- discover -----
  const discoverBtn = h("button", { type: "button" }, "Discover");
  discoverBtn.addEventListener("click", async () => {
    const out = await withBusy(discoverBtn, "Reading your resume", () => api("/api/skills/discover", { method: "POST" }));
    if (!out) return;
    const props = out.proposals;
    const body = h("div.dlg-body");
    const dlg = h("dialog.skill-dialog",
      h("div.dlg-head", h("h2", "Skills your resume already shows"), h("span.spacer"),
        h("span.small.muted", `${props.length} found`)),
      body,
      h("div.dlg-foot", h("button", { type: "button", onclick: () => dlg.close() }, "Done")));
    mount(body, props.length ? [h("p.small.muted", "Each one is named in the text below. Nothing is added until you approve it."),
      props.map(p => {
        const approve = h("button.small.accent", { type: "button" }, "Approve");
        approve.addEventListener("click", async () => {
          const made = await withBusy(approve, "", () => api("/api/skills", { method: "POST", body: {
            name: p.name, category: p.category, evidence: p.evidence, used_in: p.used_in } }));
          if (made) { mount(approve, "Added"); approve.disabled = true; approve.classList.remove("accent"); reload(); }
        });
        return h("div.proposal",
          h("div.row", h("strong", p.name), h("span.pill", p.category), h("span.spacer"),
            h("button.ghost.small", { type: "button", onclick: () => { dlg.close(); openForm(null, {
              name: p.name, category: p.category, evidence: p.evidence, used_in: p.used_in }); } }, "Edit first"),
            approve),
          h("ul.evidence-list", p.quotes.map(qt => h("li", h("span.muted", qt.parent), h("div", qt.text)))));
      })] : h("p.muted", "Nothing new: every skill your resume names is already recorded."));
    dlg.addEventListener("close", () => dlg.remove());
    document.body.append(dlg);
    dlg.showModal();
  });

  mount(view,
    pageHead("Skills", "Every skill a tailored resume can list. A skill is proven by evidence on your resume, by a proficiency you set, or by being on your master skills lines.",
      discoverBtn, h("button.primary", { type: "button", onclick: () => openForm(null) }, "Add skill")),
    h("div.card.flat.toolbar.skills-toolbar", h("div.row", search, catSel, statusSel, h("span.spacer"), count)),
    list);
  draw();
  if (opts.edit) {
    const skill = data.skills.find(x => String(x.id) === opts.edit);
    if (skill) openForm(skill); else toast("That skill is no longer on your Skills page.", "bad");
  } else if (opts.add) {
    openForm(null, { name: opts.add, category: opts.category });
  }
}
