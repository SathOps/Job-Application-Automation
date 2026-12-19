// Background worker: does the filling, so it isn't cut off when the popup closes. It runs only what you click in the
// popup: "Fill this page", or "Fill the next 5", which opens waiting forms that need no account (Lever, Ashby, Keka) in
// tabs of your own Chrome and fills them one after another. It never presses Submit and never touches a CAPTCHA.
importScripts("fill.js");

const FORM_PAGES = /^https:\/\/(jobs\.lever\.co|jobs\.ashbyhq\.com|[\w-]+\.keka\.com)\//;  // the only pages "Fill the next 5" opens
const setStatus = (status) => chrome.storage.session.set({ status });
const badge = (tabId, r) => {
  const text = !r.ok ? "!" : r.need ? String(r.need) : "✓";
  chrome.action.setBadgeText({ tabId, text }).catch(() => {});
  chrome.action.setBadgeBackgroundColor({ tabId, color: text === "✓" ? "#0f7b0f" : "#b7791f" }).catch(() => {});
};

// Chrome stops an idle worker after 30 seconds; waiting for an AI answer counts as idle
async function awake(work) {
  const t = setInterval(() => chrome.runtime.getPlatformInfo(), 20000);
  try { return await work(); } finally { clearInterval(t); }
}

// Wait until the form is on the page (these sites draw it a moment after the page loads), up to 20 seconds
async function formReady(tabId) {
  for (let i = 0; i < 40; i++) {
    await pause(500);
    const tab = await chrome.tabs.get(tabId);
    if (tab.status !== "complete" || !FORM_PAGES.test(tab.url || "")) continue;
    const n = await inPage(tabId, () => window.__jobAppFill.scan().length, [], false).catch(() => []);
    if (n[0] && n[0].result >= 3) { await pause(700); return chrome.tabs.get(tabId); }
  }
  return null;
}

async function fillNext(n) {
  const { opened = [] } = await chrome.storage.session.get("opened");
  await setStatus({ running: true, text: "Finding the next forms…" });
  const { jobs, waiting } = await api(`/batch?n=${n}&skip=${opened.join(",")}`);
  if (!jobs.length) {
    return setStatus({ running: false, cls: "warn", text: waiting ? "Daily limits reached for these sites."
      : opened.length ? "No more forms: the rest are already open in your tabs." : "No Lever, Ashby or Keka forms are waiting." });
  }
  const ready = [], yours = [], failed = [];
  let first = null;
  for (const [i, job] of jobs.entries()) {
    await setStatus({ running: true, text: `Filling ${i + 1} of ${jobs.length}: ${job.company}…` });
    if (!FORM_PAGES.test(job.url)) { failed.push(job.company); continue; }
    try {
      // in front while it fills: Chrome slows pages in hidden tabs, and their lists then don't open in time
      const tab = await chrome.tabs.create({ url: job.url, active: true });
      first ??= tab.id;
      opened.push(job.application_id);
      await chrome.storage.session.set({ opened });
      const form = await formReady(tab.id);
      const r = form ? await fillTab(form) : { ok: false };
      badge(tab.id, r);
      (!r.ok ? failed : r.need ? yours : ready).push(job.company);
    } catch (e) {
      failed.push(job.company);
    }
  }
  if (first !== null) await chrome.tabs.update(first, { active: true }).catch(() => {});
  await setStatus({ running: false, cls: failed.length || yours.length ? "warn" : "ok", text: [
    ready.length ? `Ready to check and submit: ${ready.join(", ")}.` : "",
    yours.length ? `Need your answers (orange boxes): ${yours.join(", ")}.` : "",
    failed.length ? `Couldn't fill: ${failed.join(", ")}.` : "",
  ].filter(Boolean).join(" ") });
}

let busy = false;
chrome.runtime.onMessage.addListener((msg, _from, reply) => {
  if (msg.type !== "fill" && msg.type !== "fill-next") return false;
  if (busy) { reply({ ok: false, cls: "warn", text: "Already filling: wait for it to finish." }); return false; }
  busy = true;
  awake(async () => {
    if (msg.type === "fill-next") { await fillNext(msg.n); return { ok: true }; }
    const tab = await chrome.tabs.get(msg.tabId);
    const r = await fillTab(tab, (text) => setStatus({ running: true, text }));
    badge(tab.id, r);
    return r;
  }).catch((e) => ({ ok: false, cls: "bad", text: `Couldn't fill: ${e.message || e}` })).then(async (r) => {
    busy = false;
    if (msg.type === "fill") await setStatus({ running: false });
    else if (!r.ok) await setStatus({ running: false, cls: r.cls, text: r.text });
    reply(r);
  });
  return true;  // the answer comes later
});
chrome.tabs.onRemoved.addListener((id) => chrome.storage.session.remove(tabKey(id)));
