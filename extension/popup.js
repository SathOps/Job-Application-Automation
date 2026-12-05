// Popup: talks to the local app (http://127.0.0.1:8000) and runs page.js in the current tab when you click.
const API = "http://127.0.0.1:8000/api/assist";
const $ = (id) => document.getElementById(id);
let tab = null;
let state = { applicationId: null, unresolved: [], next: null, filled: [], after: {}, blocks: {} };

// Read what each field shows now, frame by frame: [{key: "frame|key", label, value}]
async function readBack(items) {
  const byFrame = {};
  for (const u of items) (byFrame[u.key.split("|")[0]] ||= []).push({ key: u.key.slice(u.key.indexOf("|") + 1), label: u.label });
  const got = [];
  for (const [frameId, keys] of Object.entries(byFrame)) {
    const out = await chrome.scripting.executeScript({
      target: { tabId: tab.id, frameIds: [Number(frameId)] }, func: (k) => window.__jobAppFill.readValues(k), args: [keys],
    }).catch(() => []);
    if (out[0] && out[0].result) got.push(...out[0].result.map((r) => ({ ...r, key: `${frameId}|${r.key}` })));
  }
  return got;
}

async function api(path, body) {
  const r = await fetch(API + path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

async function inPage(func, args = [], allFrames = true) {
  // Embedded application forms (e.g. a Greenhouse form inside a company's careers page) live in frames;
  // if a frame can't be reached, fall back to the main page only.
  const run = async (all) => {
    await chrome.scripting.executeScript({ target: { tabId: tab.id, allFrames: all }, files: ["page.js"] });
    return chrome.scripting.executeScript({ target: { tabId: tab.id, allFrames: all }, func, args });
  };
  let res;
  try {
    res = await run(allFrames);
  } catch {
    res = await run(false);
  }
  return res.filter((r) => r.result !== undefined && r.result !== null);
}

function setText(id, text, cls) {
  const el = $(id);
  el.textContent = text;
  el.className = (el.className.replace(/\b(ok|warn|bad)\b/g, "").trim() + " " + (cls || "")).trim();
}

async function init() {
  [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  try {
    const p = await api("/ping");
    state.blocks = p.blocks || {};
    setText("conn", `Connected · ${p.name}`, "ok");
  } catch {
    setText("conn", "The app isn't running. Start it with ./run.sh", "bad");
    setText("match", "—");
    return;
  }
  $("fill").disabled = false;
  try {
    const m = await api("/match", { url: tab.url, page_title: tab.title });
    if (m.matched) {
      state.applicationId = m.application_id;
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
    const n = await api("/next" + (state.applicationId ? `?skip=${state.applicationId}` : ""));
    state.next = n;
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

$("fill").addEventListener("click", async () => {
  $("fill").disabled = true;
  setText("result", "Reading the form…");
  try {
    // Workday: add one Work Experience / Education / Language block per entry in your profile first
    const adds = await inPage((c) => window.__jobAppFill.addBlocks(c), [state.blocks]).catch(() => []);
    if (adds.some((r) => r.result > 0)) await new Promise((r) => setTimeout(r, 800));
    const scans = await inPage(() => window.__jobAppFill.scan());
    const texts = await inPage(() => window.__jobAppFill.pageText(), [], false);
    const fields = [];
    scans.forEach((r) => r.result.forEach((f) => fields.push({ ...f, key: `${r.frameId}|${f.key}` })));
    if (!fields.length) {
      setText("result", "No form fields found on this page. Open the application form (e.g. click Apply) first.", "warn");
      return;
    }
    setText("result", `Getting answers for ${fields.length} fields…`);
    const res = await api("/answers", {
      url: tab.url, page_title: tab.title || "", page_text: (texts[0] && texts[0].result) || "",
      fields: fields.map(({ key, label, kind, required, id, name, options, maxlength, section, current }) =>
        ({ key, label, kind, required, id, name, options: options || [], maxlength, section: section || "",
           current: current || "" })),
    });
    state.applicationId = res.application_id || state.applicationId;
    state.unresolved = res.unresolved;
    let resume = null;
    const fileAns = res.answers.find((a) => a.kind === "file");
    if (fileAns) {
      const r = await fetch(`${API}/resume/${encodeURIComponent(fileAns.resume)}`);
      if (r.ok) {
        const buf = new Uint8Array(await r.arrayBuffer());
        let bin = "";
        for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode(...buf.subarray(i, i + 0x8000));
        resume = { name: fileAns.resume, b64: btoa(bin) };
      }
    }
    // Send each frame only its own fields.
    const perFrame = {};
    const strip = (k) => k.slice(k.indexOf("|") + 1);
    for (const f of fields) (perFrame[f.key.split("|")[0]] ||= { answers: [], unresolved: [], fields: [] }).fields.push({ ...f, key: strip(f.key), option_keys: f.option_keys });
    for (const a of res.answers) perFrame[a.key.split("|")[0]]?.answers.push({ ...a, key: strip(a.key) });
    for (const u of res.unresolved) perFrame[u.key.split("|")[0]]?.unresolved.push({ ...u, key: strip(u.key) });
    let filled = 0, kept = 0;
    const seen = {};
    const runFill = async (frames) => {
      for (const [frameId, payload] of Object.entries(frames)) {
        const out = await chrome.scripting.executeScript({
          target: { tabId: tab.id, frameIds: [Number(frameId)] },
          func: (p) => window.__jobAppFill.fill(p), args: [{ ...payload, resume }],
        });
        const r = out[0] && out[0].result;
        if (r) {
          filled += r.filled; kept += r.kept;
          for (const [k, opts] of Object.entries(r.seen || {})) seen[`${frameId}|${k}`] = opts;
        }
      }
    };
    await runFill(perFrame);
    // Second look: dropdowns whose options didn't match (or had no answer) are sent back with their real options,
    // so the app can choose one (your saved answers and profile first, then the AI) and fill them.
    const again = fields.filter((f) => seen[f.key]);
    if (again.length) {
      setText("result", `Choosing from the options of ${again.length} dropdown${again.length === 1 ? "" : "s"}…`);
      const res2 = await api("/answers", {
        url: tab.url, page_title: tab.title || "", page_text: (texts[0] && texts[0].result) || "",
        fields: again.map(({ key, label, required, id, name, maxlength, section }) =>
          ({ key, label, kind: "combobox", required, id, name, options: seen[key], maxlength, section: section || "" })),
      });
      const frames2 = {};
      for (const f of again) (frames2[f.key.split("|")[0]] ||= { answers: [], unresolved: [], fields: [] }).fields.push({ ...f, key: strip(f.key) });
      for (const a of res2.answers) frames2[a.key.split("|")[0]]?.answers.push({ ...a, key: strip(a.key) });
      for (const u of res2.unresolved) frames2[u.key.split("|")[0]]?.unresolved.push({ ...u, key: strip(u.key) });
      for (const k of Object.keys(seen)) delete seen[k];
      await runFill(frames2);
      const done = new Set(res2.answers.map((a) => a.key));
      res.unresolved = res.unresolved.filter((u) => !done.has(u.key));
      res.answers.push(...res2.answers);
      state.unresolved = res.unresolved;
    }
    // Workday: tell the app the shape of fields still empty, so ones it can't handle can be fixed (no values)
    try {
      const rep = await inPage(() => window.__jobAppFill.emptyFieldReport());
      const empty = rep.flatMap((r) => r.result || []);
      if (empty.length) await api("/debug", { url: tab.url.split("?")[0], fields: empty });
    } catch (e) { /* only a report */ }
    // What the app put in each field, so changes you make before submitting can be learned
    const labelOf = Object.fromEntries(fields.map((f) => [f.key, f.label]));
    state.filled = res.answers.filter((a) => a.kind !== "file")
      .map((a) => ({ key: a.key, label: labelOf[a.key] || "", source: a.source, kind: a.kind }));
    state.after = Object.fromEntries((await readBack(state.filled)).map((r) => [r.key, r.value]));
    const need = res.unresolved.filter((u) => u.required).length;
    const ai = res.answers.filter((a) => a.source === "ai").length;
    setText("result",
      `Filled ${filled} field${filled === 1 ? "" : "s"}` + (kept ? `, kept ${kept} the site pre-filled` : "") +
      (ai ? `. ${ai} written by AI (purple): check them.` : ".") +
      (res.unresolved.length ? ` ${res.unresolved.length} need you (yellow)${need ? `, ${need} required` : ""}: answer them on the page; they're remembered when you click "I submitted it".` : ""),
      res.unresolved.length ? "warn" : "ok");
  } catch (e) {
    setText("result", `Couldn't fill: ${e.message || e}`, "bad");
  } finally {
    $("fill").disabled = false;
  }
});

$("submitted").addEventListener("click", async () => {
  $("submitted").disabled = true;
  try {
    // Learn: your answers to the yellow questions, and any answer the app filled that you changed
    const learned = (await readBack(state.unresolved)).map(({ label, value }) => ({ label, value }));
    const now = await readBack(state.filled);
    const meta = Object.fromEntries(state.filled.map((f) => [f.key, f]));
    for (const r of now) {
      const m = meta[r.key];
      if (!m || (state.after[r.key] || "") === r.value) continue;
      if (m.source === "ai" && m.kind === "textarea") continue;  // essays are written per company, not reused
      learned.push({ label: r.label, value: r.value });
    }
    if (learned.length) await api("/learn", { application_id: state.applicationId, answers: learned });
    await api("/submitted", { application_id: state.applicationId, url: tab.url, page_title: tab.title });
    setText("result", `Marked as submitted.${learned.length ? ` Learned ${learned.length} answer${learned.length === 1 ? "" : "s"} for next time.` : ""}`, "ok");
    state.unresolved = []; state.filled = []; state.after = {};
    await loadNext();
  } catch (e) {
    setText("result", `Couldn't record it: ${e.message || e}`, "bad");
  } finally {
    $("submitted").disabled = false;
  }
});

$("open-next").addEventListener("click", async () => {
  if (state.next && state.next.url) await chrome.tabs.create({ url: state.next.url });
});
$("dash").addEventListener("click", (e) => { e.preventDefault(); chrome.tabs.create({ url: "http://127.0.0.1:8000/needs-you" }); });

init();
