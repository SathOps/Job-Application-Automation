"""Reads an application form into a list of fields (question text, type, required, options).

One generic scanner covers Greenhouse, Lever and Ashby: it resolves each control's question text from
<label for>, aria-labelledby, fieldset legends and the sites' own question containers.
"""

from __future__ import annotations

import re

from dataclasses import dataclass, field

SCAN_JS = r"""
() => {
  const txt = el => (el?.innerText || el?.textContent || '').replace(/\s+/g, ' ').trim();
  const visible = el => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const forms = [...document.querySelectorAll('form')];
  const root = forms.sort((a, b) => b.querySelectorAll('input,textarea,select').length -
                                    a.querySelectorAll('input,textarea,select').length)[0] || document.body;
  // Most specific question containers first (a radio's nearest <li> is its option, not its question).
  const questionBox = el => {
    for (const sel of ['.application-question', '[class*="_fieldEntry"]', '[class*="fieldEntry"]', 'fieldset',
                       '.field-wrapper', '.select__container', '.field', 'li']) {
      const box = el.closest(sel); if (box) return box;
    }
    return null;
  };
  const labelFor = el => {
    if (el.id) {
      const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l && txt(l)) return txt(l);
    }
    const lb = el.getAttribute('aria-labelledby');
    if (lb) { const t = lb.split(/\s+/).map(i => txt(document.getElementById(i))).join(' ').trim(); if (t) return t; }
    if (el.getAttribute('aria-label')) return el.getAttribute('aria-label').trim();
    const wrap = el.closest('label'); if (wrap && txt(wrap)) return txt(wrap);
    const box = questionBox(el);
    if (box) {
      const l = box.querySelector('.application-label, label, legend, .text');
      if (l && txt(l)) return txt(l);
    }
    return el.placeholder || el.name || '';
  };
  const groupLabel = el => {
    const fs = el.closest('fieldset');
    if (fs) { const lg = fs.querySelector('legend'); if (lg && txt(lg)) return txt(lg); }
    const box = questionBox(el);
    if (box) {
      for (const sel of ['.application-label .text', '.application-label', 'legend', '[class*="question"]',
                         'label:not([for])', '[class*="label"]']) {
        const l = [...box.querySelectorAll(sel)].find(x => !x.contains(el) && txt(x));
        if (l) return txt(l);
      }
    }
    return el.name || '';
  };
  const optionLabel = el => {
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l && txt(l)) return txt(l); }
    const wrap = el.closest('label'); if (wrap && txt(wrap)) return txt(wrap);
    const sib = el.nextElementSibling; if (sib && txt(sib)) return txt(sib);
    return el.value || '';
  };
  const isRequired = (el, label) => el.required || el.getAttribute('aria-required') === 'true' ||
    !!el.closest('fieldset[aria-required="true"]') || /[*✱]\s*$/.test(label) ||
    !!questionBox(el)?.querySelector('.required, [class*="required"]');

  let n = 0;
  const mark = el => { if (!el.dataset.ja) el.dataset.ja = String(++n + Math.floor(Math.random() * 1e6)); return `[data-ja="${el.dataset.ja}"]`; };
  const out = [], groups = {};
  for (const el of root.querySelectorAll('input, textarea, select')) {
    const type = (el.type || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(type)) continue;
    if (el.id && (el.id.startsWith('iti-') || el.id.startsWith('g-recaptcha') || el.id === 'resume_text')) continue;
    if (el.name && /recaptcha|h-captcha/.test(el.name)) continue;
    // dropdown widgets keep a hidden twin input for validation: skip those
    if (type !== 'file' && type !== 'radio' && type !== 'checkbox' && el.getAttribute('role') !== 'combobox' &&
        (el.getAttribute('aria-hidden') === 'true' || el.tabIndex === -1 || getComputedStyle(el).opacity === '0')) continue;
    if (type !== 'file' && type !== 'radio' && type !== 'checkbox' && !visible(el)) continue;
    if (type === 'radio' || type === 'checkbox') {
      const gk = el.name || el.closest('fieldset')?.id || mark(el);
      const g = groups[gk] || (groups[gk] = { els: [] });
      g.els.push(el);
      continue;
    }
    let label = labelFor(el);
    const role = el.getAttribute('role');
    if (type === 'file' && (!label || /^(attach|upload|browse|choose|select|drop|add)\b/i.test(label))) {
      // Greenhouse's upload button is just "Attach": what it's for (Resume, Cover Letter, a transcript) names its group
      const g = el.closest('[role="group"][aria-labelledby]');
      const own = g && g.getAttribute('aria-labelledby').split(/\s+/).map(i => txt(document.getElementById(i))).join(' ').trim();
      label = own || (el.id || el.name || label).replace(/[_-]+/g, ' ');
    }
    out.push({
      key: mark(el), label, name: el.name || null, id: el.id || null,
      kind: role === 'combobox' ? 'combobox' : el.tagName === 'SELECT' ? 'select' : el.tagName === 'TEXTAREA' ? 'textarea' : type,
      required: isRequired(el, label),
      options: el.tagName === 'SELECT' ? [...el.options].map(o => o.text.trim()).filter(t => t && !/^(select|choose|please select|--)/i.test(t)) : [],
      option_keys: [], maxlength: el.maxLength > 0 ? el.maxLength : null,
      value: el.type === 'file' ? (el.files?.length ? el.files[0].name : '') : (el.value || ''),
      accept: el.accept || null,
    });
  }
  for (const g of Object.values(groups)) {
    const first = g.els[0];
    const single = g.els.length === 1 && first.type === 'checkbox';
    const label = single ? optionLabel(first) : groupLabel(first);
    const options = g.els.map(optionLabel);
    out.push({
      key: mark(first), label: single ? (groupLabel(first) && groupLabel(first) !== first.name ? groupLabel(first) + ' — ' + label : label) : label,
      name: first.name || null, id: first.id || null,
      kind: single ? 'checkbox' : first.type === 'radio' ? 'radio' : 'checkbox_group',
      required: g.els.some(e => isRequired(e, label)),
      options: single ? [] : options, option_keys: g.els.map(mark), maxlength: null,
      value: g.els.filter(e => e.checked).map(optionLabel).join('; '), accept: null,
    });
  }
  // keep document order
  const order = el => [...document.querySelectorAll('[data-ja]')].indexOf(document.querySelector(el.key));
  return out.sort((a, b) => order(a) - order(b));
}
"""


@dataclass
class Field:
    key: str                      # CSS selector for the control (or the first option of a group)
    label: str
    kind: str                     # text email tel url number date textarea select combobox radio checkbox checkbox_group file
    required: bool = False
    name: str | None = None
    id: str | None = None
    options: list[str] = field(default_factory=list)
    option_keys: list[str] = field(default_factory=list)
    maxlength: int | None = None
    value: str = ""
    accept: str | None = None
    section: str = ""             # heading of the block it's in, to tell repeated blocks apart (10th vs 12th)

    @property
    def clean_label(self) -> str:
        label = strip_noise(self.label)
        return re.sub(r"^(q(uestion)?\s*)?\d{1,2}\s*[.):-]\s+", "", label, flags=re.I)  # "6. What is your Gender?"


# Site validation messages that end up inside a question's label once you've pressed Submit/Next
# ("What interests you about working for this company?* This question is required")
NOISE = re.compile(r"\s*(this (question|field) is required|(this )?(field )?is required|required field|"
                   r"(?<!if no, )(?<!if no )(?<!if not, )(?<!if none, )please (enter|select|fill|choose|provide)[^.?!]{0,60}|enter a valid [^.?!]{0,40}|"
                   r"invalid (value|input|entry)|can'?t be (blank|empty)|must not be (blank|empty))[.!]?\s*$", re.I)


# ...but "Please select the country where you live" is a question; only "Please select an option" is just a message
ASKS = re.compile(r"\s*please (enter|select|fill|choose|provide)( in| out)?\s+(?!((an?|the|this|one|any|your|at least one|some)\s+)?"
                  r"(of the )?(valid|correct|option|value|answer|field|item|response|choice|one|date|number|text|something)s?\b)\w", re.I)


def strip_noise(label: str) -> str:
    """The question itself: no required-marks, trailing dashes, or validation messages tacked on by the site."""
    label = (label or "").replace("✱", "").strip()
    for _ in range(3):
        before = label
        cut = NOISE.sub("", label).rstrip(" *-–:").strip()
        # "Please enter Race/Ethnicity:" is the question itself; "Please enter a valid value" is only a message
        label = label.rstrip(" *-–:").strip() if not cut and ASKS.match(label) else cut
        if label == before:
            break
    return label


def scan(page) -> list[Field]:  # noqa: ANN001  (playwright Page)
    raw = page.evaluate(SCAN_JS)
    return [Field(**{k: v for k, v in r.items() if k in Field.__dataclass_fields__}) for r in raw]
