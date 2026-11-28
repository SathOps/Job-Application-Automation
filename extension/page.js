// Runs inside the job page (only when you click "Fill this page" in the extension popup).
// Reads the form, fills fields you're given answers for, and highlights the ones that need you.
// Deliberately has no code that submits a form, clicks a submit/next button or presses Enter.
(() => {
  if (window.__jobAppFill) return;

  const txt = (el) => (el?.innerText || el?.textContent || "").replace(/\s+/g, " ").trim();
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none";
  };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  // Many sites (SmartRecruiters, Workday…) build forms from web components whose inputs live inside shadow DOM,
  // where plain querySelectorAll can't see. These helpers look inside open shadow roots too.
  function deepAll(root, sel) {
    const out = [...root.querySelectorAll(sel)];
    for (const el of root.querySelectorAll("*")) if (el.shadowRoot) out.push(...deepAll(el.shadowRoot, sel));
    return out;
  }
  const deepOne = (root, sel) => deepAll(root, sel)[0] || null;
  function hosts(el) {  // the web components an element sits inside, innermost first
    const out = [];
    let h = el.getRootNode().host;
    while (h) { out.push(h); h = h.getRootNode().host; }
    return out;
  }
  const hostAttr = (el, name) => {
    for (const h of hosts(el)) { const v = h.getAttribute(name); if (v && v.trim()) return v.trim(); }
    return "";
  };
  const scope = (el) => { const r = el.getRootNode(); return r.querySelector ? r : document; };

  function pickRoot() {
    // An open dialog (e.g. LinkedIn Easy Apply) wins; otherwise the form with the most fields.
    const count = (r) => deepAll(r, "input,textarea,select").length;
    const dialogs = deepAll(document, '[role="dialog"], dialog[open]').filter((d) => visible(d) && count(d));
    if (dialogs.length) return dialogs[dialogs.length - 1];
    const forms = deepAll(document, "form").sort((a, b) => count(b) - count(a));
    return forms[0] && count(forms[0]) >= 2 ? forms[0] : document.body;
  }

  function questionBox(el) {
    for (const sel of [".application-question", '[class*="_fieldEntry"]', '[class*="fieldEntry"]', "fieldset",
      ".jobs-easy-apply-form-section__grouping", '[data-test-form-element]', ".form-group", ".field-wrapper",
      ".select__container", ".field", "li"]) {
      const box = el.closest(sel);
      if (box) return box;
    }
    return null;
  }

  // The heading of the block a field sits in ("Previous Education 2", "Class 12 details"), so repeated blocks with
  // the same labels (Year Of Passing, Percentage) can be told apart. Only used to recognise the block, never filled.
  function sectionOf(el) {
    const controls = "input, select, textarea";
    let node = el;
    for (let depth = 0; node && depth < 10; depth++) {
      let sib = node.previousElementSibling;
      for (let n = 0; sib && n < 4; n++, sib = sib.previousElementSibling) {
        if (depth < 2 || sib.matches("label") || sib.querySelector(controls)) continue;
        const buttons = [...sib.querySelectorAll("button, a")].map(txt);
        let t = txt(sib);
        for (const b of buttons) t = t.replace(b, "");
        t = t.replace(/\s+/g, " ").trim();
        if (t && t.length <= 60) return t;
      }
      node = node.parentElement || node.getRootNode()?.host || null;
    }
    return "";
  }

  function labelFor(el) {
    if (el.id) {
      const l = scope(el).querySelector(`label[for="${CSS.escape(el.id)}"]`) ||
        document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l && txt(l)) return txt(l);
    }
    const lb = el.getAttribute("aria-labelledby");
    if (lb) {
      const r = scope(el);
      const t = lb.split(/\s+/).map((i) => txt((r.getElementById && r.getElementById(i)) || document.getElementById(i)))
        .join(" ").trim();
      if (t) return t;
    }
    if (el.getAttribute("aria-label")) return el.getAttribute("aria-label").trim();
    // web components keep the label on the component: <spl-input label="First name">
    const hl = hostAttr(el, "label") || hostAttr(el, "splarialabel") || hostAttr(el, "arialabel");
    if (hl) return hl;
    const wrap = el.closest("label");
    if (wrap && txt(wrap)) return txt(wrap);
    const box = questionBox(el);
    if (box) {
      const l = box.querySelector(".application-label, label, legend, .text, [class*='label']");
      if (l && txt(l)) return txt(l);
    }
    return el.placeholder || el.name || "";
  }

  // A label of its own (not just its placeholder / "Search…" aria-label): a question, not a dropdown's filter box
  function ownLabel(el) {
    const l = labelFor(el);
    const ph = `${el.placeholder || ""}|${el.getAttribute("aria-label") || ""}|${el.name || ""}`.toLowerCase();
    return !!l && !ph.split("|").includes(l.toLowerCase()) && !/^search\b/i.test(l);
  }

  function groupLabel(el) {
    const fs = el.closest("fieldset");
    if (fs) {
      const lg = fs.querySelector("legend");
      if (lg && txt(lg)) return txt(lg);
    }
    const box = questionBox(el);
    if (box) {
      for (const sel of [".application-label .text", ".application-label", "legend", '[class*="question"]',
        "label:not([for])", '[class*="label"]', "span[aria-hidden='true']"]) {
        const l = [...box.querySelectorAll(sel)].find((x) => !x.contains(el) && txt(x));
        if (l) return txt(l);
      }
    }
    return el.name || "";
  }

  function optionLabel(el) {
    if (el.id) {
      const l = scope(el).querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l && txt(l)) return txt(l);
    }
    const wrap = el.closest("label");
    if (wrap && txt(wrap)) return txt(wrap);
    const sib = el.nextElementSibling;
    if (sib && txt(sib)) return txt(sib);
    return el.value || "";
  }

  const isRequired = (el, label) =>
    el.required || el.getAttribute("aria-required") === "true" || !!el.closest('fieldset[aria-required="true"]') ||
    hosts(el).slice(0, 2).some((h) => h.hasAttribute("required")) ||
    /[*✱]\s*$/.test(label) || !!questionBox(el)?.querySelector(".required, [class*='required']");

  let counter = 0;
  const mark = (el) => {
    if (!el.dataset.jaFill) el.dataset.jaFill = `f${++counter}${Math.floor(Math.random() * 1e5)}`;
    return el.dataset.jaFill;
  };
  const byKey = (k) => deepOne(document, `[data-ja-fill="${CSS.escape(k)}"]`);

  function scan() {
    const root = pickRoot();
    const out = [];
    const groups = {};
    for (const el of deepAll(root, "input, textarea, select")) {
      const type = (el.type || el.tagName).toLowerCase();
      if (["hidden", "submit", "button", "image", "reset", "search", "password"].includes(type)) continue;
      // search boxes INSIDE a dropdown's popup (the phone country picker's filter, a list's filter box) belong to
      // that dropdown, not to a question: skipped. A search box with its own question label ("Skills: Search and
      // add your skills") IS the question: it's kept and filled like a multi-pick dropdown.
      const searchy = el.getAttribute("role") !== "combobox" && (
        /\bsearch|type to (search|filter)|^filter\b/i.test(`${el.getAttribute("aria-label") || ""} ${el.placeholder || ""}`) ||
        /search/i.test(typeof el.className === "string" ? el.className : ""));
      const inPopup = !!el.closest('[role="listbox"], [role="menu"], [role="dialog"] [role="listbox"], [class*="dropdown-menu" i], ' +
        '[class*="select-menu" i], [class*="menu-list" i], [class*="multiselect__content" i], [class*="search-box" i], ' +
        '[class*="searchbox" i], [class*="select-search" i]');
      if (inPopup && el.getAttribute("role") !== "combobox") continue;
      if (searchy && !ownLabel(el)) continue;
      if (hosts(el).some((h) => /apply-with-resume|autofill/i.test(h.getAttribute("data-test") || ""))) continue;
      if (el.id && (el.id.startsWith("iti-") || el.id.startsWith("g-recaptcha"))) continue;
      if (el.name && /recaptcha|captcha|csrf|token/i.test(el.name)) continue;
      if (type !== "file" && type !== "radio" && type !== "checkbox" && el.getAttribute("role") !== "combobox" &&
          (el.getAttribute("aria-hidden") === "true" || el.tabIndex === -1 || getComputedStyle(el).opacity === "0")) continue;
      if (type !== "file" && type !== "radio" && type !== "checkbox" && !visible(el)) continue;
      if (type === "radio" || type === "checkbox") {
        const gk = el.name || el.closest("fieldset")?.id || mark(el);
        (groups[gk] = groups[gk] || []).push(el);
        continue;
      }
      let label = labelFor(el);
      if (type === "file" && /choose a file|drop/i.test(label)) {
        label = /cover/i.test(hosts(el).map((h) => h.getAttribute("data-test") || "").join(" ")) ? "Cover letter" : "Resume";
      }
      // typeahead boxes (Wellfound's location, city / school pickers) are dropdowns too: type, then pick a suggestion
      const combo = searchy || el.getAttribute("role") === "combobox" || hostAttr(el, "ariarole") === "combobox" ||
        (el.tagName === "INPUT" && (/^(list|both)$/i.test(el.getAttribute("aria-autocomplete") || "") ||
          el.getAttribute("aria-haspopup") === "listbox" || /^react-select-/.test(el.id || "")));
      out.push({
        key: mark(el), label, name: el.name || null, id: el.id || null,
        kind: combo ? "combobox" : el.tagName === "SELECT" ? "select"
          : el.tagName === "TEXTAREA" ? "textarea" : type,
        required: isRequired(el, label),
        options: el.tagName === "SELECT"
          ? [...el.options].map((o) => o.text.trim()).filter((t) => t && !/^(select|choose|please select|--)/i.test(t)) : [],
        maxlength: el.maxLength > 0 ? el.maxLength : null,
        section: sectionOf(el),
        current: el.tagName === "SELECT" ? (el.selectedIndex > 0 ? el.options[el.selectedIndex].text.trim().slice(0, 200) : "")
          : type === "file" ? "" : (el.value || "").slice(0, 80),
        filled: type === "file" ? !!el.files?.length
          : el.tagName === "SELECT" ? el.selectedIndex > 0
          : !!(el.value && el.value.trim()),
      });
    }
    for (const els of Object.values(groups)) {
      const first = els[0];
      const single = els.length === 1 && first.type === "checkbox";
      const label = single ? optionLabel(first) : groupLabel(first);
      out.push({
        key: mark(first), label, name: first.name || null, id: first.id || null,
        kind: single ? "checkbox" : first.type === "radio" ? "radio" : "checkbox_group",
        required: els.some((e) => isRequired(e, label)),
        options: single ? [] : els.map(optionLabel), option_keys: els.map(mark), maxlength: null,
        section: sectionOf(first), current: els.filter((e) => e.checked).map(optionLabel).join("; ").slice(0, 200),
        filled: els.some((e) => e.checked),
      });
    }
    return out;
  }

  function setNative(el, value, blur = true) {
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype
      : el.tagName === "SELECT" ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, value);
    // composed: the events also reach the web component around the input (shadow DOM)
    el.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
    el.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
    if (blur) el.dispatchEvent(new Event("blur", { bubbles: true, composed: true }));
  }

  const norm = (s) => (s || "").toLowerCase().replace(/[^a-z0-9+]+/g, " ").trim();

  // dropdown entries on sites that don't mark them role="option" (react-select, plain autocomplete lists)
  const LOOSE_OPTIONS = '[id*="-option-"], [class*="__option"], [role="listbox"] li, ' +
    'ul[class*="suggest" i] li, ul[class*="autocomplete" i] li, ul[class*="results" i] li';

  // The options of the list that belongs to THIS field. Another dropdown left open further down the
  // page must never be picked from (that is how a location got an option from the role list).
  function optionsFor(el) {
    let opts = [...new Set([...deepAll(document, '[role="option"]'), ...deepAll(document, LOOSE_OPTIONS)])]
      .filter((o) => visible(o) && txt(o) && o.getAttribute("aria-disabled") !== "true");
    opts = opts.filter((o) => !opts.some((p) => p !== o && o.contains(p)));  // the entries, not a group around them
    if (!opts.length) return [];
    // 1. the list the field says it controls
    const owners = [el, el.closest('[role="combobox"]'), ...hosts(el)].filter(Boolean);
    const ids = owners.flatMap((x) => `${x.getAttribute("aria-controls") || ""} ${x.getAttribute("aria-owns") || ""}`
      .split(/\s+/)).filter(Boolean);
    for (const id of ids) {
      const list = (scope(el).getElementById ? scope(el).getElementById(id) : null) || document.getElementById(id);
      const mine = list ? opts.filter((o) => list.contains(o)) : [];
      if (mine.length) return mine;
    }
    // 2. otherwise the list drawn right next to the field
    const anchor = visible(el) ? el : hosts(el).find(visible) || el;
    const r = anchor.getBoundingClientRect();
    const lists = new Map();
    for (const o of opts) {
      let g = o.closest('[role="listbox"]');
      if (!g) {  // grouped lists (a heading per category): use the outermost list
        g = o.parentElement;
        for (let up = g?.parentElement?.closest("ul,ol"); up; up = up.parentElement?.closest("ul,ol")) g = up;
      }
      if (!lists.has(g)) lists.set(g, []);
      lists.get(g).push(o);
    }
    let best = [], bestGap = Infinity;
    for (const [g, os] of lists) {
      const b = (g || os[0]).getBoundingClientRect();
      if (b.right < r.left - 40 || b.left > r.right + 40) continue;  // not under/over this field
      const gap = b.top >= r.top ? Math.max(0, b.top - r.bottom) : Math.max(0, r.top - b.bottom);
      if (gap < bestGap) { best = os; bestGap = gap; }
    }
    return bestGap <= 400 ? best : [];
  }

  function bestOption(opts, wants) {
    for (const w of wants) {
      const pick = opts.find((o) => norm(txt(o)) === w) || opts.find((o) => norm(txt(o)).startsWith(w)) ||
        opts.find((o) => new RegExp(`(^| )${w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}( |$)`).test(norm(txt(o))));
      if (pick) return pick;
    }
    return null;
  }

  // Open a dropdown's list the way a person does. React-select (Wellfound) ignores a plain click: it opens on
  // mouse-down on its control, or the down-arrow key. Never Enter.
  function openList(el) {
    el.focus();
    el.click();
    // once, on the box itself: it bubbles to the control (a second one on the control would close the list again)
    el.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true, composed: true, button: 0 }));
  }
  function nudgeList(el) {
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", code: "ArrowDown", keyCode: 40, bubbles: true, composed: true }));
  }

  async function fillCombobox(el, v) {
    openList(el);
    if (v.type) setNative(el, v.type, false);
    let typed = v.type ? norm(v.type) : "";
    const wants = (v.want || []).map(norm).filter(Boolean);
    for (let i = 0; i < 16; i++) {
      await sleep(250);
      let opts = optionsFor(el);
      // after typing, wait for results that match what was typed (search lists load a moment later)
      if (typed) opts = opts.filter((o) => norm(txt(o)).includes(typed.split(" ")[0]));
      if (!opts.length) {
        if (!typed && i === 1) nudgeList(el);  // a list that opens on the down-arrow key
        // some dropdowns (SmartRecruiters, Workday) only list options once you type: type the first wanted answer
        if (!typed && i >= 3 && wants.length) {
          const first = String(v.want[0]).split(/[ (/,]/)[0];
          typed = norm(first);
          setNative(el, first, false);
        }
        continue;
      }
      let pick = bestOption(opts, wants);
      if (!pick && v.type) pick = opts.find((o) => norm(txt(o)).startsWith(typed)) || opts[0];
      if (pick) {
        pick.click();
        if (v.multi) return await pickMore(el, wants, [txt(pick)]);
        return txt(pick);
      }
      break;
    }
    if (typed) setNative(el, "", false);  // don't leave a half-typed search behind
    el.blur();  // close a list with no usable answer, so it can't cover the next question
    return null;
  }

  // What a dropdown actually offers, so the app can choose among the real options (a second look).
  async function peekOptions(el) {
    openList(el);
    let texts = [];
    for (let i = 0; i < 6 && !texts.length; i++) {
      await sleep(250);
      if (i === 1 && !optionsFor(el).length) nudgeList(el);
      texts = [...new Set(optionsFor(el).map((o) => txt(o)).filter((t) => t && t.length <= 150))].slice(0, 60);
    }
    el.blur();
    return texts;
  }

  // Multi-select lists (skills): keep choosing listed options that match, best first, up to 6 in all.
  async function pickMore(el, wants, picked) {
    const done = new Set(picked.map(norm));
    const fresh = (o) => !done.has(norm(txt(o))) && o.getAttribute("aria-selected") !== "true";
    for (const w of wants) {
      if (done.size >= 10) break;
      if ([...done].some((d) => d === w || d.startsWith(`${w} `))) continue;
      await sleep(200);
      let opts = optionsFor(el);
      if (!opts.length) { el.click(); await sleep(250); opts = optionsFor(el); }  // some lists close after each pick
      let pick = bestOption(opts.filter(fresh), [w]);
      if (!pick) {
        // search-as-you-type pickers ("Search and add your skills"): type this one and wait for its suggestions
        el.focus();
        setNative(el, w, false);
        for (let i = 0; i < 8 && !pick; i++) {
          await sleep(250);
          pick = bestOption(optionsFor(el).filter(fresh), [w]);
        }
      }
      if (pick) { done.add(norm(txt(pick))); pick.click(); await sleep(200); }
      if (el.value) setNative(el, "", false);  // never leave a half-typed search behind
    }
    el.blur();
    return [...done].join(", ");
  }

  // A plain text box that turns out to be a search-as-you-type field (city, company, school):
  // choose the suggestion that matches the answer, so the site actually takes it.
  async function pickSuggestion(el, value) {
    const want = norm(value);
    if (!want || el.tagName !== "INPUT" || !["text", "search"].includes(el.type)) return;
    const hinted = ["aria-autocomplete", "aria-haspopup", "aria-controls", "aria-expanded", "list"]
      .some((a) => el.hasAttribute(a)) || el.getAttribute("autocomplete") === "off";
    for (let i = 0; i < (hinted ? 6 : 2); i++) {
      await sleep(200);
      const opts = optionsFor(el).filter((o) => norm(txt(o)).includes(want.split(" ")[0]));
      if (!opts.length) continue;
      const pick = bestOption(opts, [want]) || opts.find((o) => want.startsWith(norm(txt(o))));
      if (pick) pick.click();
      return;
    }
  }

  async function fill({ answers, unresolved, fields, resume }) {
    const byField = Object.fromEntries((fields || []).map((f) => [f.key, f]));
    let filled = 0, kept = 0, failed = [];
    for (const a of answers) {
      const el = byKey(a.key);
      if (!el) continue;
      const f = byField[a.key] || {};
      try {
        if (a.kind === "file") {
          if (el.files?.length) { kept++; continue; }
          if (!resume || resume.name !== a.resume) continue;
          const bytes = Uint8Array.from(atob(resume.b64), (c) => c.charCodeAt(0));
          const dt = new DataTransfer();
          dt.items.add(new File([bytes], resume.name, { type: "application/pdf" }));
          el.files = dt.files;
          el.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
          el.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
          filled++;
        } else if (a.kind === "checkbox") {
          // only ever ticks: a box you (or the site) already ticked is never unticked (an "optional, leave it" answer
          // once unticked Unstop's consent box)
          if (a.value && !el.checked) el.click();
          filled++;
        } else if (a.kind === "radio" || a.kind === "checkbox_group") {
          if (f.filled) { kept++; continue; }
          const wanted = Array.isArray(a.value) ? a.value : [a.value];
          (f.option_keys || []).forEach((k, i) => {
            const opt = byKey(k);
            if (opt && wanted.includes(f.options[i]) && !opt.checked) opt.click();
          });
          filled++;
        } else if (a.kind === "select") {
          if (f.filled) { kept++; continue; }
          const idx = [...el.options].findIndex((o) => o.text.trim() === a.value);
          if (idx >= 0) { setNative(el, el.options[idx].value); filled++; } else failed.push(a.key);
        } else if (a.kind === "combobox") {
          if (f.filled) { kept++; continue; }
          (await fillCombobox(el, a.value)) ? filled++ : failed.push(a.key);
        } else {
          if (f.filled) { kept++; continue; }   // keep what the site pre-filled from your profile
          let v = String(a.value ?? "");
          if (f.maxlength && v.length > f.maxlength) v = v.slice(0, f.maxlength);
          setNative(el, v, false);
          await pickSuggestion(el, v);
          el.dispatchEvent(new Event("blur", { bubbles: true, composed: true }));
          filled++;
        }
        el.style.outline = a.source === "ai" ? "2px solid #8b5cf6" : "2px solid #22c55e";
        el.title = a.source === "ai" ? "Written by AI from your profile: check it" : "Filled by Job Applications";
      } catch (e) {
        failed.push(a.key);
      }
    }
    // dropdowns with no usable answer: report the options they really have, so the app can choose and fill again
    const seen = {};
    for (const k of [...failed, ...(unresolved || []).map((u) => u.key)]) {
      const el = byKey(k);
      if (!el || (byField[k] || {}).kind !== "combobox" || (byField[k] || {}).filled || seen[k]) continue;
      try { const t = await peekOptions(el); if (t.length) seen[k] = t; } catch (e) { /* leave it to you */ }
    }
    for (const u of [...(unresolved || []), ...failed.map((k) => ({ key: k }))]) {
      const el = byKey(u.key);
      if (el && !(byField[u.key] || {}).filled) {
        el.style.outline = "3px solid #f59e0b";
        el.title = "Needs you: the app has no saved answer for this yet";
      }
    }
    return { filled, kept, failed: failed.length, failedKeys: failed, seen };
  }

  const isCombo = (el) => el.getAttribute("role") === "combobox" || hostAttr(el, "ariarole") === "combobox" ||
    /^(list|both)$/i.test(el.getAttribute("aria-autocomplete") || "");

  // The choice a custom dropdown shows (React-style selects clear their input and draw the choice next to it)
  function shownChoice(el) {
    let box = el.parentElement;
    for (let i = 0; i < 4 && box; i++, box = box.parentElement) {
      if (box.querySelector("label, h1, h2, h3, h4, legend") || box.querySelectorAll("input, select, textarea").length > 1) break;
      const t = txt(box);
      if (t && t.length <= 150) return t;
    }
    return "";
  }

  function readValues(keys) {
    // Your answers to the questions the app didn't know, so it can remember them.
    return keys.map((k) => {
      const el = byKey(k.key);
      if (!el) return null;
      let value = "";
      if (el.type === "radio" || el.type === "checkbox") {
        const group = el.name ? deepAll(document, `input[name="${CSS.escape(el.name)}"]`) : [el];
        value = group.filter((g) => g.checked).map(optionLabel).join("; ");
      } else if (el.tagName === "SELECT") {
        value = el.selectedIndex > 0 ? el.options[el.selectedIndex].text.trim() : "";
      } else if (el.type !== "file") {
        value = (el.value || "").trim() || (isCombo(el) ? shownChoice(el) : "");
      }
      return value ? { key: k.key, label: k.label, value } : null;
    }).filter(Boolean);
  }

  window.__jobAppFill = { scan, fill, readValues, pageText: () => (document.body?.innerText || "").slice(0, 20000) };
})();
