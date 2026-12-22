// Popup: shows this page's job and asks the background worker to fill. fill.js holds the shared code.
const $ = (id) => document.getElementById(id);
let tab = null;
let applicationId = null, next = null;

function setText(id, text, cls) {
  const el = $(id);
  el.textContent = text;
  el.className = (el.className.replace(/\b(ok|warn|bad)\b/g, "").trim() + " " + (cls || "")).trim();
}

// progress of a fill that's running, also when you reopen the popup halfway
function showStatus(s) {
  const running = !!(s && s.running);
  $("fill").disabled = $("fill-next").disabled = running;
  if (s && s.text) setText("batch", s.text, s.cls);
}

// Chrome reads this window's files fresh from disk but keeps the rest of the extension as it was when last loaded, so
// after an update the two can differ (no background worker to answer, or an old one). Offer the reload here.
async function checkVersion() {
  const onDisk = await fetch(chrome.runtime.getURL("manifest.json"), { cache: "no-store" }).then((r) => r.json()).catch(() => null);
  $("update").hidden = !onDisk || onDisk.version === chrome.runtime.getManifest().version;
}
$("update-now").addEventListener("click", () => chrome.runtime.reload());

async function init() {
  [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  checkVersion();
  try {
    const p = await api("/ping");
    setText("conn", `Connected · ${p.name}`, "ok");
  } catch {
    setText("conn", "The app isn't running. Start it with ./run.sh", "bad");
    setText("match", "—");
    return;
  }
  $("fill").disabled = $("fill-next").disabled = false;
  showStatus((await chrome.storage.session.get("status")).status);
  const before = await tabState(tab);
  if (before) { applicationId = before.applicationId; setText("result", before.text, before.cls); }
  try {
    const m = await api("/match", { url: tab.url, page_title: tab.title });
    if (m.matched) {
      applicationId = m.application_id;
      setText("match", `${m.company} — ${m.title}`);
    } else {
      setText("match", "Not a job from your list. Fill still works; it's added to your tracker when you mark it submitted.");
    }
    $("submitted").disabled = false;
  } catch (e) {
    setText("match", String(e.message || e), "bad");
  }
  await loadNext();
}

async function loadNext() {
  try {
    const n = await api("/next" + (applicationId ? `?skip=${applicationId}` : ""));
    next = n;
    const today = Object.entries(n.limits || {})
      .filter(([s]) => (n.today || {})[s] || ["linkedin", "internshala"].includes(s))
      .map(([s, lim]) => `${s} ${(n.today || {})[s] || 0}/${lim || "∞"}`).join(" · ");
    setText("today", today);
    if (n.application_id) {
      setText("next", `${n.company} — ${n.title} (${n.source}) · ${n.remaining} waiting`);
      $("open-next").disabled = false;
    } else {
      setText("next", n.reason || "Nothing waiting");
      $("open-next").disabled = true;
    }
  } catch {
    setText("next", "—");
  }
}

// No background worker is running: fill from this window instead, which works as long as it stays open
const NO_WORKER = /receiving end does not exist/i;
const fillHere = () => fillTab(tab, (text) => setText("result", `${text} Keep this window open.`))
  .catch((e) => ({ text: `Couldn't fill: ${e.message || e}`, cls: "bad" }));

$("fill").addEventListener("click", async () => {
  $("fill").disabled = $("fill-next").disabled = true;
  setText("result", "Reading the form…");
  const r = await chrome.runtime.sendMessage({ type: "fill", tabId: tab.id }).catch((e) =>
    NO_WORKER.test(e.message) ? fillHere() : { text: `Couldn't fill: ${e.message || e}`, cls: "bad" });
  setText("result", r.text, r.cls);
  $("fill").disabled = $("fill-next").disabled = false;
});

$("fill-next").addEventListener("click", () => {
  $("fill").disabled = $("fill-next").disabled = true;
  chrome.runtime.sendMessage({ type: "fill-next", n: 5 }).then((r) => { if (!r.ok) setText("batch", r.text, r.cls); })
    .catch((e) => {
      if (!NO_WORKER.test(e.message)) return;
      $("update").hidden = false;
      setText("batch", "Press “Update the extension” above first, then open this window and try again.", "bad");
      $("fill").disabled = $("fill-next").disabled = false;
    });
});
chrome.storage.session.onChanged.addListener((c) => {
  if (!c.status) return;
  const s = c.status.newValue;
  if (s && s.running && s.text && !s.auto && !/^(Filling \d|Finding)/.test(s.text)) setText("result", s.text);
  else showStatus(s);
});

chrome.storage.local.get("autoKeka").then(({ autoKeka = true }) => { $("auto-keka").checked = autoKeka; });
$("auto-keka").addEventListener("change", (e) => chrome.storage.local.set({ autoKeka: e.target.checked }));

$("submitted").addEventListener("click", async () => {
  $("submitted").disabled = true;
  try {
    const n = await markSubmitted(tab, applicationId);
    setText("result", `Marked as submitted.${n ? ` Learned ${n} answer${n === 1 ? "" : "s"} for next time.` : ""}`, "ok");
    await loadNext();
  } catch (e) {
    setText("result", `Couldn't record it: ${e.message || e}`, "bad");
  } finally {
    $("submitted").disabled = false;
  }
});

$("open-next").addEventListener("click", async () => {
  if (next && next.url) await chrome.tabs.create({ url: next.url });
});
$("dash").addEventListener("click", (e) => { e.preventDefault(); chrome.tabs.create({ url: "http://127.0.0.1:8000/needs-you" }); });

init();
