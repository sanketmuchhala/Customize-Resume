// New application: paste a JD, name the company and role, pick an industry, analyze.
import { api, emptyState, h, mount, pageHead, withBusy } from "../dom.js";
import { refreshStatus } from "../app.js";

const DRAFT_KEY = "newApplicationDraft";

export async function render(view) {
  const [status, industries] = await Promise.all([refreshStatus(), api("/api/industries")]);
  if (status && !status.master) {
    mount(view, pageHead("New application"),
      emptyState("Set up your master resume first",
        status.draft
          ? "An imported draft is waiting for review. Check it and save it as your master."
          : "Import your .docx once. Everything the app writes comes from it.",
        h("a.btn.primary", { href: "#/master" }, status.draft ? "Review the draft" : "Import master resume")));
    return;
  }

  // Keep what was typed if the user leaves and comes back.
  const saved = JSON.parse(sessionStorage.getItem(DRAFT_KEY) || "{}");
  const company = h("input", { type: "text", name: "company", maxLength: 120, autocomplete: "off", value: saved.company || "", placeholder: "e.g. Acme Corp" });
  const role = h("input", { type: "text", name: "role_title", maxLength: 120, autocomplete: "off", value: saved.role_title || "", placeholder: "e.g. Security Analyst" });
  const industry = h("select", { name: "industry" },
    h("option", { value: "" }, "Detect from the job description"),
    industries.map(i => h("option", { value: i, selected: saved.industry === i }, labelOf(i))));
  const urls = h("textarea", { name: "urls", rows: 4, spellcheck: false, value: saved.urls || "",
    placeholder: "https://company.com/careers/job-1\nhttps://company.com/careers/job-2" });
  const jd = h("textarea.jd", { name: "jd", minLength: 40, maxLength: 60000, spellcheck: false, value: saved.jd || "",
    placeholder: "Paste one full job description, or leave empty when using URLs." });
  const count = h("span.small.muted");
  const updateCount = () => {
    const words = jd.value.trim() ? jd.value.trim().split(/\s+/).length : 0;
    count.textContent = `${words.toLocaleString()} words`;
    count.classList.toggle("warn-text", words > 0 && words < 60);
    count.title = words > 0 && words < 60 ? "That looks short. Paste the whole posting for the best match." : "";
    clear.hidden = !(company.value || role.value || industry.value || jd.value || urls.value);
  };
  const clear = h("button.ghost.small", { type: "button", onclick: () => {
    company.value = role.value = industry.value = jd.value = urls.value = "";
    sessionStorage.removeItem(DRAFT_KEY);
    updateCount();
    company.focus();
  } }, "Clear");
  const persist = () => sessionStorage.setItem(DRAFT_KEY, JSON.stringify({
    company: company.value, role_title: role.value, industry: industry.value, jd: jd.value, urls: urls.value }));
  for (const el of [company, role, industry, jd, urls]) el.addEventListener("input", () => { persist(); updateCount(); });
  updateCount();

  const errors = h("div");
  const go = h("button.primary", { type: "submit", disabled: status && !status.api_key,
    title: status && !status.api_key ? "Add OPENROUTER_API_KEY to .env and restart the app first" : "Ctrl+Enter" }, "Add to jobs");
  jd.addEventListener("keydown", e => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && !go.disabled) { e.preventDefault(); form.requestSubmit(); }
  });
  const form = h("form.stack", {
    onsubmit: async e => {
      e.preventDefault();
      if (jd.value.trim().length < 40 && !urls.value.trim()) {
        jd.focus(); jd.setCustomValidity("Paste the whole job description or provide at least one URL."); jd.reportValidity(); return;
      }
      jd.setCustomValidity("");
      const created = await withBusy(go, "Adding jobs", () => api("/api/jobs", { method: "POST", body: {
        jd: jd.value, urls: urls.value.split(/\r?\n/).map(v => v.trim()).filter(Boolean),
        company: company.value, role_title: role.value, industry: industry.value } }), errors);
      if (created) {
        sessionStorage.removeItem(DRAFT_KEY);
        location.hash = "#/jobs";
      }
    },
  },
    h("div.card.stack",
      h("div.fields",
        h("label", "Company", company),
        h("label", "Role title", role),
        h("label", "Industry", industry)),
      h("label", "Job posting URLs, one per line", urls),
      h("label", h("span.row", "Pasted job description", h("span.spacer"), count), jd)),
    h("div.row",
      h("p.small.muted", { style: { maxWidth: "62ch" } },
        "The job description is only used to pull out skills and keywords. It is never sent along with your resume text, and nothing it says can add claims to your resume."),
      h("span.spacer"), clear, go),
    errors);

  mount(view,
    pageHead("New application", "Add one pasted description or a batch of public job URLs. Blocked pages can always be pasted."),
    form);
  (saved.jd ? go : company).focus();
}

function labelOf(slug) {
  return slug.replace(/[_-]+/g, " ").replace(/\b\w/g, c => c.toUpperCase());
}
