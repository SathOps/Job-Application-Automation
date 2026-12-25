// Runs inside the job page (only when you click "Fill this page" in the extension popup).
// Reads the form, fills fields you're given answers for, and highlights the ones that need you.
// Deliberately has no code that submits a form or clicks a submit/next button. The only buttons it presses are
// dropdowns, Ashby's Yes / No answer buttons and Workday's "Add" / "Add Another" (to make room for your jobs, degree and languages); the only Enter
// it sends is a synthetic one in a Workday search box, which runs that box's search and can't submit anything.
(() => {
  if (window.__jobAppFill) return;

  const txt = (el) => (el?.innerText || el?.textContent || "").replace(/\s+/g, " ").trim();
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none";
  };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const WORKDAY = /myworkdayjobs|workday/i.test(location.hostname);
  // Keka (Indian companies' careers pages). Its job / education rows are named "ExperienceDetails[0].companyName".
  const KEKA = /\.keka\.com$/i.test(location.hostname) || !!document.querySelector("#jobApplicationForm #imgCaptcha");
  const kekaRow = (el) => KEKA ? /^(Experience|Education)Details\[(\d+)\]\.(\w+)/.exec(el.name || "") : null;
  // Its screening questions are named "screeningQuestions.<id>.answer" (a "select all" list: "….multipleAnswers.Option 0",
  // one name per box). The question is a plain label above the choices, tied to nothing: read as "Yes / No" with no
  // question, it was a blind guess (2026-12-20).
  const kekaAsk = (el) => KEKA ? (/^screeningQuestions\.([\w-]+)\./.exec(el.name || "") || [])[1] || "" : "";
  const kekaQuestion = (el) => {
    const id = kekaAsk(el);
    for (let n = id ? el.parentElement : null; n && n !== document.body; n = n.parentElement) {
      const asked = [...n.querySelectorAll('[name^="screeningQuestions."]')];
      if (asked.some((x) => kekaAsk(x) !== id)) return "";  // another question starts here
      const l = [...n.querySelectorAll("label")].find((x) => !x.classList.contains("error") && !x.matches(".form-check-label") &&
        !x.querySelector("input, select, textarea") && txt(x));
      if (l) return txt(l);
    }
    return "";
  };
  const kekaDate = (el) => KEKA && el.tagName === "INPUT" && /dateOf/i.test(el.name || "");
  // its boxes: "April 2026" in the rows, DD-MM-YYYY for a date of birth
  const kekaDateValue = (el, v) => {
    const m = /^(\d\d)\/(\d{4})$/.exec(v);
    if (m && kekaRow(el)) return new Date(Number(m[2]), Number(m[1]) - 1, 1).toLocaleString("en-US", { month: "long" }) + ` ${m[2]}`;
    return v.replace(/^(\d\d)\/(\d\d)\/(\d{4})$/, "$1-$2-$3").replace(/^(\d{4})-(\d\d)-(\d\d)$/, "$3-$2-$1");
  };
  // Workday's dropdowns are buttons ("Select One") that open a list
  const DROP_BUTTONS = 'button[aria-haspopup="listbox"]';
  const isDropButton = (el) => el.tagName === "BUTTON" && el.getAttribute("aria-haspopup") === "listbox";
  const buttonChoice = (el) => { const t = txt(el); return /^(select one|select|choose)$/i.test(t) ? "" : t; };
  // Ashby asks Yes / No questions with two buttons (and a hidden tick box behind them): one question, two options.
  // Only a box with exactly a "Yes" and a "No" that are pressed or not counts, never any other button.
  const YES_NO_BOX = '[class*="yesno" i]';
  const yesNoButtons = (box) => {
    const bs = [...box.querySelectorAll("button[aria-pressed]")];
    return bs.length === 2 && box.querySelectorAll("button").length === 2 && /^yes$/i.test(txt(bs[0])) && /^no$/i.test(txt(bs[1])) ? bs : [];
  };
  const yesNoBox = (el) => el.parentElement?.closest(YES_NO_BOX) || null;  // from the parent: the buttons' own class says "yesno" too
  const isYesNo = (el) => el.tagName === "BUTTON" && el.hasAttribute("aria-pressed") && !!yesNoBox(el);
  const isOn = (el) => isYesNo(el) ? el.getAttribute("aria-pressed") === "true" : !!el.checked;
  // Ashby's date box (a calendar opens under it): takes MM/DD/YYYY
  const isPickDate = (el) => el.tagName === "INPUT" && !!el.closest(".react-datepicker__input-container");
  // Workday dates: separate Month / Day / Year boxes under one "From" / "To" label
  // what an empty date box shows as its own value on some sites ("MM", "YYYY"): not an answer
  const PLACEHOLDER_VALUE = /^\s*(mm|dd|yyyy|yy|m|d|y|mm\/yyyy|mm\/dd\/yyyy|dd\/mm\/yyyy)\s*$/i;
  const realValue = (el) => { const v = (el.value || "").trim(); return PLACEHOLDER_VALUE.test(v) ? "" : v; };
  // a Workday date box counts as filled only when Workday took the value (aria-valuenow), not when it just shows it
  const answered = (el) => el.getAttribute("role") === "spinbutton" && el.hasAttribute("aria-valuenow")
    ? !!(el.getAttribute("aria-valuenow") || "").trim() : !!realValue(el);
  const datePart = (el) => {
    const a = `${el.getAttribute("aria-label") || ""} ${el.getAttribute("data-automation-id") || ""}`;
    if (el.getAttribute("role") !== "spinbutton" && !/dateSection/i.test(a)) return "";
    return /month/i.test(a) ? "Month" : /year/i.test(a) ? "Year" : /day/i.test(a) ? "Day" : "";
  };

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
    const count = (r) => deepAll(r, `input,textarea,select,${DROP_BUTTONS}`).length;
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
    const row = kekaRow(el);
    if (row) return `${row[1] === "Experience" ? "Work Experience" : "Education"} ${Number(row[2]) + 1}`;
    const controls = `input, select, textarea, ${DROP_BUTTONS}`;  // another question is never this one's heading
    // Ashby's education history: School / Degree / Start Date … of one entry belong together
    const edu = el.closest(".ashby-application-form-input-education-entry");
    if (edu) return `Education ${deepAll(document, ".ashby-application-form-input-education-entry").indexOf(edu) + 1}`;
    // Workday: each added block is a group labelled by its numbered heading ("Work Experience 2")
    for (let g = el.closest('[role="group"][aria-labelledby]'); g; g = g.parentElement?.closest('[role="group"][aria-labelledby]')) {
      const t = g.getAttribute("aria-labelledby").split(/\s+/).map((i) => txt(document.getElementById(i))).join(" ").trim();
      if (t && t.length <= 60 && /\d$/.test(t) && !/current value|\d+\/\d+$/i.test(t)) return t;
    }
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

  // The name of the date field a Month / Year box belongs to ("From", "To (Actual or Expected)"). Workday puts it on
  // the group around the boxes (aria-labelledby), not on a <label> next to them.
  function dateFieldName(el) {
    const clean = (t) => (t || "").replace(/[*✱]\s*$/, "").replace(/\s+/g, " ").trim();
    // Workday: the form field's own label ("From*"); its date group is labelled "current value is MM/YYYY", which
    // only screen readers see (2026-12-05, HP's form)
    const own = el.closest('[data-automation-id^="formField"]')?.querySelector("label, legend");
    if (own && txt(own) && !own.contains(el)) return clean(txt(own));
    for (let g = el.closest('[role="group"][aria-labelledby]'); g; g = g.parentElement?.closest('[role="group"][aria-labelledby]')) {
      const t = clean(g.getAttribute("aria-labelledby").split(/\s+/).map((i) => txt(document.getElementById(i))).join(" "));
      if (t && t.length <= 60 && !/\d$/.test(t) && !/current value|mm\/|yyyy/i.test(t)) return t;  // not a block heading
    }
    const ff = el.closest('[data-automation-id^="formField"]');
    let n = ff || el.parentElement;
    for (let d = 0; n && d < 6; d++, n = n.parentElement) {
      const l = [...n.querySelectorAll("label, legend")].find((x) => !x.contains(el) && txt(x) && !x.querySelector("input"));
      if (l) return clean(txt(l));
      if (ff) break;
    }
    return "";
  }

  function labelFor(el) {
    const asked = kekaQuestion(el);
    if (asked) return asked;
    const part = datePart(el);
    if (part) {  // "From Month", "To (Actual or Expected) Year"
      const name = dateFieldName(el);
      if (name) return `${name} ${part}`;
    }
    if (el.id) {
      const l = scope(el).querySelector(`label[for="${CSS.escape(el.id)}"]`) ||
        document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l && txt(l)) return txt(l);
    }
    // a label that names the box around the control (Ashby's Start Date: a Month and a Year list in one named box)
    for (let n = el.parentElement, d = 0; n && d < 4; d++, n = n.parentElement) {
      const l = n.id && scope(el).querySelector(`label[for="${CSS.escape(n.id)}"]`);
      if (!l || l.contains(el) || !txt(l)) continue;
      const unit = el.tagName === "SELECT" && /^\W*(month|year|day)\b/i.exec(el.options[0]?.text || "");
      return unit ? `${txt(l).replace(/[*✱]\s*$/, "").trim()} ${unit[1][0].toUpperCase()}${unit[1].slice(1).toLowerCase()}` : txt(l);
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
    if (wrap && txt(wrap)) {
      const own = wrap.querySelector(".application-label");  // Lever: the question, without its list of options
      if (own && !own.contains(el) && txt(own)) return txt(own);
      if (el.tagName !== "SELECT") return txt(wrap);
      const copy = wrap.cloneNode(true);
      copy.querySelectorAll("select, ul, script, style").forEach((x) => x.remove());
      const t = (copy.textContent || "").replace(/\s+/g, " ").trim();
      if (t) return t;
    }
    const box = questionBox(el);
    if (box) {
      const l = box.querySelector(".application-label, label, legend, .text, [class*='label']");
      if (l && txt(l)) return txt(l);
    }
    return el.placeholder || el.name || "";
  }

  // A dropdown button's question. Workday's "Application Questions" put the question in rich text above the button,
  // not in a <label>, and the button only calls itself "Select One Required" (Micron, 2026-12-19): then the text of
  // the smallest box around this one control is its question, or the text right before that box.
  const dropName = (t) => (t || "").replace(/(\s*(select one|required|\*))+\s*$/i, "").trim();
  function dropLabel(el) {
    const own = dropName(labelFor(el));
    if (own && !/^(select|choose|search)$/i.test(own)) return own;
    const others = (n) => [...n.querySelectorAll(`input, textarea, select, ${DROP_BUTTONS}`)]
      .some((c) => c !== el && !el.contains(c) && visible(c));
    const words = (n) => {
      const w = document.createTreeWalker(n, NodeFilter.SHOW_TEXT);
      const out = [];
      for (let t = w.nextNode(); t; t = w.nextNode()) {
        const p = t.parentElement;
        if (!p || el.contains(p) || p.closest('script, style, button, [role="alert"], [role="listbox"], [data-automation-id*="error" i]')) continue;
        out.push(t.data);
      }
      return dropName(out.join(" ").replace(/\s+/g, " ").trim());
    };
    for (let node = el, d = 0; node.parentElement && d < 10; d++, node = node.parentElement) {
      const up = node.parentElement;
      if (others(up) || up === document.body) {  // other questions start here: only what stands right before this one
        for (let sib = node.previousElementSibling; sib; sib = sib.previousElementSibling) {
          if (sib.matches("input, textarea, select, button") || others(sib)) return "";
          const t = words(sib);
          if (t) return t.slice(0, 1500);
        }
        return "";
      }
      const t = words(up);
      if (t) return t.slice(0, 1500);
    }
    return "";
  }

  // A label of its own (not just its placeholder / "Search…" aria-label): a question, not a dropdown's filter box
  function ownLabel(el) {
    const l = labelFor(el);
    const ph = `${el.placeholder || ""}|${el.getAttribute("aria-label") || ""}|${el.name || ""}`.toLowerCase();
    return !!l && !ph.split("|").includes(l.toLowerCase()) && !/^search\b/i.test(l);
  }

  // A search box with no label of its own ("Search") under a heading like "Skills" (Workday): the heading is its
  // question. Only short headings that name a pickable list count, so a dropdown's own filter box stays skipped.
  const HEADED = /skill|field of study|major|discipline|degree|school|universit|language|certif/i;
  function headingLabel(el) {
    let node = el;
    for (let depth = 0; node && depth < 8; depth++) {
      for (let sib = node.previousElementSibling, n = 0; sib && n < 4; n++, sib = sib.previousElementSibling) {
        if (sib.querySelector("input, select, textarea, button")) continue;
        const h = sib.matches('h1, h2, h3, h4, h5, h6, [role="heading"], label, legend') ? sib
          : sib.querySelector('h1, h2, h3, h4, h5, h6, [role="heading"], label, legend');
        const t = h ? txt(h) : "";
        if (t && t.length <= 60) return HEADED.test(t) ? t : "";
      }
      node = node.parentElement || node.getRootNode()?.host || null;
    }
    return "";
  }

  function groupLabel(el) {
    const asked = kekaQuestion(el);
    if (asked) return asked;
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
      const headed = searchy && !ownLabel(el) ? headingLabel(el) : "";
      if (searchy && !ownLabel(el) && !headed) continue;
      if (hosts(el).some((h) => /apply-with-resume|autofill/i.test(h.getAttribute("data-test") || ""))) continue;
      if (el.id && (el.id.startsWith("iti-") || el.id.startsWith("g-recaptcha"))) continue;
      if (el.name && /recaptcha|captcha|csrf|token/i.test(el.name)) continue;
      if (type !== "file" && type !== "radio" && type !== "checkbox" && el.getAttribute("role") !== "combobox" &&
          (el.getAttribute("aria-hidden") === "true" || (el.tabIndex === -1 && !datePart(el)) ||
           getComputedStyle(el).opacity === "0")) continue;
      if (type !== "file" && type !== "radio" && type !== "checkbox" && !visible(el)) continue;
      if (type === "text" && el.readOnly && el.value && !kekaDate(el) && !isPickDate(el)) continue;  // a fixed word ("Years", "INR")
      if (type === "radio" || type === "checkbox") {
        const yn = type === "checkbox" && el.closest(YES_NO_BOX);
        if (yn && yesNoButtons(yn).length) continue;  // the tick box behind Yes / No buttons: read below
        // Ashby's "select all that apply" names each box after its own option: the set around them is the question
        const set = type === "checkbox" ? el.closest("fieldset") : null;
        const all = set ? [...set.querySelectorAll('input[type="checkbox"]')] : [];
        const gk = all.length > 1 && all.every((c) => c.name && norm(c.name) === norm(optionLabel(c))) ? `set:${mark(set)}`
          : kekaAsk(el) || el.name || el.closest("fieldset")?.id || mark(el);
        (groups[gk] = groups[gk] || []).push(el);
        continue;
      }
      let label = headed || labelFor(el);
      // one box for a whole date ("MM/YYYY"): tell the app the format it wants
      const fmt = (el.placeholder || "").trim();
      if (type !== "file" && /^(mm|dd|yyyy|yy)([\/.\-](mm|dd|yyyy|yy))+$/i.test(fmt) && !label.includes(fmt)) label = `${label} (${fmt})`;
      const row = kekaRow(el);
      if (row && /^dateOf/.test(row[3])) label = /joining/i.test(row[3]) ? "From (MM/YYYY)" : "To (MM/YYYY)";
      if (KEKA && /^workExperience\./.test(el.name || "")) label = `Total work experience (${el.name.split(".")[1]})${isRequired(el, label) ? " *" : ""}`;
      if (type === "file") {
        // Greenhouse's newer form labels both upload boxes "Attach": the box's id / name / own heading says which
        const which = `${el.id} ${el.name} ${el.getAttribute("aria-label") || ""} ${el.getAttribute("aria-labelledby") || ""} ` +
          hosts(el).map((h) => h.getAttribute("data-test") || "").join(" ");
        if (/cover/i.test(which) || /cover/i.test(label)) label = "Cover letter";
        else if (/choose a file|drop|^attach|upload|^$/i.test(label)) label = "Resume";
      }
      // typeahead boxes (Wellfound's location, city / school pickers) are dropdowns too: type, then pick a suggestion
      const combo = searchy || el.getAttribute("role") === "combobox" || hostAttr(el, "ariarole") === "combobox" ||
        (el.tagName === "INPUT" && (/^(list|both)$/i.test(el.getAttribute("aria-autocomplete") || "") ||
          el.getAttribute("aria-haspopup") === "listbox" || /^react-select-/.test(el.id || "")));
      out.push({
        key: mark(el), label, name: el.name || null, id: el.id || null,
        kind: combo ? "combobox" : el.tagName === "SELECT" ? "select"
          : el.tagName === "TEXTAREA" ? "textarea" : isPickDate(el) ? "date"
          : /\.amount$/i.test(el.name || "") ? "number" : type,  // an amount box takes digits only
        required: isRequired(el, label),
        options: el.tagName === "SELECT"
          ? [...el.options].map((o) => o.text.trim()).filter((t) => t && !/^(select|choose|please select|--)/i.test(t)) : [],
        maxlength: el.maxLength > 0 ? el.maxLength : null,
        section: sectionOf(el),
        current: el.tagName === "SELECT" ? (el.selectedIndex > 0 ? el.options[el.selectedIndex].text.trim().slice(0, 200) : "")
          : type === "file" ? "" : realValue(el).slice(0, 80),
        filled: type === "file" ? !!el.files?.length
          : el.tagName === "SELECT" ? el.selectedIndex > 0
          : answered(el),
      });
    }
    for (const el of deepAll(root, DROP_BUTTONS)) {
      if (!visible(el) || el.closest('[role="listbox"], [role="menu"]')) continue;
      const label = dropLabel(el);
      if (!label) continue;
      const current = buttonChoice(el);
      out.push({
        key: mark(el), label, name: null, id: el.id || null, kind: "combobox",
        required: isRequired(el, labelFor(el)) || /\brequired\s*$/i.test(el.getAttribute("aria-label") || ""),
        options: [], maxlength: null, section: sectionOf(el), current: current.slice(0, 200), filled: !!current,
      });
    }
    for (const box of deepAll(root, YES_NO_BOX)) {
      const bs = yesNoButtons(box);
      if (!bs.length || !visible(box)) continue;
      const label = groupLabel(bs[0]);
      if (!label) continue;
      out.push({
        key: mark(bs[0]), label, name: null, id: null, kind: "radio", required: isRequired(bs[0], label),
        options: bs.map(txt), option_keys: bs.map(mark), maxlength: null, section: sectionOf(box),
        current: bs.filter(isOn).map(txt).join(""), filled: bs.some(isOn),
      });
    }
    for (const els of Object.values(groups)) {
      const first = els[0];
      const single = els.length === 1 && first.type === "checkbox" && !kekaQuestion(first);
      // a lone box with no words of its own (Ashby): the question above it is what you'd be agreeing to
      const words = single ? optionLabel(first) : "";
      const label = single && words && words !== first.value ? words : groupLabel(first) || words;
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

  // Date boxes (Workday's Month / Year spinbuttons, "MM/YYYY" boxes) only take what's typed into them: a value set
  // in code is ignored. Type it the way the browser does for a person, then fall back to setting it.
  async function typeDate(el, value) {
    const digits = (t) => (t || "").replace(/\D/g, "");
    const spin = el.getAttribute("role") === "spinbutton" || el.hasAttribute("aria-valuenow");
    // a spinbutton (Workday) only counts what its own value (aria-valuenow) says; the text it shows can be stale
    const took = () => spin && el.hasAttribute("aria-valuenow")
      ? Number(digits(el.getAttribute("aria-valuenow"))) === Number(digits(value))
      : digits(realValue(el)) === digits(value);
    const keys = async () => {  // key by key, the way a keyboard sends them
      for (const ch of value) {
        const code = ch.charCodeAt(0);
        for (const kind of ["keydown", "keypress"]) {
          el.dispatchEvent(new KeyboardEvent(kind, { key: ch, code: /\d/.test(ch) ? `Digit${ch}` : "", keyCode: code,
            which: code, charCode: kind === "keypress" ? code : 0, bubbles: true, cancelable: true, composed: true }));
        }
        el.dispatchEvent(new InputEvent("input", { data: ch, inputType: "insertText", bubbles: true, composed: true }));
        el.dispatchEvent(new KeyboardEvent("keyup", { key: ch, keyCode: code, which: code, bubbles: true, composed: true }));
        await sleep(50);
      }
      await sleep(100);
    };
    el.focus();
    el.click();
    await sleep(80);
    if (spin && realValue(el) && !took()) setNative(el, "", false);  // a date shown but never accepted: start over
    if (spin) await keys();
    if (!took()) {
      try { el.select?.(); } catch (e) { /* spinbuttons can't select */ }
      try { document.execCommand("insertText", false, value); } catch (e) { /* not supported here */ }
      await sleep(100);
    }
    if (!took() && !spin) await keys();
    if (!took()) setNative(el, value, false);
    el.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
    await commitDate(el);
    return took();
  }

  // Workday keeps "This field is required" on a date it has already taken until the box is clicked and left
  // (2026-12-05: "when i click on it once, it registers and the errors goes"). Do exactly that: press on the box,
  // focus it, then move focus away.
  async function commitDate(el) {
    for (const kind of ["pointerdown", "mousedown", "pointerup", "mouseup", "click"]) {
      const Ev = kind.startsWith("pointer") && window.PointerEvent ? PointerEvent : MouseEvent;
      el.dispatchEvent(new Ev(kind, { bubbles: true, cancelable: true, composed: true, view: window, button: 0 }));
    }
    el.focus();
    await sleep(120);
    const now = document.activeElement;
    if (now && now !== document.body) now.blur();
    el.dispatchEvent(new FocusEvent("focusout", { bubbles: true, composed: true }));
    await sleep(150);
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

  // Put text in a box the way typing does: enter it, change it, leave it. Workday saves a box only when you leave it
  // (focusout); without that it showed the text but still said "required and must have a value" (2026-12-19).
  function typeText(el, value) {
    el.focus();
    el.dispatchEvent(new FocusEvent("focusin", { bubbles: true, composed: true }));
    if (el.value === value) setNative(el, "", false);  // shown but never taken: the site must see a change
    setNative(el, value, false);
  }
  function leaveBox(el) {
    el.dispatchEvent(new Event("blur", { bubbles: true, composed: true }));
    el.dispatchEvent(new FocusEvent("focusout", { bubbles: true, composed: true }));
    if (el.getRootNode().activeElement === el) el.blur();
  }

  const norm = (s) => (s || "").toLowerCase().replace(/[^a-z0-9+]+/g, " ").trim();

  // what a list shows when it has nothing to pick yet ("No Items." until you search)
  const EMPTY_LIST = /^(no items|no results|no options|no matches|nothing found|no data)\b/i;
  // dropdown entries on sites that don't mark them role="option" (react-select, plain autocomplete lists)
  const LEVER_PLACE = ".dropdown-results .dropdown-location";  // Lever's "Current location" suggestions
  const LOOSE_OPTIONS = `${LEVER_PLACE}, ` + '[id*="-option-"], [class*="__option"], [role="listbox"] li, ' +
    'ul[class*="suggest" i] li, ul[class*="autocomplete" i] li, ul[class*="results" i] li';

  // The options of the list that belongs to THIS field. Another dropdown left open further down the
  // page must never be picked from (that is how a location got an option from the role list).
  function optionsFor(el) {
    let opts = [...new Set([...deepAll(document, '[role="option"]'), ...deepAll(document, LOOSE_OPTIONS)])]
      .filter((o) => visible(o) && txt(o) && o.getAttribute("aria-disabled") !== "true" && !EMPTY_LIST.test(txt(o)));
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
      const pick = opts.find((o) => norm(txt(o)) === w) ||
        opts.find((o) => norm(txt(o)).startsWith(w.length < 4 ? `${w} ` : w)) ||  // "No" is not "Not declared"
        opts.find((o) => new RegExp(`(^| )${w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}( |$)`).test(norm(txt(o))));
      if (pick) return pick;
    }
    return null;
  }

  // Your college in a list, under any of its names, whole: never one that only sounds like it. Your campus first; another
  // campus only when `any`. The same rules as college_option() in fill.py.
  const schoolWords = (s) => norm((s || "").replace(/&/g, " and ")).split(" ").filter((w) => w !== "and" && w !== "the").join(" ");
  function collegeOption(opts, c, any) {
    const names = (c.names || []).map(schoolWords), long = schoolWords(c.long), home = norm(c.home), others = (c.others || []).map(norm);
    let best = null, bestRank = null;
    for (const o of opts) {
      const w = schoolWords(txt(o));
      if (!names.some((n) => ` ${w} `.includes(` ${n} `)) && !(long && `${w} `.startsWith(`${long} `))) continue;
      const away = others.some((x) => w.includes(x));
      if (away && !any) continue;
      const exact = [...names, long].indexOf(w);
      const rank = [away ? 1 : 0, home && w.includes(home) ? 0 : 1, exact < 0 ? 9 : exact, w.length];
      const i = rank.findIndex((x, k) => bestRank && x !== bestRank[k]);
      if (!bestRank || (i >= 0 && rank[i] < bestRank[i])) { best = o; bestRank = rank; }
    }
    return best;
  }

  // Search for your college by its short name, then its full one; then settle for another campus, then for "Other"
  async function fillCollege(el, c) {
    const canType = el.tagName === "INPUT";
    openList(el);
    const search = async (term, look) => {
      if (canType && term) { setNative(el, term, false); searchNow(el); }
      const word = canType ? norm(term).split(" ")[0] : "";
      for (let i = 0, shown = 0; i < 14 && shown < 3; i++) {
        await sleep(250);
        const fits = (os) => os.filter((o) => norm(txt(o)).includes(word));
        const opts = fits(optionsFor(el));
        if (!opts.length) { if (!canType && i === 1) nudgeList(el); continue; }
        const pick = look(opts) || await throughList(el, (os) => look(fits(os)));
        if (pick) return pick;
        shown++;  // results are there, without yours: a moment more, in case they're still coming in
      }
      return null;
    };
    let away = "";
    const terms = canType ? c.search || [] : [""];
    let pick = null;
    for (const term of terms) {
      pick = await search(term, (os) => { if (collegeOption(os, c, true) && !collegeOption(os, c, false)) away = term || " "; return collegeOption(os, c, false); });
      if (pick) break;
    }
    if (!pick && away) pick = await search(away.trim(), (os) => collegeOption(os, c, true));
    if (!pick) {
      const other = /^(0 )?others?( (school|university|college|institution|institute))?( not listed)?$|\b(school|university|college|institution) not listed$/;
      pick = await search("Other", (os) => os.find((o) => other.test(norm(txt(o)))));
    }
    if (pick) { const got = txt(pick); pick.click(); return got; }
    if (canType) setNative(el, "", false);
    closeList(el);
    return null;
  }

  // Open a dropdown's list the way a person does. React-select (Wellfound) ignores a plain click: it opens on
  // mouse-down on its control, or the down-arrow key. Never Enter.
  function openList(el) {
    el.focus();
    el.click();
    if (isDropButton(el)) return;  // a button list opens on click; a mouse-down after it would close it again
    // once, on the box itself: it bubbles to the control (a second one on the control would close the list again)
    el.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true, composed: true, button: 0 }));
  }
  function nudgeList(el) {
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", code: "ArrowDown", keyCode: 40, bubbles: true, composed: true }));
  }

  // Workday search boxes (Field of Study, Skills) only search when you press Enter in them. A synthetic key press
  // runs the box's own search; it can't submit the form.
  function searchNow(el) {
    if (!WORKDAY || el.tagName !== "INPUT") return;
    for (const type of ["keydown", "keyup"]) {
      el.dispatchEvent(new KeyboardEvent(type, { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, composed: true }));
    }
  }

  // Long lists only draw the entries in view ("State": Telangana is near the end): scroll through them.
  // Calls look() at each stop; returns the first thing it finds.
  async function throughList(el, look) {
    for (let i = 0; i < 60; i++) {
      const opts = optionsFor(el);
      const got = look(opts);
      if (got) return got;
      let box = opts[0]?.parentElement;
      while (box && !(box.scrollHeight > box.clientHeight + 4 && /auto|scroll/.test(getComputedStyle(box).overflowY))) box = box.parentElement;
      if (!box || box === document.body || box === document.documentElement) return null;
      const before = box.scrollTop;
      box.scrollTop = before + Math.max(30, box.clientHeight * 0.8);
      await sleep(120);
      if (box.scrollTop <= before) return null;  // the end
    }
    return null;
  }

  async function fillCombobox(el, v) {
    const canType = el.tagName === "INPUT";
    if (v.multi && canType && WORKDAY) {  // a Workday search box (Skills): search each one with Enter, pick it
      el.focus(); el.click();
      const got = await pickMore(el, (v.want || []).map(norm).filter(Boolean), []);
      return got || null;
    }
    if (v.college) return fillCollege(el, v.college);
    openList(el);
    if (v.type && canType) { setNative(el, v.type, false); searchNow(el); }
    let typed = v.type && canType ? norm(v.type) : "";
    const wants = (v.want || []).map(norm).filter(Boolean);
    let via = norm(v.via);  // a list that asks for the country first ("India" > "Citizen (India)")
    let also = canType && v.also ? v.also : "";  // a place list that only knows countries: "India" when the city finds nothing
    for (let i = 0; i < (also ? 22 : 16); i++) {
      await sleep(250);
      let opts = optionsFor(el);
      // after typing, wait for results that match what was typed (search lists load a moment later)
      if (typed) opts = opts.filter((o) => norm(txt(o)).includes(typed.split(" ")[0]));
      if (!opts.length) {
        if (!typed && i === 1) nudgeList(el);  // a list that opens on the down-arrow key
        if (typed && also && i === 11) {
          typed = norm(also);
          wants.push(typed);
          setNative(el, also, false);
        }
        // some dropdowns (SmartRecruiters, Workday) only list options once you type: type the first wanted answer
        if (!typed && i >= 3 && wants.length && canType) {
          const first = String(v.want[0]).split(/[ (/,]/)[0];
          typed = norm(first);
          setNative(el, first, false);
          searchNow(el);
        }
        continue;
      }
      let pick = bestOption(opts, wants);
      if (!pick && isDropButton(el)) pick = await throughList(el, (o) => bestOption(o, wants));
      const country = !pick && via && opts.find((o) => norm(txt(o)) === via);
      if (country) { country.click(); via = ""; continue; }
      if (!pick && v.type) pick = opts.find((o) => norm(txt(o)).startsWith(typed)) || opts[0];
      if (pick) {
        pick.click();
        if (v.multi) return await pickMore(el, wants, [txt(pick)]);
        return txt(pick);
      }
      break;
    }
    if (typed) setNative(el, "", false);  // don't leave a half-typed search behind
    closeList(el);  // close a list with no usable answer, so it can't cover the next question
    return null;
  }

  function closeList(el) {
    if (isDropButton(el) && el.getAttribute("aria-expanded") === "true") el.click();
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", keyCode: 27, bubbles: true, composed: true }));
    el.blur();
  }

  // What a dropdown actually offers, so the app can choose among the real options (a second look).
  async function peekOptions(el) {
    openList(el);
    let texts = [];
    for (let i = 0; i < 6 && !texts.length; i++) {
      await sleep(250);
      if (i === 1 && !optionsFor(el).length) nudgeList(el);
      const all = new Set();
      const add = (os) => { os.map((o) => txt(o)).filter((t) => t && t.length <= 150 && !/^select one$/i.test(t)).forEach((t) => all.add(t)); };
      if (isDropButton(el)) await throughList(el, (os) => { add(os); return null; });
      else add(optionsFor(el));
      texts = [...all].slice(0, 100);
    }
    closeList(el);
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
        searchNow(el);
        for (let i = 0; i < (WORKDAY ? 20 : 8) && !pick; i++) {  // Workday's search answers in a second or two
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
    // Lever's location box looks places up on a key press, and empties itself unless you choose one (Hevo, 2026-12-19)
    const lever = el.classList.contains("location-input");
    if (lever) {
      for (const kind of ["keydown", "keyup"]) el.dispatchEvent(new KeyboardEvent(kind, { key: "Unidentified", bubbles: true }));
    }
    for (let i = 0; i < (lever ? 20 : hinted ? 6 : 2); i++) {
      await sleep(200);
      const opts = optionsFor(el).filter((o) => norm(txt(o)).includes(want.split(" ")[0]));
      if (!opts.length) continue;
      // "Hyderabad, India" is "Hyderabad, Telangana, IND", not "Hyderabad, Sindh, PAK": every word has to be there
      const has = (o) => { const ws = norm(txt(o)).split(" "); return want.split(" ").every((w) => ws.some((x) => x === w || (x.length >= 3 && w.startsWith(x)))); };
      const pick = bestOption(opts, [want]) || opts.find((o) => want.startsWith(norm(txt(o)))) || opts.find(has);
      if (pick && pick.matches(LEVER_PLACE)) pick.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true, button: 0 }));
      else if (pick) pick.click();
      return;
    }
  }

  // Keka reads your resume after the upload and fills the form from it: wait for that, so your answers come last
  async function kekaParsed() {
    const busy = () => [...document.querySelectorAll(".loading-text")].some((e) => /parsing/i.test(txt(e)) && visible(e));
    const done = () => !!(document.querySelector('[name="resume.location"]') || {}).value;
    for (let i = 0; i < 60 && (busy() || !done()); i++) await sleep(250);
    await sleep(600);
  }
  // Keka's own resume reader guesses: projects turned into jobs, wrong dates, skills you don't have. It also replaces
  // the job and education rows, so nothing of yours ever reached them (2026-12-20). Upload the resume first, then put
  // back what each box held before, remove its skills, and leave one empty row per job and degree in your profile:
  // the form is read again after this and filled from your profile only. Never on a form that already has a resume.
  async function prepare({ resume, counts }) {
    const form = document.querySelector("#jobApplicationForm") || document.body;
    const box = document.querySelector("#resume-upload");
    const uploaded = () => !!(document.querySelector('[name="resume.location"]') || {}).value;
    if (!KEKA || !box || !resume || box.files?.length || uploaded()) return false;
    const boxes = () => [...form.querySelectorAll("input, select, textarea")].filter((e) => !["file", "radio", "checkbox", "submit", "button"].includes(e.type) &&
      !/^(resume|skills|additionalDocuments)[.[]|captcha|token/i.test(e.name || "") && e.id !== "resume" && !e.closest("#skills-container") && !kekaRow(e));
    const before = new Map(boxes().map((e) => [e, e.value]));
    const rowsOf = (kind) => [...document.querySelectorAll(`#${kind}Details > [id^="${kind}Details_"]`)];
    const yours = { experience: rowsOf("experience").length, education: rowsOf("education").length };
    const chips = () => [...document.querySelectorAll('#skills-container [id^="skill-"]:not([id$="-input-field"])')];
    const hadSkills = chips().length;
    putFile(box, resume);
    await kekaParsed();
    let last = -1;  // its rows arrive one by one
    for (let i = 0, same = 0; i < 24 && same < 3; i++) {
      const n = rowsOf("experience").length + rowsOf("education").length + chips().length;
      same = n === last ? same + 1 : 0;
      last = n;
      await sleep(250);
    }
    for (const e of boxes()) {
      if (before.has(e) && e.value !== before.get(e)) setNative(e, before.get(e));
    }
    for (let i = 0; !hadSkills && i < 80 && chips().length; i++) {
      const kekaBin = chips()[0].querySelector('[onclick^="removeSkill"]');
      if (!kekaBin) break;
      kekaBin.click();
    }
    for (const [kind, want] of [["experience", counts?.["work experience"] || 0], ["education", counts?.education || 0]]) {
      const kekaAdd = document.querySelector(`[onclick^="addNew${kind[0].toUpperCase()}${kind.slice(1)}Detail"]`);
      if (!document.getElementById(`${kind}Details`)) continue;
      for (const el of document.querySelectorAll(`#${kind}Details input, #${kind}Details textarea`)) {
        if (el.type === "checkbox") { if (el.checked) el.click(); } else if (el.type !== "hidden" && el.value) setNative(el, "");
      }
      // they arrive in any order: by number, so what's left is always 0, 1, 2 and matches your profile's order
      for (const row of rowsOf(kind)) {
        if (Number(row.id.split("_")[1]) < Math.max(want, yours[kind])) continue;
        const kekaBin = row.querySelector(`[onclick^="remove${kind[0].toUpperCase()}${kind.slice(1)}Details"]`);
        if (kekaBin) kekaBin.click();
        await sleep(30);
      }
      for (let i = 0; i < 6 && kekaAdd && rowsOf(kind).length < want; i++) {
        const n = rowsOf(kind).length;
        kekaAdd.click();
        for (let w = 0; w < 20 && rowsOf(kind).length === n; w++) await sleep(150);
        if (rowsOf(kind).length === n) break;
      }
    }
    return true;
  }
  function putFile(el, resume) {
    const dt = new DataTransfer();
    dt.items.add(new File([Uint8Array.from(atob(resume.b64), (c) => c.charCodeAt(0))], resume.name, { type: "application/pdf" }));
    el.files = dt.files;
    el.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
    el.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
  }
  // Its skills are added one at a time with the tick beside the box; any already there stay
  function addKekaSkills(box, text) {
    const list = box.closest("#skills-container");
    if (!list || list.querySelectorAll('[id^="skill-"]').length) return;
    for (const skill of text.split(/\s*,\s*/).filter(Boolean).slice(0, 12)) {
      typeText(box, skill);
      box.dispatchEvent(new KeyboardEvent("keyup", { key: skill.slice(-1), bubbles: true }));
      list.querySelector("#skillCheck")?.click();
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
          if (KEKA && el.id !== "resume-upload") continue;  // its second upload box is for the same file
          putFile(el, resume);
          filled++;
          if (KEKA) await kekaParsed();
        } else if (a.kind === "checkbox") {
          // only ever ticks: a box you (or the site) already ticked is never unticked (an "optional, leave it" answer
          // once unticked Unstop's consent box)
          if (a.value && !el.checked) el.click();
          if (!el.checked) {  // left empty on purpose: not marked as filled
            if (el.id === "candidateConsent") {  // Keka's privacy consent: Apply stays grey until you tick it yourself
              el.style.outline = "2px solid #f59e0b";
              el.title = "Yours to tick: read it, then press Apply";
            }
            continue;
          }
          filled++;
        } else if (a.kind === "radio" || a.kind === "checkbox_group") {
          if (f.filled) { kept++; continue; }
          const wanted = Array.isArray(a.value) ? a.value : [a.value];
          (f.option_keys || []).forEach((k, i) => {
            const opt = byKey(k);
            if (opt && wanted.includes(f.options[i]) && !isOn(opt)) opt.click();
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
          if (f.filled && datePart(el)) { await commitDate(el); kept++; continue; }  // taken but still flagged: click it
          if (f.filled) {  // keep what the site pre-filled from your profile
            if (WORKDAY && el.getAttribute("aria-invalid") === "true") { typeText(el, el.value); leaveBox(el); }
            kept++; continue;
          }
          let v = String(a.value ?? "");
          if (f.maxlength && v.length > f.maxlength) v = v.slice(0, f.maxlength);
          if (datePart(el) || /^(mm|dd|yyyy)([\/.\-](mm|dd|yyyy))+$/i.test((el.placeholder || "").trim())) {
            await typeDate(el, v);
            filled++;
            el.style.outline = "2px solid #22c55e";
            el.title = "Filled by Job Applications";
            continue;
          }
          if (KEKA && el.id === "skills") { addKekaSkills(el, v); filled++; continue; }
          if (isPickDate(el)) v = v.replace(/^(\d{4})-(\d\d)-(\d\d)$/, "$2/$3/$1");
          if (kekaDate(el)) {
            typeText(el, kekaDateValue(el, v));
            el.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", keyCode: 27, bubbles: true }));
            leaveBox(el);
            const cal = document.getElementById("ui-datepicker-div");
            if (cal) cal.style.display = "none";  // its calendar covers the next question (it opens again on a click)
            el.style.outline = "2px solid #22c55e";
            el.title = "Filled by Job Applications";
            filled++;
            continue;
          }
          typeText(el, v);
          if (KEKA && /^mobilePhone\.number$/.test(el.name || "")) {  // its country code list sits beside the number
            const code = document.getElementsByName("mobilePhone.countryCode")[0];
            if (code && !code.value) { code.value = "+91"; code.dispatchEvent(new Event("change", { bubbles: true })); }
          }
          if (isPickDate(el)) {  // close its calendar, so it can't cover the next question
            await sleep(100);
            el.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", keyCode: 27, bubbles: true, composed: true }));
          }
          await pickSuggestion(el, v);
          leaveBox(el);
          await sleep(30);
          if (v && !el.value.trim()) { failed.push(a.key); continue; }  // the site emptied it again: it's yours
          filled++;
        }
        el.style.outline = a.source === "ai" ? "2px solid #8b5cf6" : "2px solid #22c55e";
        el.title = a.source === "ai" ? "Written by AI from your profile: check it" : "Filled by Job Applications";
      } catch (e) {
        failed.push(a.key);
      }
    }
    // Typing a Year can empty the Month beside it (Micron, 2026-12-18): type again whatever Workday didn't keep
    for (let round = 0; round < 2; round++) {
      for (const a of answers) {
        const el = byKey(a.key);
        if (el && a.value && datePart(el) && el.hasAttribute("role") && !answered(el)) await typeDate(el, String(a.value));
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
      if (isYesNo(el)) {
        value = yesNoButtons(yesNoBox(el)).filter(isOn).map(txt).join("");
      } else if (el.type === "radio" || el.type === "checkbox") {
        const set = el.type === "checkbox" && el.name && norm(el.name) === norm(optionLabel(el)) ? el.closest("fieldset") : null;
        const group = set ? [...set.querySelectorAll('input[type="checkbox"]')]
          : kekaAsk(el) ? deepAll(document, `input[name^="screeningQuestions.${kekaAsk(el)}."]`)
          : el.name ? deepAll(document, `input[name="${CSS.escape(el.name)}"]`) : [el];
        value = group.filter((g) => g.checked).map(optionLabel).join("; ");
      } else if (el.tagName === "SELECT") {
        value = el.selectedIndex > 0 ? el.options[el.selectedIndex].text.trim() : "";
      } else if (isDropButton(el)) {
        value = buttonChoice(el);
      } else if (el.type !== "file") {
        value = (el.value || "").trim() || (isCombo(el) ? shownChoice(el) : "");
      }
      return value ? { key: k.key, label: k.label, value } : null;
    }).filter(Boolean);
  }

  // Workday: press a section's "Add" / "Add Another" until it has one block per job / degree / language you have
  // (counts from your profile). Only on Workday, only those buttons, never past what's already there.
  function addButtonFor(name) {
    const head = new RegExp(`^${name}s?$`, "i");
    let inSection = false;
    for (const el of deepAll(document, 'h2, h3, h4, h5, [role="heading"], button')) {
      if (el.tagName !== "BUTTON") {
        const t = txt(el);
        if (head.test(t)) inSection = true;
        else if (!/\d+$/.test(t)) inSection = false;  // a numbered block heading stays in its section
        continue;
      }
      if (inSection && visible(el) && /^add( another)?$/i.test(txt(el))) return el;
    }
    return null;
  }
  async function addBlocks(counts) {
    if (!WORKDAY) return 0;
    let added = 0;
    for (const [name, want] of Object.entries(counts || {})) {
      const numbered = new RegExp(`^${name}s?\\s*(\\d+)$`, "i");
      for (let round = 0; round < Math.min(want || 0, 6); round++) {
        const have = deepAll(document, 'h2, h3, h4, h5, h6, [role="heading"]').filter((h) => numbered.test(txt(h))).length;
        if (have >= want) break;
        const btn = addButtonFor(name);
        if (!btn) break;
        btn.click();
        added++;
        await sleep(900);
      }
    }
    return added;
  }

  // Workday only: the shape of each form field that is still empty after filling (tags, roles, labels, sizes;
  // never values), so a field the app can't see or fill can be fixed. Sent to your own app, nowhere else.
  function emptyFieldReport() {
    if (!WORKDAY) return [];
    const out = [];
    for (const box of deepAll(document, '[data-automation-id^="formField"]')) {
      if (!visible(box)) continue;
      const ctrls = [...box.querySelectorAll("input, textarea, select, button, [role=spinbutton], [role=combobox]")];
      const isDate = ctrls.some((c) => datePart(c));
      if (!ctrls.length || (!isDate && ctrls.some((c) => c.matches("input:not([type=checkbox]):not([type=radio]), textarea") && realValue(c)))) continue;
      const label = txt(box.querySelector("label, legend")) || "";
      out.push({
        field: box.getAttribute("data-automation-id"), label: label.slice(0, 80), section: sectionOf(ctrls[0]),
        controls: ctrls.slice(0, 8).map((c) => {
          const r = c.getBoundingClientRect(), cs = getComputedStyle(c);
          return { tag: c.tagName.toLowerCase(), type: c.type || "", role: c.getAttribute("role") || "",
            id: (c.id || "").slice(0, 60), auto: c.getAttribute("data-automation-id") || "",
            aria: (c.getAttribute("aria-label") || "").slice(0, 60), labelledby: !!c.getAttribute("aria-labelledby"),
            placeholder: (c.placeholder || "").slice(0, 20), shows: PLACEHOLDER_VALUE.test(c.value || "") ? c.value : (c.value ? "<filled>" : ""),
            tabindex: c.getAttribute("tabindex"), hidden: c.getAttribute("aria-hidden"), w: Math.round(r.width), h: Math.round(r.height),
            opacity: cs.opacity, scanned: !!c.dataset.jaFill, seenAs: c.dataset.jaFill ? labelFor(c).slice(0, 60) : "",
            shown: datePart(c) ? (c.value || "").slice(0, 10) : undefined,   // a date's digits, never personal text
            valuenow: c.hasAttribute("aria-valuenow") ? c.getAttribute("aria-valuenow") : undefined,
            invalid: c.getAttribute("aria-invalid") || undefined };
        }),
      });
      if (out.length >= 40) break;
    }
    for (const el of deepAll(document, DROP_BUTTONS)) {  // dropdowns outside such a box, and what's around them
      if (out.length >= 40 || !visible(el) || buttonChoice(el) || el.closest('[data-automation-id^="formField"]')) continue;
      const around = [];
      for (let n = el.parentElement; n && around.length < 5; n = n.parentElement) around.push(`${n.tagName.toLowerCase()}:${n.getAttribute("data-automation-id") || ""}`);
      out.push({ field: "dropdown", label: dropLabel(el).slice(0, 80), around, aria: (el.getAttribute("aria-label") || "").slice(0, 60) });
    }
    return out;
  }

  window.__jobAppFill = { scan, fill, readValues, addBlocks, prepare, keka: KEKA, emptyFieldReport, pageText: () => (document.body?.innerText || "").slice(0, 20000) };
})();
