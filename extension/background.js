// Background worker: does the filling, so it isn't cut off when the popup closes. It runs what you click in the popup:
// "Fill this page", or "Fill the next 5", which opens waiting forms that need no account (Lever, Ashby, Keka) in tabs of
// your own Chrome and fills them one after another. Keka forms also open and fill by themselves, in background tabs,
// unless you switch that off in the popup. It never presses Submit and never touches a CAPTCHA.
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

// Keka companies with a form open now: most take only one application, so a second one isn't opened next to it
const kekaTabs = () => chrome.tabs.query({ url: "https://*.keka.com/careers/applyjob/*" });
const kekaOpen = (tabs) => [...new Set(tabs.map((t) => new URL(t.url).hostname.split(".")[0]))].join(",");

async function fillNext(n) {
  const { opened = [] } = await chrome.storage.session.get("opened");
  await setStatus({ running: true, text: "Finding the next forms…" });
  const { jobs, waiting } = await api(`/batch?n=${n}&skip=${opened.join(",")}&busy=${kekaOpen(await kekaTabs())}`);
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

// Keka forms by themselves: once a minute, if fewer than AUTO_TABS Keka forms are open, the best waiting one opens in a
// tab behind the one you're using and is filled. Submit or close a tab and the next one opens.
const AUTO_TABS = 5, TRIES = 3;
const remember = async (id) => {
  const { autoDone = [] } = await chrome.storage.local.get("autoDone");
  if (id && !autoDone.includes(id)) await chrome.storage.local.set({ autoDone: [...autoDone, id].slice(-1000) });
};
const filledText = (r, name) => r.need ? `Filled by itself, needs your answers (orange boxes): ${name}.` : `Filled by itself, ready to check and submit: ${name}.`;

// Open Keka forms that are still empty: a fill was cut off (the app was restarted, or the extension was updated) or you
// opened the form yourself. Up to TRIES tries each. Never one with a name, email or phone
// number in it, or a page that was filled before (Keka may show an empty form again after you submit).
async function fillEmptyKeka() {
  for (const { id } of await kekaTabs()) {
    try {
      const tab = await chrome.tabs.get(id);
      const { tries = {} } = await chrome.storage.session.get("tries");
      if (tab.discarded || tab.status !== "complete" || (tries[triesKey(tab)] || 0) >= TRIES) continue;
      const [got] = await chrome.scripting.executeScript({ target: { tabId: id }, func: () => {
        const boxes = ["firstName", "lastName", "email", "mobilePhone.number"].map((n) => document.querySelector(`#jobApplicationForm [name="${n}"]`)).filter(Boolean);
        return boxes.length >= 2 && boxes.every((b) => !b.value.trim());
      } });
      if (!got || !got.result) continue;
      await api("/ping");  // the app isn't running: not a try
      await chrome.storage.session.set({ tries: { ...tries, [triesKey(tab)]: (tries[triesKey(tab)] || 0) + 1 } });
      const name = new URL(tab.url).hostname.split(".")[0];
      badge(id, { ok: false });
      await setStatus({ running: true, auto: true, text: `Filling ${name}, which was still empty…` });
      const r = await fillTab(tab).catch(() => ({ ok: false }));
      badge(id, r);
      if (r.ok) await remember(r.applicationId);
      await setStatus({ running: false, cls: !r.ok ? "bad" : r.need ? "warn" : "ok", text: r.ok ? filledText(r, name) : `Couldn't fill: ${name}.` });
    } catch (e) { /* the tab was closed, or the app isn't running: look again in a minute */ }
  }
}

async function autoKeka() {
  const { autoKeka: on = true } = await chrome.storage.local.get("autoKeka");
  if (!on) return;
  await fillEmptyKeka();
  const { autoDone = [] } = await chrome.storage.local.get("autoDone");
  const [win] = await chrome.windows.getAll({ windowTypes: ["normal"] });
  const open = await kekaTabs();
  if (!win || open.length >= AUTO_TABS) return;
  const { opened = [] } = await chrome.storage.session.get("opened");
  const got = await api(`/batch?n=1&source=keka&busy=${kekaOpen(open)}&skip=${[...new Set([...opened, ...autoDone])].join(",")}`).catch(() => null);
  const job = got && got.jobs[0];  // nothing waiting, or the app isn't running: look again in a minute
  if (!job || job.source !== "keka" || !FORM_PAGES.test(job.url)) return;
  await chrome.storage.session.set({ opened: [...opened, job.application_id] });
  await setStatus({ running: true, auto: true, text: `Filling ${job.company} in a background tab…` });
  let cls = "bad", text = `Couldn't fill: ${job.company}.`;
  try {
    const tab = await chrome.tabs.create({ url: job.url, active: false, windowId: win.id });
    await chrome.tabs.update(tab.id, { autoDiscardable: false });  // Chrome's Memory Saver would empty the filled form
    const form = await formReady(tab.id);
    if (!form) {  // no form came up: don't leave an empty tab behind (it's tried again after Chrome restarts)
      await chrome.tabs.remove(tab.id);
    } else {
      badge(tab.id, { ok: false });  // "!" until it's filled
      const r = await fillTab(form);
      badge(tab.id, r);
      if (r.ok) {
        await remember(job.application_id);
        cls = r.need ? "warn" : "ok";
        text = filledText(r, job.company);
      }
    }
  } catch (e) { /* the tab was closed, or the app stopped: fillEmptyKeka tries it again in a minute */ }
  await setStatus({ running: false, cls, text });
}

let busy = false;
chrome.alarms.get("keka").then((a) => a || chrome.alarms.create("keka", { delayInMinutes: 0.5, periodInMinutes: 1 }));
chrome.alarms.onAlarm.addListener((a) => {
  if (a.name !== "keka" || busy) return;
  busy = true;
  awake(autoKeka).catch(() => {}).then(() => { busy = false; });
});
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
