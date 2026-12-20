import { api, h, mount, pageHead, toast } from "../dom.js";
import { currentToken } from "../app.js";

export async function render(view) {
  const token = currentToken(), selected = new Set();
  let page = 1;
  const filters = {}, controls = h("div.row"), content = h("div"), status = h("div.note", { role: "status" });
  let timer;
  const pick = h("button.primary", { type: "button", disabled: true, onclick: async () => {
    pick.disabled = true;
    try {
      const result = await api("/api/discovery/import", { method: "POST", body: { listing_ids: [...selected] } });
      toast(`${result.created.length} queued; ${result.existing.length} already imported; ${result.rejected.length} unavailable.`);
      selected.clear(); await load();
    } catch (e) { toast(e.message, "bad"); }
    finally { pick.disabled = !selected.size; pick.textContent = `Analyze selected (${selected.size}/100)`; }
  } }, "Analyze selected (0/100)");
  function selector(key, label, options) {
    controls.append(h("label", label, h("select", { "aria-label": label, onchange: e => {
      filters[key] = e.target.value; page = 1; load();
    } }, h("option", { value: "" }, "All"), options.map(x => h("option", { value: x }, x)))));
  }
  controls.append(h("input", { type: "search", placeholder: "Title, company or location", "aria-label": "Search listings",
    oninput: e => { filters.q = e.target.value; page = 1; clearTimeout(timer); timer = setTimeout(load, 250); } }));
  selector("career_level", "Career level", ["internship", "new_grad", "entry", "mid", "senior", "exec"]);
  selector("work_model", "Work model", ["remote", "hybrid", "onsite", "unknown"]);
  selector("sponsorship", "Source-reported sponsorship", ["explicit", "historical", "not_offered", "unknown"]);
  controls.append(h("input", { type: "text", placeholder: "Category", "aria-label": "Category", onchange: e => {
    filters.category = e.target.value; page = 1; load();
  } }), h("input", { type: "date", "aria-label": "Posted on or after", onchange: e => {
    filters.posted_after = e.target.value; page = 1; load();
  } }));
  const refresh = h("button", { onclick: async () => {
    try { await api("/api/discovery/refresh", { method: "POST" }); load(); }
    catch (e) { toast(e.message, "bad"); }
  } }, "Refresh feed");
  mount(view, pageHead("Discover", "Browse privately cached listings. Only selected jobs are fetched and analyzed.", refresh,
    h("a.btn", { href: "#/jobs" }, "Jobs / paste posting")), status, controls, pick, content);
  let request = 0, sourceAdded = false;
  async function load() {
    const sequence = ++request;
    try {
      const data = await api(`/api/discovery/jobs?${new URLSearchParams({ ...filters, page })}`);
      if (token !== currentToken() || sequence !== request) return;
      if (!sourceAdded && data.sources.length) {
        controls.append(h("label", "Source", h("select", { "aria-label": "Source", onchange: e => {
          filters.source = e.target.value; page = 1; load();
        } }, h("option", { value: "" }, "All"), ...data.sources.map(s =>
          h("option", { value: s.id }, s.repository)))));
        sourceAdded = true;
      }
      status.textContent = `${data.refreshing ? "Refreshing… " : ""}${data.stale ? "Stale or unavailable cache. " : ""}` +
        `Feed generated: ${data.generated_at || "not available"}. Last fetched: ${data.last_refreshed_at ? new Date(data.last_refreshed_at * 1000).toLocaleString() : "never"}. ${data.error || ""}`;
      mount(content, h("p", `${data.total} listings`), ...data.jobs.map(j => h("article.card",
        h("label", h("input", { type: "checkbox", checked: selected.has(j.id), "aria-label": `Select ${j.title}`,
          onchange: e => {
            if (e.target.checked && selected.size >= 100) { e.target.checked = false; toast("Select at most 100 listings."); return; }
            e.target.checked ? selected.add(j.id) : selected.delete(j.id);
            pick.textContent = `Analyze selected (${selected.size}/100)`; pick.disabled = !selected.size;
          } }), h("strong", j.title)),
        h("p", `${j.company || "Unknown company"} · ${j.locations.join(", ")} · ${j.work_model}`),
        h("p.small", `Posted: ${j.source_posted_raw || "unknown"} · First seen: ${j.first_seen_at}`),
        h("p.small", `Sponsorship (source claim): ${j.sponsorship.status}`),
        h("a", { href: j.posting_url, target: "_blank", rel: "noopener noreferrer" }, "View Jobright posting"),
        " · ", ...j.source_urls.map(url => h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, "Source ")),
        j.job_id && h("a.btn", { href: "#/jobs" }, `Imported job ${j.job_id}`))),
        h("div.row", h("button", { disabled: page <= 1, onclick: () => { page--; load(); } }, "Previous"),
          h("span", `Page ${page}`), h("button", { disabled: page * data.page_size >= data.total,
            onclick: () => { page++; load(); } }, "Next")),
        h("details", h("summary", "Sources and health"), ...data.sources.map(s => h("p", `${s.repository}: ${s.health} (${s.classification})`))));
      if (data.refreshing) setTimeout(() => { if (token === currentToken()) load(); }, 1000);
    } catch (e) { if (token === currentToken()) status.textContent = e.message; }
  }
  await load();
}
