// Everything that talks to the local app (http://127.0.0.1:8000) and runs page.js in a tab. Used by the background
// worker, so a fill keeps going when the popup closes, and what was filled is remembered per tab until you submit.
const API = "http://127.0.0.1:8000/api/assist";
const pause = (ms) => new Promise((r) => setTimeout(r, ms));
const strip = (k) => k.slice(k.indexOf("|") + 1);

async function api(path, body) {
  const r = await fetch(API + path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

// What the app filled in a tab and what it left to you, so your own answers can be learned when you submit.
// Kept in memory only (session storage): gone when Chrome closes. Never another page's: the address must match.
const tabKey = (id) => `tab-${id}`;
const pageOf = (url) => (url || "").split(/[?#]/)[0].replace(/\/$/, "");
async function tabState(tab) {
  const got = (await chrome.storage.session.get(tabKey(tab.id)))[tabKey(tab.id)];
  return got && got.page === pageOf(tab.url) ? got : null;
}
const triesKey = (tab) => `${tab.id} ${pageOf(tab.url)}`;  // times an empty Keka form was tried by itself
const saveTab = (tab, state) => chrome.storage.session.set({ [tabKey(tab.id)]: { ...state, page: pageOf(tab.url) } });

async function inPage(tabId, func, args = [], allFrames = true) {
  // Embedded application forms (e.g. a Greenhouse form inside a company's careers page) live in frames;
  // if a frame can't be reached, fall back to the main page only.
  const run = async (all) => {
    await chrome.scripting.executeScript({ target: { tabId, allFrames: all }, files: ["page.js"] });
    return chrome.scripting.executeScript({ target: { tabId, allFrames: all }, func, args });
  };
  let res;
  try {
    res = await run(allFrames);
  } catch {
    res = await run(false);
  }
  return res.filter((r) => r.result !== undefined && r.result !== null);
}

// Read what each field shows now, frame by frame: [{key: "frame|key", label, value}]
async function readBack(tabId, items) {
  const byFrame = {};
  for (const u of items) (byFrame[u.key.split("|")[0]] ||= []).push({ key: strip(u.key), label: u.label });
  const got = [];
  for (const [frameId, keys] of Object.entries(byFrame)) {
    const out = await chrome.scripting.executeScript({
      target: { tabId, frameIds: [Number(frameId)] }, func: (k) => window.__jobAppFill.readValues(k), args: [keys],
    }).catch(() => []);
    if (out[0] && out[0].result) got.push(...out[0].result.map((r) => ({ ...r, key: `${frameId}|${r.key}` })));
  }
  return got;
}

// Fill the form open in a tab. `say` gets progress; returns {text, cls, ok, need}. Never presses Submit.
async function fillTab(tab, say = () => {}) {
  say("Reading the form…");
  const before = await tabState(tab);
  const ping = await api("/ping");
  // Workday: add one Work Experience / Education / Language block per entry in your profile first
  const adds = await inPage(tab.id, (c) => window.__jobAppFill.addBlocks(c), [ping.blocks || {}]).catch(() => []);
  if (adds.some((r) => r.result > 0)) await pause(800);
  const look = async () => (await inPage(tab.id, () => window.__jobAppFill.scan()))
    .flatMap((r) => r.result.map((f) => ({ ...f, key: `${r.frameId}|${f.key}` })));
  let fields = await look();
  const texts = await inPage(tab.id, () => window.__jobAppFill.pageText(), [], false);
  if (!fields.length) {
    return { text: "No form fields found on this page. Open the application form (e.g. click Apply) first.", cls: "warn", ok: false, need: 0 };
  }
  say(`Getting answers for ${fields.length} fields…`);
  const page = { url: tab.url, page_title: tab.title || "", page_text: (texts[0] && texts[0].result) || "" };
  const ask = (list) => api("/answers", {
    ...page,
    fields: list.map(({ key, label, kind, required, id, name, options, maxlength, section, current }) =>
      ({ key, label, kind, required, id, name, options: options || [], maxlength, section: section || "", current: current || "" })),
  });
  const resumeFor = async (got) => {
    const fileAns = got.answers.find((a) => a.kind === "file");
    const r = fileAns && await fetch(`${API}/resume/${encodeURIComponent(fileAns.resume)}`);
    if (!r || !r.ok) return null;
    const buf = new Uint8Array(await r.arrayBuffer());
    let bin = "";
    for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode(...buf.subarray(i, i + 0x8000));
    return { name: fileAns.resume, b64: btoa(bin) };
  };
  // Keka fills the form itself from your resume, and gets it wrong: upload first, clear its guesses, read again
  const upload = fields.filter((f) => f.kind === "file" && f.id === "resume-upload" && !f.filled);
  if (upload.length) {
    const cv = await resumeFor(await ask(upload));
    say("Uploading your resume and clearing the site's guesses…");
    const [frameId] = upload[0].key.split("|");
    const out = cv && await chrome.scripting.executeScript({ target: { tabId: tab.id, frameIds: [Number(frameId)] },
      func: (p) => window.__jobAppFill.prepare(p), args: [{ resume: cv, counts: ping.blocks || {} }] });
    if (out && out[0] && out[0].result) fields = await look();
    say(`Getting answers for ${fields.length} fields…`);
  }
  const res = await ask(fields);
  const resume = await resumeFor(res);
  // Send each frame only its own fields.
  const frames = (list, got) => {
    const out = {};
    for (const f of list) (out[f.key.split("|")[0]] ||= { answers: [], unresolved: [], fields: [] }).fields.push({ ...f, key: strip(f.key) });
    for (const a of got.answers) out[a.key.split("|")[0]]?.answers.push({ ...a, key: strip(a.key) });
    for (const u of got.unresolved) out[u.key.split("|")[0]]?.unresolved.push({ ...u, key: strip(u.key) });
    return out;
  };
  let filled = 0, kept = 0;
  const failed = new Set();
  let seen = {};
  const runFill = async (perFrame) => {
    seen = {};
    for (const [frameId, payload] of Object.entries(perFrame)) {
      const out = await chrome.scripting.executeScript({
        target: { tabId: tab.id, frameIds: [Number(frameId)] },
        func: (p) => window.__jobAppFill.fill(p), args: [{ ...payload, resume }],
      });
      const r = out[0] && out[0].result;
      if (!r) continue;
      filled += r.filled; kept += r.kept;
      for (const a of payload.answers) failed.delete(`${frameId}|${a.key}`);
      for (const k of r.failedKeys || []) failed.add(`${frameId}|${k}`);
      for (const [k, opts] of Object.entries(r.seen || {})) seen[`${frameId}|${k}`] = opts;
    }
  };
  await runFill(frames(fields, res));
  // Second look: dropdowns whose options didn't match (or had no answer) are sent back with their real options,
  // so the app can choose one (your saved answers and profile first, then the AI) and fill them.
  const again = fields.filter((f) => seen[f.key]);
  if (again.length) {
    try {
      say(`Choosing from the options of ${again.length} dropdown${again.length === 1 ? "" : "s"}…`);
      const res2 = await api("/answers", {
        ...page,
        fields: again.map(({ key, label, required, id, name, maxlength, section }) =>
          ({ key, label, kind: "combobox", required, id, name, options: seen[key], maxlength, section: section || "" })),
      });
      await runFill(frames(again, res2));
      const done = new Set(res2.answers.map((a) => a.key));
      res.unresolved = res.unresolved.filter((u) => !done.has(u.key));
      res.answers = [...res.answers.filter((a) => !done.has(a.key)), ...res2.answers];
    } catch (e) { /* the second look failed (e.g. the AI is busy): those stay yellow, the rest is done */ }
  }
  // Workday: tell the app the shape of fields still empty, so ones it can't handle can be fixed (no values)
  try {
    const empty = (await inPage(tab.id, () => window.__jobAppFill.emptyFieldReport())).flatMap((r) => r.result || []);
    if (empty.length) await api("/debug", { url: tab.url.split("?")[0], fields: empty });
  } catch (e) { /* only a report */ }
  // fields the site didn't take are yours too, not "filled"
  const byKey = Object.fromEntries(fields.map((f) => [f.key, f]));
  const left = new Set(res.unresolved.map((u) => u.key));
  for (const k of failed) if (!left.has(k) && byKey[k]) res.unresolved.push({ key: k, label: byKey[k].label, required: byKey[k].required });
  // What the app put in each field, so changes you make before submitting can be learned
  const mine = res.answers.filter((a) => a.kind !== "file" && !failed.has(a.key))
    .map((a) => ({ key: a.key, label: (byKey[a.key] || {}).label || "", source: a.source, kind: a.kind }));
  const after = Object.fromEntries((await readBack(tab.id, mine)).map((r) => [r.key, r.value]));
  const n = res.unresolved.length, need = res.unresolved.filter((u) => u.required).length;
  const ai = res.answers.filter((a) => a.source === "ai").length;
  const text = `Filled ${filled} field${filled === 1 ? "" : "s"}` + (kept ? `, kept ${kept} already filled` : "") +
    (ai ? `. ${ai} written by AI (purple): check them.` : ".") +
    (n ? ` ${n} need you (orange)${need ? `, ${need} required` : ""}: answer them on the page; they're remembered when you click "I submitted it".` : "");
  const cls = n ? "warn" : "ok";
  await saveTab(tab, { applicationId: res.application_id || (before && before.applicationId) || null, unresolved: res.unresolved,
    filled: mine, after, text, cls });
  const { tries = {} } = await chrome.storage.session.get("tries");
  await chrome.storage.session.set({ tries: { ...tries, [triesKey(tab)]: 99 } });  // filled: never again by itself
  return { text, cls, ok: true, need, applicationId: res.application_id || null };
}

// You pressed Submit on the site: learn your answers, then record it. Returns how many answers were learned.
async function markSubmitted(tab, applicationId) {
  const state = (await tabState(tab)) || { unresolved: [], filled: [], after: {} };
  // your answers to the orange questions, and any answer the app filled that you changed
  const learned = (await readBack(tab.id, state.unresolved)).map(({ label, value }) => ({ label, value }));
  const meta = Object.fromEntries(state.filled.map((f) => [f.key, f]));
  for (const r of await readBack(tab.id, state.filled)) {
    const m = meta[r.key];
    if (!m || (state.after[r.key] || "") === r.value) continue;
    if (m.source === "ai" && m.kind === "textarea") continue;  // essays are written per company, not reused
    learned.push({ label: r.label, value: r.value });
  }
  const id = state.applicationId || applicationId || null;
  if (learned.length) await api("/learn", { application_id: id, answers: learned });
  await api("/submitted", { application_id: id, url: tab.url, page_title: tab.title });
  await chrome.storage.session.remove(tabKey(tab.id));
  return learned.length;
}
