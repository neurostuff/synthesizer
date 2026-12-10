'use strict';
// The review page. Everything from the review (titles, abstracts, article text, judges' reasons)
// is untrusted text: it is only ever placed with textContent, never as HTML.

const S = {
  token: null, ov: null, report: null, data: {}, detail: {}, ui: {}, view: 'overview', keys: {},
  mapUi: { focused: 0, visible: null, uncorr: false, customThr: null, opacity: 0.75, nv: null, loaded: [], seq: 0, nvPromise: null, tplBuf: null, mapBufs: {} },
};
const VIEWS = [['overview', 'Report'], ['abstract', 'Abstracts'], ['fulltext', 'Full texts'],
               ['selection', 'Analyses'], ['targets', 'Meta-analyses'], ['findings', 'Feedback']];
// The by-meta-analysis view repeats the Analyses tab's decisions, so it is not a tab of its own: it
// opens from the Report's meta-analysis table and its maps.
const NAV = VIEWS.filter(([id]) => id !== 'targets');
const LAYER_PALETTE = [
  { cmap: 'warm', neg: 'winter', hex: '#f59e0b' },
  { cmap: 'winter', neg: 'warm', hex: '#0ea5e9' },
  { cmap: 'green', neg: 'red', hex: '#16a34a' },
  { cmap: 'violet', neg: 'warm', hex: '#a855f7' },
  { cmap: 'red', neg: 'winter', hex: '#ef4444' },
  { cmap: 'cool', neg: 'warm', hex: '#ec4899' },
];
const ESTIMATOR_LABELS = { mkdadensity: 'MKDA density', mkdachi2: 'MKDA chi-squared', ale: 'ALE', kda: 'KDA' };
const STAGE_NAME = { abstract: 'abstract screening', fulltext: 'full-text screening', selection: 'analysis selection' };
const $ = (sel) => document.querySelector(sel);

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? '' : v);
  }
  return add(el, ...kids);
}
// Append children the way h() takes them: nested arrays are flattened, and null, false and ''
// are skipped. Strings become text nodes, never HTML.
function set(el, ...kids) {
  el.replaceChildren();
  return add(el, ...kids);
}
function add(el, ...kids) {
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false || kid === '') continue;
    el.appendChild(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const fmt = (n) => Number(n || 0).toLocaleString('en-US');
const plural = (n, word, many) => `${fmt(n)} ${n === 1 ? word : (many || word + 's')}`;
function humanize(slug) {
  if (!slug) return '';
  if (slug.includes(' ') || !slug.includes('_')) {
    return slug.includes(' ') ? slug : slug.replace(/^[a-z]/, (c) => c.toUpperCase());
  }
  return slug.replace(/_/g, ' ').replace(/^[a-z]/, (c) => c.toUpperCase());
}

function takeToken() {
  let stored = null;
  try { stored = sessionStorage.getItem('review-token'); } catch (e) { /* storage blocked */ }
  const m = location.hash.match(/^#t=([\w-]+)/);
  if (m) {
    try { sessionStorage.setItem('review-token', m[1]); } catch (e) { /* keep it in memory */ }
    history.replaceState(null, '', location.pathname + '#/overview');
    return m[1];
  }
  return stored;
}

async function api(path, body) {
  const res = await fetch('/api/' + path, {
    method: body ? 'POST' : 'GET',
    headers: Object.assign({ 'X-Review-Token': S.token || '' }, body ? { 'Content-Type': 'application/json' } : {}),
    body: body ? JSON.stringify(body) : undefined,
  });
  let data = {};
  try { data = await res.json(); } catch (e) { /* not JSON */ }
  if (!res.ok) throw new Error(data.error || `request failed (${res.status})`);
  return data;
}

function banner(text) {
  const b = $('#banner');
  b.hidden = !text;
  b.textContent = text || '';
}

function go(view) {
  if (location.hash === '#/' + view) render(); else location.hash = '#/' + view;
}

// ------------------------------------------------------------------ shared pieces
function chip(decision) {
  const cls = { include: 'include', exclude: 'exclude', uncertain: 'uncertain', incomplete: 'incomplete' }[decision] || '';
  return h('span', { class: 'chip ' + cls }, decision === 'uncertain' ? uncertainLabel().toLowerCase() : decision);
}
// An uncertain abstract is not a verdict against the study: it goes on to the next stage, which a
// new user cannot guess from the word alone. Say where it goes, in the stage's own name.
function nextStageName() {
  return viewLabel('fulltext', 'Full text').toLowerCase();
}
function uncertainLabel() {
  return `Uncertain (passes to ${nextStageName()})`;
}
// A criterion's state, coloured by what it does to the study: an exclusion criterion that is met
// counts against it, like an inclusion criterion that is not.
function effect(id, state) {
  if (state === 'unclear') return 'state-unclear';
  const exclusion = id.replace(/^G/, '')[0] === 'E';
  return (state === 'met') !== exclusion ? 'state-met' : 'state-not_met';
}
// A criterion's chip, tinted by its kind: inclusion criteria (I, GI) and exclusion criteria (E, GE).
function kind(id) {
  const letter = String(id).split(':').pop().replace(/^G/, '')[0];
  return 'crit' + (letter === 'I' ? ' inc' : letter === 'E' ? ' exc' : '');
}
function critChip(id, title) {
  return h('span', { class: kind(id), title: title || null }, id);
}
function critTag(id, state, text) {
  return h('span', { class: kind(id), title: text || '' }, id, state ? h('span', { class: effect(id, state) }, ' ' + state.replace('_', ' ')) : null);
}
function studyLinks(it) {
  const out = [[it.journal, it.year].filter(Boolean).join(', ')];
  if (/^\d+$/.test(it.pmid)) {
    out.push(' · ', h('a', { href: `https://pubmed.ncbi.nlm.nih.gov/${it.pmid}/`, target: '_blank', rel: 'noopener noreferrer' }, 'PMID ' + it.pmid));
  }
  if (it.doi && /^10\.\S+$/.test(it.doi)) {
    out.push(' · ', h('a', { href: 'https://doi.org/' + encodeURI(it.doi), target: '_blank', rel: 'noopener noreferrer' }, 'DOI'));
  }
  return out;
}
function criteriaTable(criteria, texts) {
  return h('table', { class: 'plain' }, Object.entries(criteria).map(([id, state]) =>
    h('tr', {}, h('td', {}, critChip(id)), h('td', {}, texts(id) || ''),
      h('td', { class: effect(id, state) }, state.replace('_', ' ')))));
}

// What agreeing and disagreeing make the decision, so each button says where the study or the
// analysis ends up, not only whether the judge was right.
function outcomes(stage, decision) {
  if (stage === 'selection') return decision ? { agree: 'Include', disagree: 'Exclude' } : { agree: 'Exclude', disagree: 'Include' };
  return ({ include: { agree: 'Include', disagree: 'Exclude' }, exclude: { agree: 'Exclude', disagree: 'Include' },
            uncertain: { agree: uncertainLabel(), disagree: 'Exclude' },
            incomplete: { agree: 'Incomplete', disagree: 'Text is complete' } })[decision] || null;
}

// The verdict bar: agree, or disagree with the criterion the judge misapplied and a note. With
// `outcome`, the buttons name the decision each choice stands for. With `quick`, disagreeing saves
// at once and the reason is optional (an analysis x target cell: include or exclude says it all).
function verdictBar({ existing, criteria, texts, deciding, onSave, agreeLabel, outcome, quick }) {
  const ids = Object.keys(criteria);
  const state = { form: false, picked: new Set(), note: '', busy: false, all: false };
  const box = h('div', { class: 'inner' });
  const save = async (verdict) => {
    if (state.busy) return;
    if (verdict === 'disagree' && !quick && !state.picked.size && !state.note.trim()) {
      banner('Pick the criterion the judge got wrong, or write a note.');
      return;
    }
    state.busy = true;
    banner('');
    try { await onSave(verdict, verdict === 'disagree' ? [...state.picked] : [], verdict === 'disagree' ? state.note : ''); }
    catch (e) { banner(e.message); state.busy = false; }
  };
  const open = () => {
    state.form = true;
    state.picked = new Set(existing && existing.verdict === 'disagree' ? existing.criteria : (deciding.length === 1 ? deciding : []));
    state.note = (existing && existing.verdict === 'disagree' && existing.note) || '';
    state.all = !deciding.length || [...state.picked].some((id) => !deciding.includes(id));
    draw();
  };
  function draw() {
    const disagree = quick ? () => save('disagree') : open;
    const keys = { a: () => save('agree'), d: disagree };
    const agreeText = agreeLabel || (outcome ? `Agree: ${outcome.agree.toLowerCase()}` : 'Agree');
    const disagreeText = outcome ? `Disagree: ${outcome.disagree.toLowerCase()}` : 'Disagree';
    for (const k of ['a', 'd', 'e', 'Enter', 'Escape', '1', '2', '3', '4', '5', '6', '7', '8', '9']) delete S.keys[k];
    delete S.keys.Submit;
    if (!state.form && existing) {
      // A saved verdict stays open to change until Finish review: say so, and name the two moves
      // (edit the reason, or switch sides) rather than showing the first-time buttons again.
      const agreed = existing.verdict === 'agree';
      const why = `${existing.criteria && existing.criteria.length ? ' (' + existing.criteria.join(', ') + ')' : ''}${existing.note ? ': ' + existing.note : '.'}`;
      const said = h('span', { class: agreed ? 'state-met' : 'state-not_met' },
        agreed ? (outcome ? `You agreed: ${outcome.agree.toLowerCase()}.` : 'You agreed.')
          : (outcome ? `You disagreed: ${outcome.disagree.toLowerCase()}` : 'You disagreed') + why);
      const toAgree = h('button', { class: 'btn good', title: outcome ? `Change your verdict: the judge was right, ${outcome.agree.toLowerCase()}` : 'Change your verdict to agree', onclick: () => save('agree') },
        outcome ? `Change to agree: ${outcome.agree.toLowerCase()}` : 'Change to agree', h('kbd', {}, 'A'));
      const toDisagree = h('button', { class: 'btn bad', title: outcome ? `Change your verdict: it should be ${outcome.disagree.toLowerCase()}` : 'Change your verdict to disagree', onclick: disagree },
        outcome ? `Change to disagree: ${outcome.disagree.toLowerCase()}` : 'Change to disagree', h('kbd', {}, 'D'));
      const edit = h('button', { class: 'btn', title: 'Change the criterion or the note you gave', onclick: open },
        quick && !(existing.criteria || []).length && !existing.note ? 'Add a reason' : 'Edit reason', h('kbd', {}, 'E'));
      if (agreed) delete keys.a; else { delete keys.d; keys.e = open; }
      set(box, h('div', { class: 'row' }, said, h('span', { class: 'spacer' }), agreed ? toDisagree : [edit, toAgree]),
        // A verdict is easily read as changing the decision (the Dec 9 testers did): it does not.
        h('div', { class: 'tiny muted' }, 'Saved as feedback. You can edit or change it until you click Finish review; the judges’ decisions stay unchanged until you approve criteria edits then.'));
    } else if (!state.form) {
      set(box, h('div', { class: 'row' }, h('span', { class: 'muted' }, 'Was the judge right?'), h('span', { class: 'spacer' }),
        h('button', { class: 'btn good', title: outcome ? `The judge was right: ${outcome.agree.toLowerCase()}` : null, onclick: () => save('agree') }, agreeText, h('kbd', {}, 'A')),
        h('button', { class: 'btn bad', title: outcome ? `The judge was wrong: it should be ${outcome.disagree.toLowerCase()}` : null, onclick: disagree }, disagreeText, h('kbd', {}, 'D'))));
    } else {
      const note = h('textarea', { placeholder: 'What should it have decided, and why? (optional if you picked a criterion)' });
      note.value = state.note;
      note.addEventListener('input', () => { state.note = note.value; });
      // The criteria that decided come first; the others are one more step away.
      const shown = state.all ? deciding.concat(ids.filter((id) => !deciding.includes(id))) : deciding;
      const picks = shown.map((id, i) => {
        const b = h('button', { class: 'pick', 'aria-pressed': String(state.picked.has(id)) },
          i < 9 ? h('kbd', {}, String(i + 1)) : null, ' ', critChip(id),
          h('span', { class: effect(id, criteria[id]) }, ' ' + criteria[id].replace('_', ' ')), ' ', texts(id) || '');
        const toggle = () => { state.picked.has(id) ? state.picked.delete(id) : state.picked.add(id); b.setAttribute('aria-pressed', String(state.picked.has(id))); };
        b.addEventListener('click', toggle);
        if (i < 9) keys[String(i + 1)] = toggle;
        return b;
      });
      const cancel = () => { state.form = false; draw(); };
      keys.Enter = keys.Submit = () => save('disagree');
      keys.Escape = cancel;
      delete keys.d;
      set(box, 
        outcome ? h('div', { class: 'small' }, h('strong', {}, `It should be: ${outcome.disagree.toLowerCase()}.`)) : null,
        h('div', { class: 'small muted' }, quick ? 'Which criterion did the judge get wrong? (optional)' : 'Which criterion did the judge get wrong?'),
        h('div', { class: 'picks' }, picks,
          state.all || shown.length === ids.length ? null : h('button', { class: 'btn link small', onclick: () => { state.all = true; draw(); } }, 'Another criterion…')), note,
        h('div', { class: 'row' },
          h('button', { class: 'btn bad', onclick: () => save('disagree') },
            existing && existing.verdict === 'disagree' ? 'Save changes' : outcome ? `Save: ${outcome.disagree.toLowerCase()}` : 'Save disagreement', h('kbd', {}, 'Enter')),
          h('button', { class: 'btn', onclick: cancel }, 'Cancel', h('kbd', {}, 'Esc'))));
    }
    Object.assign(S.keys, keys);
  }
  draw();
  return h('div', { class: 'verdict' }, box);
}

// ------------------------------------------------------------------ header
function renderTop() {
  const ov = S.ov, rep = S.report || {};
  const mode = ov.pilot ? `Pilot: ${fmt(ov.judged.abstract)} of ${fmt(ov.records)} abstracts judged` : 'Complete run';
  const judges = [...new Set(Object.values(ov.judges || {}).flat().map((p) => {
    const raw = p[0] || '';
    return raw.includes('/') ? raw.split('/')[1] : raw;
  }).filter(Boolean))];
  const metaItems = [
    h('span', {}, mode),
    h('span', {}, `Protocol v${ov.protocol.version}` + (ov.protocol.amendments ? `, ${plural(ov.protocol.amendments, 'amendment')}` : '')),
    rep.search ? h('span', {}, rep.neurostore_search ? 'NeuroStore search' : 'PubMed search') : null,
    judges.length ? h('span', {}, 'Judge: ' + judges.join(', ')) : null,
  ].filter(Boolean);
  set($('#top'),
    h('div', { class: 'top-inner' },
      h('div', { class: 'top-row' },
        h('div', { class: 'top-title-block' },
          h('h1', { title: ov.objective || '' }, humanize(ov.name)),
          h('div', { class: 'top-meta' }, metaItems)),
        h('div', { class: 'top-actions' },
          rep.can_export_html ? h('button', { class: 'btn', title: 'Download a standalone shareable HTML results report', onclick: downloadHtml }, 'Export HTML') : null,
          h('button', { class: 'btn', title: 'How this view works', 'aria-label': 'How this view works', onclick: () => tour(S.view, true) }, 'Help'),
          themeToggle(),
          h('button', { class: 'btn', title: 'Read the decisions again, after the judges have run', onclick: reload }, 'Reload'))),
      h('nav', {}, NAV.map(([id, label]) =>
        h('button', { 'aria-current': S.view === id ? 'page' : null, onclick: () => go(id) }, viewLabel(id, label))))));
}

async function downloadHtml() {
  try {
    const res = await fetch('/api/export-html', { headers: { 'X-Review-Token': S.token || '' } });
    if (!res.ok) throw new Error('Could not export standalone report.');
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = h('a', { href: url, download: `${S.ov.name || 'review'}_report.html` });
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (e) { banner(e.message); }
}

// In a review that reads NeuroStore's records, full-text screening reads records.
function viewLabel(id, label) {
  const rec = S.ov && S.ov.neurostore_records;
  if (id !== 'fulltext' || !rec) return label;
  return rec.judged_from_article ? 'Records & texts' : 'Full records';
}

// Light or dark. The page follows the system until the reader picks one; the choice is kept in
// this browser only, and the page works the same when storage is blocked.
function currentTheme() {
  const set = document.documentElement.dataset.theme;
  if (set) return set;
  return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}
function applyStoredTheme() {
  try {
    const t = localStorage.getItem('review-theme');
    if (t === 'light' || t === 'dark') document.documentElement.dataset.theme = t;
  } catch (e) { /* storage blocked: follow the system */ }
}
function themeToggle() {
  const dark = currentTheme() === 'dark';
  return h('button', { class: 'btn', title: dark ? 'Switch to light mode' : 'Switch to dark mode',
    'aria-label': dark ? 'Switch to light mode' : 'Switch to dark mode', onclick: () => {
      const next = currentTheme() === 'dark' ? 'light' : 'dark';
      document.documentElement.dataset.theme = next;
      try { localStorage.setItem('review-theme', next); } catch (e) { /* kept for this page only */ }
      renderTop();
    } }, dark ? 'Light mode' : 'Dark mode');
}

async function reload() {
  try {
    await api('reload', {});
    S.data = {}; S.detail = {};
    S.mapUi.mapBufs = {};
    const [ov, rep] = await Promise.all([api('overview'), api('report')]);
    S.ov = ov; S.report = rep;
    S.ovStale = false;
    banner('');
    render();
  } catch (e) { banner(e.message); }
}

// ------------------------------------------------------------------ unified report landing view
// One landing place for both pre-results (pilot) and post-results reviews:
// study selection PRISMA funnel (clickable into study-level audit views), audit alerts when present,
// interactive multi-map convergence viewer when maps exist, and full method details.
function ensureNiivue() {
  if (window.niivue) return Promise.resolve(window.niivue);
  if (S.mapUi.nvPromise) return S.mapUi.nvPromise;
  S.mapUi.nvPromise = new Promise((resolve, reject) => {
    const sc = document.createElement('script');
    sc.src = 'https://cdn.jsdelivr.net/npm/@niivue/niivue@0.46.0/dist/niivue.umd.js';
    sc.onload = () => resolve(window.niivue);
    sc.onerror = () => reject(new Error('Could not load NiiVue from cdn.jsdelivr.net'));
    document.head.appendChild(sc);
  });
  return S.mapUi.nvPromise;
}

async function fetchMapBuffer(path) {
  if (path === 'template' && S.mapUi.tplBuf) return S.mapUi.tplBuf.slice(0);
  if (S.mapUi.mapBufs[path]) return S.mapUi.mapBufs[path].slice(0);
  const res = await fetch('/api/map/' + path, { headers: { 'X-Review-Token': S.token || '' } });
  if (!res.ok) throw new Error(`Map fetch failed (${res.status})`);
  const buf = await res.arrayBuffer();
  if (path === 'template') S.mapUi.tplBuf = buf;
  else S.mapUi.mapBufs[path] = buf;
  return buf.slice(0);
}

function viewOverview(main) {
  const ov = S.ov, rep = S.report || {}, st = ov.status || {};
  const a = st.abstract_screening || {}, r = st.fulltext_retrieval || {}, f = st.fulltext_screening || {};
  const totalRecords = ov.records || 0;
  // A pilot judges a sample of the records, so its funnel counts (and percentages, and bar widths)
  // are out of the sample, not out of every record identified.
  const pilotSample = ov.pilot ? Math.min(totalRecords, (ov.judged && ov.judged.abstract) || 0) : 0;
  const base = pilotSample || totalRecords;
  const totalDenom = Math.max(1, base);
  const pctLabel = (n) => (n == null || !base ? '' : (n === base ? '100%' : `${Math.max(1, Math.round((n / totalDenom) * 100))}%`));

  const progress = (view) => (ov.lanes[view] || []).reduce((p, l) => [p[0] + l.reviewed, p[1] + l.size], [0, 0]);
  const reviewStages = ['abstract', 'fulltext', 'selection'];
  const nextStage = reviewStages.find((v) => { const [done, size] = progress(v); return size && (ov.pilot ? done < size : !done); }) || 'abstract';
  const nextDone = progress(nextStage)[0];

  const page = h('div', { class: 'page' });

  // Pilot notice. The objective is not repeated here: it is in the title's tooltip and the
  // results page's method, and at the top it only added reading before the first action.
  if (ov.pilot) {
    add(page, h('div', { class: 'objective-lead' },
      h('div', { class: 'pilot-callout' },
        `Pilot run (${fmt(ov.judged.abstract)} of ${fmt(ov.records)} abstracts judged). Audit its decisions to refine the criteria before the full review.`)));
  }

  // 1. Interactive PRISMA study selection funnel
  const openCriterion = (stage, cid) => {
    Object.assign(stageUi(stage), { criterion: cid, cur: null, only: null });
    go(stage);
  };
  const reasonList = (items, denom, stage, limit = 3) => {
    const wrap = h('div', { class: 'reason-list' });
    const maxN = Math.max(1, denom || 1, ...items.map((x) => x.n || 0));
    const buildRow = (item) => {
      const fill = h('span', { class: 'reason-bar-fill' });
      fill.style.width = `${Math.max(3, Math.round((item.n / maxN) * 100))}%`;
      const clickable = Boolean(stage && item.id);
      const tip = (item.id ? `${item.id}: ` : '') + item.text + (item.alone ? ` (${fmt(item.alone)} on this criterion alone)` : '');
      return h(clickable ? 'button' : 'div', {
        type: clickable ? 'button' : null,
        class: 'reason-row',
        title: tip,
        onclick: clickable ? () => openCriterion(stage, item.id) : null,
      },
        h('div', { class: 'reason-text' }, item.id ? h('span', { class: 'reason-id' }, item.id) : null, item.text),
        h('div', { class: 'reason-bar-track', 'aria-hidden': 'true' }, fill),
        h('div', { class: 'reason-n' }, fmt(item.n)));
    };
    items.slice(0, limit).forEach((item) => add(wrap, buildRow(item)));
    if (items.length > limit) {
      const extra = items.slice(limit).map((item) => { const row = buildRow(item); row.hidden = true; return row; });
      extra.forEach((row) => add(wrap, row));
      let expanded = false;
      const btn = h('button', {
        type: 'button',
        class: 'link-btn branch-more',
        onclick: () => {
          expanded = !expanded;
          extra.forEach((row) => { row.hidden = !expanded; });
          btn.textContent = expanded ? 'Show fewer' : `Show ${items.length - limit} more`;
        },
      }, `Show ${items.length - limit} more`);
      add(wrap, btn);
    }
    return wrap;
  };

  const prismaRow = ({ label, n, pct, view, final, branchTitle, branchSub, reasons, denom, stage, summary }) => {
    const fill = h('span', { class: 'funnel-fill' });
    fill.style.width = `${n ? Math.max(3, Math.min(100, Math.round((n / totalDenom) * 100))) : 0}%`;
    const [done, size] = view && ov.lanes[view] ? progress(view) : [0, 0];
    const stale = view && ov.superseded[view];
    const nodeTag = view ? 'button' : 'div';
    const node = h(nodeTag, {
      type: view ? 'button' : null,
      class: 'stage-node',
      onclick: view ? () => go(view) : null,
    },
      h('div', { class: 'stage-top' },
        h('span', { class: 'stage-label' }, label),
        pct ? h('span', { class: 'stage-pct' }, pct) : null),
      h('div', { class: 'stage-count' }, fmt(n)),
      h('div', { class: 'funnel-track', 'aria-hidden': 'true' }, fill),
      size ? h('div', { class: 'stage-foot' },
        h('span', {}, `${fmt(done)} of ${fmt(size)} reviewed`)) : null,
      stale ? h('div', { class: 'flag' }, `${fmt(stale)} re-opened`) : null);

    const body = h('div', { class: 'branch-body' });
    if (branchTitle) {
      add(body, h('div', { class: 'branch-head' },
        h('span', { class: 'branch-title' }, branchTitle),
        branchSub ? h('span', { class: 'branch-sub' }, branchSub) : null));
    }
    if (reasons && reasons.length) add(body, reasonList(reasons, denom, stage));
    if (summary) add(body, h('p', { class: 'branch-summary' }, summary));

    const hasBranch = Boolean(branchTitle && !final);
    return h('div', { class: 'prisma-row' + (final ? ' final' : '') },
      node,
      h('div', { class: 'branch-cell', 'aria-hidden': 'true' }, hasBranch ? h('div', { class: 'branch-line' }) : null),
      body);
  };

  const excl = rep.exclusions || {};
  const abReasons = (excl.abstract || []).filter((item) => item.n > 0);
  const ftReasons = (excl.fulltext || []).filter((item) => item.n > 0);
  const rec = ov.neurostore_records;
  const noRecReasons = rec && rec.without_record
    ? rec.without_record.map((w) => ({ id: null, text: w.reason, n: w.studies }))
    : [];
  const notRetrieved = (r.unavailable || 0) + (r.not_gathered || 0);
  const abSum = abReasons.reduce((acc, item) => acc + item.n, 0);
  const ftSum = ftReasons.reduce((acc, item) => acc + item.n, 0);
  const targetList = rep.targets || [];
  const mappedSummary = targetList.length
    ? targetList.map((t) => `${humanize(t.name)} (${fmt(t.studies)} ${t.studies === 1 ? 'study' : 'studies'})`).join(' · ')
    : 'No meta-analyses defined.';

  const prisma = h('div', { class: 'prisma' },
    prismaRow({
      label: 'Records identified', n: totalRecords, pct: pilotSample ? '' : pctLabel(totalRecords),
      summary: rep.neurostore_search ? 'Retrieved from NeuroStore coordinate database.' : 'Retrieved from PubMed search query.',
    }),
    pilotSample ? prismaRow({
      label: 'In the pilot sample', n: pilotSample, pct: '100%',
      branchTitle: `${fmt(totalRecords - pilotSample)} not in the pilot`,
      branchSub: 'Judged when the full review runs',
      summary: `The pilot judges a sample of ${fmt(pilotSample)} of the ${fmt(totalRecords)} records. The counts below are for this sample only.`,
    }) : null,
    prismaRow({
      label: 'Passed abstract screening', n: (a.include || 0) + (a.uncertain || 0), pct: pctLabel((a.include || 0) + (a.uncertain || 0)),
      view: 'abstract',
      branchTitle: `${fmt(a.exclude)} excluded at abstract screening`,
      branchSub: abSum > (a.exclude || 0) ? 'Select a criterion to inspect its studies' : (a.uncertain ? `${fmt(a.uncertain)} passed as uncertain` : ''),
      reasons: abReasons, denom: a.exclude || 1, stage: 'abstract',
      summary: !abReasons.length && a.pending ? `${fmt(a.pending)} abstracts not judged yet.` : '',
    }),
    prismaRow({
      label: rec ? 'With record or full text' : 'Full texts retrieved', n: (r.available || 0) + (r.incomplete || 0),
      pct: pctLabel((r.available || 0) + (r.incomplete || 0)),
      branchTitle: notRetrieved ? `${fmt(notRetrieved)} unavailable` : '',
      branchSub: notRetrieved ? 'Reported as unavailable, not excluded' : '',
      reasons: noRecReasons, denom: notRetrieved || 1,
      summary: !notRetrieved
        ? (rec ? 'Every abstract-passing study had a NeuroStore record or full text.' : 'Every abstract-passing study had a retrieved full text.')
        : (!noRecReasons.length ? 'No full text available from configured sources.' : ''),
    }),
    prismaRow({
      label: 'Included at full text', n: f.include || 0, pct: pctLabel(f.include || 0),
      view: 'fulltext',
      branchTitle: `${fmt(f.exclude)} excluded at full text` + (f.text_incomplete ? ` · ${fmt(f.text_incomplete)} incomplete` : ''),
      branchSub: ftSum > (f.exclude || 0) ? 'Select a criterion to inspect its studies' : '',
      reasons: ftReasons, denom: f.exclude || 1, stage: 'fulltext',
      summary: !ftReasons.length && f.pending ? `${fmt(f.pending)} full texts not judged yet.` : '',
    }),
    prismaRow({
      label: 'Included in maps', n: ov.in_map || 0, pct: pctLabel(ov.in_map || 0),
      view: 'targets', final: true,
      branchTitle: ov.in_no_map ? `${fmt(ov.in_no_map)} included at full text, in no map` : '',
      summary: mappedSummary,
    }));

  const flowSec = h('section', { class: 'report-section' },
    h('div', { class: 'section-head' },
      h('h2', {}, 'Study selection'),
      h('button', { type: 'button', class: 'btn primary cta', onclick: () => go(nextStage) },
        nextDone ? 'Continue auditing decisions ›' : 'Audit decisions & give feedback ›')),
    h('p', { class: 'section-sub' }, nextDone
      ? 'Click Continue auditing decisions to pick up where you left off.'
      : 'Click Audit decisions & give feedback to begin your review. You agree or disagree with the judges, one decision at a time, and can go back and change any verdict. Your verdicts are feedback—decisions stay unchanged until you click Finish review and approve any proposed criteria edits.'),
    prisma,
    rec ? h('p', { class: 'prisma-note' },
      `${plural(rec.judged_from_record, 'study was', 'studies were')} judged from NeuroStore's study record rather than the full article` +
      (rec.judged_from_article ? `, and ${plural(rec.judged_from_article, 'study', 'studies')} from the full article where no record was available.` : '.')) : null);
  // Post-results: Convergence maps come first so the brain results sit immediately above the fold.
  // Pilot / pre-results: Convergence maps are omitted completely.
  const showMaps = !ov.pilot && rep.has_maps && targetList.length > 0;
  if (showMaps) {
    add(page, buildMapsSection(rep));
  }

  add(page, flowSec);

  // Audit checks (only shown when relevant)
  if (ov.known.length) {
    const tone = { bad: 'dropped', warn: 'unsure', ok: 'kept', wait: 'muted' };
    const inMapCount = ov.known.filter((k) => k.tone === 'ok').length;
    const row = (k) => h('tr', {},
      h('td', {}, k.view ? h('button', { class: 'btn link plain clip', title: k.title, onclick: () => follow({ view: k.view, pmid: k.pmid }) }, k.title || 'PMID ' + k.pmid)
        : h('span', { class: 'clip', title: k.title }, k.title || 'PMID ' + k.pmid)),
      h('td', { class: tone[k.tone] }, k.outcome),
      h('td', { class: 'small muted' }, h('span', { class: 'clip', title: k.reason }, k.deciding.map((c) => [critChip(c), ' ']), k.reason)));
    const out = ov.known.filter((k) => k.tone !== 'ok'), ok = ov.known.filter((k) => k.tone === 'ok');
    add(page, h('section', { class: 'report-section' },
      h('div', { class: 'section-head' }, h('h2', {}, 'Studies you named'), h('span', { class: 'subtle num' }, `${fmt(inMapCount)} of ${fmt(ov.known.length)} in a map`)),
      out.length ? h('table', { class: 'plain named' }, out.map(row)) : null,
      ok.length ? h('details', {}, h('summary', { class: 'small' }, `${fmt(ok.length)} in a map`), h('table', { class: 'plain named' }, ok.map(row))) : null));
  }

  if (ov.checks.length) {
    add(page, h('section', { class: 'report-section' },
      h('h2', {}, 'Worth a look'),
      h('div', {}, ov.checks.map((c) => h('button', { class: 'check-row', onclick: () => follow(c.go) },
        h('span', {}, h('span', { class: 'what' }, c.text), h('span', { class: 'small muted' }, c.detail)),
        h('span', { class: 'go' }, '›'))))));
  }

  // In pilot / pre-results mode, show target selection counts if analyses exist (no Convergence maps section).
  if (!showMaps) {
    const tc = ov.target_counts || [];
    if (tc.some((t) => t.considered)) {
      const openTarget = (name) => { Object.assign(targetsUi(), { cur: name, row: null }); go('targets'); };
      add(page, h('section', { class: 'report-section' },
        h('div', { class: 'section-head' },
          h('h2', {}, 'Meta-analyses'),
          h('button', { type: 'button', class: 'link-btn', onclick: () => go('targets') }, 'Inspect selected analyses ›')),
        h('table', { class: 'plain' },
          h('tr', {}, h('th', {}, 'Meta-analysis'), h('th', { class: 'num' }, 'Studies'), h('th', { class: 'num' }, 'Selected analyses'),
            h('th', { class: 'num' }, 'Left out (global criteria)'), h('th', { class: 'num' }, 'Left out (local criteria)')),
          tc.map((t) => h('tr', {},
            h('td', {}, h('button', { class: 'btn link', onclick: () => openTarget(t.name) }, humanize(t.name))),
            h('td', { class: 'num' }, fmt(t.studies)),
            h('td', { class: 'num' }, fmt(t.analyses)),
            h('td', { class: 'num muted' }, fmt(t.out_shared)),
            h('td', { class: 'num muted' }, fmt(t.out_own)))))));
    }
  }

  // Method & protocol tucked behind a collapsed top-level accordion
  add(page, buildMethodSection(ov, rep));

  set(main, page);
  if (showMaps) mountMapsViewer(rep);
}

function buildMapsSection(rep) {
  const targets = rep.targets || [];
  if (!S.mapUi.visible) S.mapUi.visible = new Set([0]);
  if (S.mapUi.focused >= targets.length) S.mapUi.focused = 0;

  return h('section', { class: 'report-section', id: 'maps-section' },
    h('div', { class: 'section-head' },
      h('h2', {}, 'Convergence maps'),
      h('button', { type: 'button', class: 'link-btn', onclick: () => go('targets') }, 'Audit selected analyses ›')),
    h('div', { class: 'map-grid' },
      h('div', { class: 'viewer-stack', id: 'rep-viewer-stack' },
        h('div', { class: 'viewer' },
          h('canvas', { id: 'rep-gl' }),
          h('div', { class: 'status', id: 'rep-status' }, 'Loading brain viewer...')),
        h('div', { class: 'toolbar' },
          h('div', { class: 'toolbar-row' },
            h('div', { class: 'toolbar-group' },
              h('div', { class: 'segmented', role: 'group', 'aria-label': 'Statistical map' },
                h('button', { type: 'button', id: 'rep-mode-corr', 'aria-pressed': String(!S.mapUi.uncorr) }, 'FDR corrected'),
                h('button', { type: 'button', id: 'rep-mode-uncorr', 'aria-pressed': String(S.mapUi.uncorr) }, 'Uncorrected')),
              h('label', { class: 'slider-control', for: 'rep-thr' },
                h('span', {}, 'Threshold z'),
                h('input', { type: 'range', id: 'rep-thr', min: '0', max: '6', step: '0.01', value: '1.96' }),
                h('span', { class: 'slider-val', id: 'rep-thr-v' }, '1.96')),
              h('label', { class: 'slider-control', for: 'rep-opacity', id: 'rep-opacity-wrap', hidden: true },
                h('span', {}, 'Opacity'),
                h('input', { type: 'range', id: 'rep-opacity', min: '25', max: '100', step: '5', value: String(Math.round(S.mapUi.opacity * 100)) }),
                h('span', { class: 'slider-val', id: 'rep-opacity-v' }, `${Math.round(S.mapUi.opacity * 100)}%`))),
            h('button', { type: 'button', class: 'util-btn', id: 'rep-save-png' }, 'Save PNG')),
          h('div', { class: 'toolbar-row' },
            h('div', { class: 'toolbar-group' },
              h('label', { class: 'check-control', for: 'rep-outline' }, h('input', { type: 'checkbox', id: 'rep-outline', checked: true }), ' Cluster outlines'),
              h('label', { class: 'check-control', for: 'rep-neg' }, h('input', { type: 'checkbox', id: 'rep-neg' }), ' Negative values'),
              h('label', { class: 'check-control', for: 'rep-xhair' }, h('input', { type: 'checkbox', id: 'rep-xhair', checked: true }), ' Crosshair')),
            h('div', { class: 'readout', id: 'rep-readout', 'aria-live': 'polite' })))),
      h('aside', { class: 'maps-panel', id: 'rep-maps-panel' },
        h('div', { class: 'maps-panel-head' },
          h('h3', {}, 'Maps'),
          targets.length > 1 ? h('button', { type: 'button', class: 'link-btn', id: 'rep-overlay-toggle' }, 'Overlay all') : null),
        h('div', { class: 'maps-list', id: 'rep-maps-list' }),
        h('p', { class: 'maps-panel-foot', id: 'rep-maps-hint' },
          targets.length > 1
            ? 'Use checkboxes to overlay multiple maps in distinct colors. Select a map to view its cluster report and contributing studies below.'
            : 'Select a cluster peak below to move the viewer crosshair.'))),
    h('div', { class: 'disclosures' },
      h('details', { class: 'disclosure', id: 'rep-cluster-disclosure' },
        h('summary', {}, h('span', { class: 'summary-title' }, h('span', {}, 'Cluster report'), h('span', { class: 'summary-meta', id: 'rep-cluster-meta' }))),
        h('div', { class: 'disclosure-body' },
          h('p', { class: 'subtle' }, 'Corrected peak and subpeak MNI coordinates. Select a row to move the viewer crosshair to that peak.'),
          h('div', { class: 'table-wrap cluster-wrap' }, h('table', { class: 'data-table', id: 'rep-clusters' })))),
      h('details', { class: 'disclosure', id: 'rep-studies-disclosure' },
        h('summary', {}, h('span', { class: 'summary-title' }, h('span', {}, 'Contributing studies'), h('span', { class: 'summary-meta', id: 'rep-studies-meta' }))),
        h('div', { class: 'disclosure-body' },
          h('div', { class: 'studies-bar' },
            h('input', { type: 'search', class: 'search-input', id: 'rep-study-filter', placeholder: 'Filter by title, author, analysis, or PMID', 'aria-label': 'Filter contributing studies' }),
            h('span', { class: 'subtle num', id: 'rep-study-filter-count' })),
          h('div', { class: 'table-wrap studies-wrap' }, h('table', { class: 'data-table', id: 'rep-studies' }))))));
}

function mountMapsViewer(rep) {
  const targets = rep.targets || [];
  const ui = S.mapUi;
  const byId = (id) => document.getElementById(id);
  const pal = (i) => LAYER_PALETTE[i % LAYER_PALETTE.length];
  const setStatus = (txt) => { const s = byId('rep-status'); if (s) { s.textContent = txt || ''; s.hidden = !txt; } };
  const defThr = (t, ov) => {
    if (!ui.uncorr && t.map && t.map.min_z != null) return Math.floor(t.map.min_z * 100) / 100;
    if (!ui.uncorr && t.map && t.map.voxels === 0) return Math.max(Math.abs((ov && ov.global_min) || 0), (ov && ov.global_max) || 0, 2.58);
    return 2.58;
  };

  function syncModeButtons() {
    const c = byId('rep-mode-corr'), u = byId('rep-mode-uncorr');
    if (c) c.setAttribute('aria-pressed', String(!ui.uncorr));
    if (u) u.setAttribute('aria-pressed', String(ui.uncorr));
  }

  function renderStudies(t) {
    const filterEl = byId('rep-study-filter'), countEl = byId('rep-study-filter-count'), tbl = byId('rep-studies');
    if (!tbl) return;
    const q = ((filterEl && filterEl.value) || '').trim().toLowerCase();
    const all = (t && t.included) || [];
    const rows = q ? all.filter((s) => [s.title, s.authors, s.journal, String(s.year || ''), String(s.pmid || ''), (s.analyses || []).join(' ')].join(' ').toLowerCase().includes(q)) : all;
    if (countEl) countEl.textContent = q ? `Showing ${fmt(rows.length)} of ${plural(all.length, 'study', 'studies')}` : plural(all.length, 'study', 'studies');
    const tbody = h('tbody', {}, rows.map((s) => {
      const firstAuthor = s.authors ? s.authors.split(',')[0] + (s.authors.includes(',') ? ' et al.' : '') : '';
      const subline = [firstAuthor, s.year, s.journal, s.source === 'neurostore' ? 'NeuroStore record' : ''].filter(Boolean).join(' · ');
      return h('tr', {},
        h('td', {}, h('div', { class: 'study-title' }, s.title || s.pmid), subline ? h('div', { class: 'study-meta' }, subline) : null),
        h('td', { class: 'analyses-cell' }, (s.analyses || []).join('; ')),
        h('td', { class: 'num' }, h('a', { href: `https://pubmed.ncbi.nlm.nih.gov/${encodeURIComponent(s.pmid)}/`, target: '_blank', rel: 'noopener noreferrer' }, s.pmid)));
    }));
    if (!rows.length) add(tbody, h('tr', {}, h('td', { class: 'empty', colspan: '3' }, all.length ? 'No contributing studies match this filter.' : 'No analysis was selected for this map.')));
    set(tbl, h('thead', {}, h('tr', {}, h('th', {}, 'Study'), h('th', {}, 'Analyses included'), h('th', { class: 'num' }, 'PMID'))), tbody);
  }

  function drawFocused() {
    const t = targets[ui.focused];
    if (!t) return;
    const label = humanize(t.name);
    const nPeaks = (t.clusters || []).length;
    const cm = byId('rep-cluster-meta'), sm = byId('rep-studies-meta'), ct = byId('rep-clusters');
    if (cm) cm.textContent = `${label} · ${nPeaks ? plural(nPeaks, 'peak') : 'no significant clusters'}`;
    if (sm) sm.textContent = `${label} · ${plural((t.included || []).length, 'study', 'studies')}`;
    if (ct) {
      const tbody = h('tbody', {});
      if (!nPeaks) add(tbody, h('tr', {}, h('td', { class: 'empty', colspan: '4' }, t.has_corrected ? 'No cluster reaches significance after correction.' : 'No map fitted for this meta-analysis.')));
      else {
        for (const c of t.clusters) {
          const row = h('tr', {
            class: 'go ' + (c.sub ? 'sub' : 'peak'),
            tabindex: '0',
            onclick: () => goTo(c.xyz, row, true),
            onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); goTo(c.xyz, row, true); } },
          },
            h('td', { class: 'data' }, c.id),
            h('td', { class: 'data' }, c.xyz.map((v) => Math.round(v)).join(', ')),
            h('td', { class: 'num' }, c.peak.toFixed(2)),
            h('td', { class: 'num' }, c.mm3 == null ? '' : fmt(c.mm3)));
          add(tbody, row);
        }
      }
      set(ct, h('thead', {}, h('tr', {}, h('th', {}, 'ID'), h('th', {}, 'MNI (x, y, z)'), h('th', { class: 'num' }, 'Peak z'), h('th', { class: 'num' }, 'Volume (mm³)'))), tbody);
    }
    const filterEl = byId('rep-study-filter');
    if (filterEl) filterEl.value = '';
    renderStudies(t);
  }

  function drawList() {
    const list = byId('rep-maps-list');
    if (!list) return;
    const toggleBtn = byId('rep-overlay-toggle');
    if (toggleBtn) {
      const allVis = targets.every((t, i) => !(ui.uncorr ? t.has_uncorrected : t.has_corrected) || ui.visible.has(i));
      toggleBtn.textContent = allVis ? 'Focus active only' : 'Overlay all';
    }
    set(list, targets.map((t, i) => {
      const p = pal(i);
      const hasData = Boolean(ui.uncorr ? t.has_uncorrected : t.has_corrected);
      const isVis = ui.visible.has(i) && hasData;
      const isFocus = i === ui.focused;
      const cb = h('input', {
        type: 'checkbox', checked: isVis, disabled: !hasData,
        'aria-label': `Show ${humanize(t.name)} in brain viewer`,
        onchange: () => {
          if (cb.checked) { ui.visible.add(i); if (ui.visible.size === 1) ui.focused = i; }
          else { ui.visible.delete(i); if (ui.focused === i && ui.visible.size) ui.focused = [...ui.visible][0]; }
          drawList(); drawFocused(); syncOverlays();
        },
      });
      const swatch = h('span', { class: 'swatch', 'aria-hidden': 'true' });
      swatch.style.background = p.hex;
      if (!isVis) swatch.style.opacity = '0.35';
      const item = h('div', { class: 'map-item' + (isVis ? ' visible' : '') + (isFocus ? ' focused' : '') },
        h('label', { class: 'map-toggle' }, cb, swatch),
        h('button', {
          type: 'button', class: 'map-select', 'aria-current': isFocus ? 'true' : null,
          onclick: () => { ui.focused = i; if (hasData && !ui.visible.has(i)) ui.visible.add(i); drawList(); drawFocused(); syncOverlays(); },
        },
          h('div', { class: 'map-title-line' },
            h('span', { class: 'map-name' }, humanize(t.name)),
            t.map && t.map.max_z != null ? h('span', { class: 'map-peak' }, `z = ${t.map.max_z.toFixed(2)}`) : null),
          h('div', { class: 'map-stats' }, `${plural(t.studies || 0, 'study', 'studies')} · ${plural(t.analyses || 0, 'analysis', 'analyses')}`),
          t.map && t.map.voxels != null ? h('div', { class: 'map-stats' }, `${fmt(t.map.voxels)} sig. voxels (p < ${t.map.alpha})`) : (!hasData ? h('div', { class: 'map-stats' }, 'No map fitted') : null),
          t.studies != null && t.studies < 17 ? h('div', { class: 'map-warn' }, 'Fewer than 17 studies: interpret with caution') : null));
      item.style.setProperty('--layer-color', p.hex);
      return item;
    }));
  }

  function applySettings() {
    const nv = ui.nv;
    if (!nv || !ui.loaded.length) return;
    const multi = ui.loaded.length > 1;
    const thrEl = byId('rep-thr'), thrV = byId('rep-thr-v'), opV = byId('rep-opacity-v');
    const sliderVal = thrEl ? Number(thrEl.value) : 2.58;
    if (thrV) thrV.textContent = sliderVal.toFixed(2);
    if (opV) opV.textContent = `${Math.round(ui.opacity * 100)}%`;
    const negChecked = !!(byId('rep-neg') && byId('rep-neg').checked);
    const outChecked = !!(byId('rep-outline') && byId('rep-outline').checked);
    const xhChecked = !!(byId('rep-xhair') && byId('rep-xhair').checked);
    for (const item of ui.loaded) {
      const v = ui.customThr != null ? sliderVal : item.def;
      item.ov.cal_min = v; item.ov.cal_max = item.top;
      item.ov.cal_minNeg = -item.top; item.ov.cal_maxNeg = -v;
      item.ov.colormapNegative = negChecked ? item.pal.neg : '';
      item.ov.opacity = multi ? ui.opacity : 1;
      item.ov.alphaThreshold = outChecked ? 5 : 0;
    }
    nv.overlayOutlineWidth = outChecked ? 2 : 0;
    nv.setCrosshairWidth(xhChecked ? 1 : 0);
    nv.setInterpolation(true);
    nv.updateGLVolume();
  }

  let readyPromise;
  async function goTo(xyz, row, scrollIntoView) {
    document.querySelectorAll('#rep-clusters tr.on').forEach((r) => r.classList.remove('on'));
    if (row) row.classList.add('on');
    const nv = await readyPromise;
    if (!nv || !byId('rep-gl')) return;
    nv.scene.crosshairPos = nv.mm2frac(xyz);
    nv.createOnLocationChange();
    nv.drawScene();
    if (scrollIntoView) {
      const v = document.querySelector('#maps-section .viewer');
      if (v) { const rc = v.getBoundingClientRect(); if (rc.top < 0 || rc.bottom > window.innerHeight) v.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); }
    }
  }

  async function syncOverlays() {
    syncModeButtons();
    const seq = ++ui.seq;
    const nv = await readyPromise;
    if (!nv || seq !== ui.seq || !byId('rep-gl')) return;
    while (nv.volumes.length > 1) nv.removeVolume(nv.volumes[nv.volumes.length - 1]);
    ui.loaded = [];

    const kind = ui.uncorr ? 'uncorrected' : 'corrected';
    const toLoad = [...ui.visible].sort((a, b) => a - b)
      .map((idx) => ({ idx, target: targets[idx] }))
      .filter((x) => x.target && (ui.uncorr ? x.target.has_uncorrected : x.target.has_corrected));
    const opWrap = byId('rep-opacity-wrap');
    if (!toLoad.length) {
      setStatus(ui.visible.size ? `No ${kind} map available for the selected meta-analyses.` : 'Select at least one map on the right to display it.');
      if (opWrap) opWrap.hidden = true;
      const rd = byId('rep-readout'); if (rd) rd.replaceChildren();
      nv.updateGLVolume();
      return;
    }
    setStatus('');
    const multi = toLoad.length > 1;
    if (opWrap) opWrap.hidden = !multi;
    for (const entry of toLoad) {
      if (seq !== ui.seq) return;
      const p = pal(entry.idx);
      const buf = await fetchMapBuffer(`${encodeURIComponent(entry.target.name)}/${kind}`);
      if (seq !== ui.seq) return;
      const showBar = !multi || entry.idx === ui.focused || (toLoad.every((x) => x.idx !== ui.focused) && entry === toLoad[0]);
      const ov = await nv.addVolumeFromUrl({
        url: `${entry.target.name}_${ui.uncorr ? 'z' : 'z_fdr'}.nii.gz`,
        name: `${entry.target.name}_${ui.uncorr ? 'z' : 'z_fdr'}.nii.gz`,
        buffer: buf, colormap: p.cmap, colormapNegative: '',
        opacity: multi ? ui.opacity : 1, cal_min: 0, cal_max: 6, colorbarVisible: showBar,
      });
      if (seq !== ui.seq) return;
      const top = Math.max(Math.abs(ov.global_min || 0), ov.global_max || 0, 2.58);
      ui.loaded.push({ idx: entry.idx, target: entry.target, ov, pal: p, top, def: defThr(entry.target, ov) });
    }
    const maxTop = Math.max(...ui.loaded.map((x) => x.top), 2.58);
    const focusItem = ui.loaded.find((x) => x.idx === ui.focused) || ui.loaded[0];
    const thr = byId('rep-thr');
    if (thr) { thr.max = maxTop.toFixed(2); thr.value = (ui.customThr != null ? Math.min(ui.customThr, maxTop) : focusItem.def).toFixed(2); }
    const negEl = byId('rep-neg');
    const hasNeg = ui.loaded.some((x) => (x.ov.global_min || 0) < 0);
    if (negEl) { negEl.disabled = !hasNeg; if (!hasNeg) negEl.checked = false; }
    applySettings();
    const ft = targets[ui.focused];
    if (ft && ft.clusters && ft.clusters.length && !ui.uncorr && ui.visible.has(ui.focused)) {
      goTo(ft.clusters[0].xyz, document.querySelector('#rep-clusters tr.go'), false);
    }
  }

  readyPromise = (async () => {
    const canvas = byId('rep-gl');
    if (!canvas) return null;
    const probe = document.createElement('canvas');
    if (!probe.getContext('webgl2')) {
      setStatus('The interactive brain viewer requires WebGL 2. The cluster report and contributing studies remain available below.');
      return null;
    }
    try {
      const nvLib = await ensureNiivue();
      const tplBuf = await fetchMapBuffer('template');
      if (!byId('rep-gl')) return null;
      const nv = new nvLib.Niivue({ show3Dcrosshair: true, backColor: [0.035, 0.043, 0.059, 1], isColorbar: true, crosshairColor: [0.35, 0.78, 1, 1] });
      nv.attachToCanvas(byId('rep-gl'));
      nv.opts.multiplanarShowRender = nvLib.SHOW_RENDER.ALWAYS;
      nv.overlayOutlineWidth = 2;
      nv.setSliceMM(false);
      nv.onLocationChange = (loc) => {
        const vals = loc && loc.values, rd = byId('rep-readout');
        if (!vals || !vals.length || !rd) return;
        const base = vals[1] || vals[0];
        if (!base || !base.mm) return;
        const [x, y, z] = base.mm;
        const parts = [h('span', { class: 'readout-item' }, h('span', { class: 'coord-label' }, 'MNI'), `${Math.round(x)}, ${Math.round(y)}, ${Math.round(z)}`)];
        if (ui.loaded.length === 1 && vals[1]) {
          parts.push(h('span', { class: 'readout-item' }, h('span', { class: 'coord-label' }, 'z ='), Number(vals[1].value).toFixed(2)));
        } else if (ui.loaded.length > 1) {
          ui.loaded.forEach((item, k) => {
            const v = vals[k + 1]; if (!v) return;
            const dot = h('span', { class: 'swatch', 'aria-hidden': 'true' }); dot.style.background = item.pal.hex;
            parts.push(h('span', { class: 'readout-item' }, dot, h('span', { class: 'coord-label' }, humanize(item.target.name)), Number(v.value).toFixed(2)));
          });
        }
        set(rd, parts);
      };
      await nv.addVolumeFromUrl({ url: 'mni152_2mm.nii.gz', name: 'mni152_2mm.nii.gz', buffer: tplBuf, colormap: 'gray', opacity: 1, colorbarVisible: false });
      nv.setSliceType(nv.sliceTypeMultiplanar);
      ui.nv = nv;
      setStatus('');
      return nv;
    } catch (e) {
      setStatus('Brain viewer unavailable: ' + e.message + '. The cluster report and contributing studies remain available below.');
      return null;
    }
  })();

  // Bind toolbar & panel controls
  byId('rep-mode-corr').addEventListener('click', () => { if (!ui.uncorr) return; ui.uncorr = false; ui.customThr = null; drawList(); syncOverlays(); });
  byId('rep-mode-uncorr').addEventListener('click', () => { if (ui.uncorr) return; ui.uncorr = true; ui.customThr = null; drawList(); syncOverlays(); });
  const ovToggle = byId('rep-overlay-toggle');
  if (ovToggle) ovToggle.addEventListener('click', () => {
    const allVis = targets.every((t, i) => !(ui.uncorr ? t.has_uncorrected : t.has_corrected) || ui.visible.has(i));
    if (allVis) ui.visible = new Set([ui.focused]);
    else targets.forEach((t, i) => { if (ui.uncorr ? t.has_uncorrected : t.has_corrected) ui.visible.add(i); });
    drawList(); syncOverlays();
  });
  byId('rep-thr').addEventListener('input', () => { ui.customThr = Number(byId('rep-thr').value); applySettings(); });
  byId('rep-opacity').addEventListener('input', () => { ui.opacity = Number(byId('rep-opacity').value) / 100; applySettings(); });
  for (const idName of ['rep-outline', 'rep-neg', 'rep-xhair']) byId(idName).addEventListener('input', applySettings);
  byId('rep-save-png').addEventListener('click', () => {
    if (!ui.nv || !ui.loaded.length) return;
    const stem = ui.loaded.length === 1 ? ui.loaded[0].target.name : `${S.ov.name || 'maps'}_overlay`;
    const filename = `${stem}_${ui.uncorr ? 'uncorrected' : 'fdr'}.png`;
    if (typeof ui.nv.saveScene === 'function') { ui.nv.saveScene(filename); return; }
    ui.nv.drawScene();
    const link = h('a', { href: byId('rep-gl').toDataURL('image/png'), download: filename });
    link.click();
  });
  byId('rep-study-filter').addEventListener('input', () => renderStudies(targets[ui.focused]));

  const stack = byId('rep-viewer-stack'), panel = byId('rep-maps-panel');
  if (stack && panel && typeof ResizeObserver === 'function') {
    const syncH = () => {
      if (window.innerWidth > 960) { const ht = Math.round(stack.getBoundingClientRect().height); if (ht > 200) panel.style.height = ht + 'px'; }
      else panel.style.height = '';
    };
    new ResizeObserver(syncH).observe(stack);
  }

  drawList();
  drawFocused();
  syncOverlays();
}

function buildMethodSection(ov, rep) {
  const search = rep.search || {};
  const range = search.date_from || search.date_to
    ? `covering ${search.date_from || 'any start date'} to ${search.date_to || 'present'}`
    : 'across all publication years';
  const prose = [
    h('p', {}, `Candidate studies were identified through a ${rep.neurostore_search ? 'NeuroStore' : 'PubMed'} search ${range}. ` +
      `Automated judge sessions screened abstracts, then ${ov.neurostore_records ? "NeuroStore's structured study records" : 'full-text articles'}, ` +
      'against the numbered protocol criteria below, and selected eligible analyses for each meta-analysis. ' +
      'Every decision records its judge model and protocol version.'),
  ];
  const targets = rep.targets || [];
  const t0 = targets.find((t) => t.estimator);
  if (t0 && t0.estimator) {
    const estName = ESTIMATOR_LABELS[String(t0.estimator).toLowerCase()] || String(t0.estimator).toUpperCase();
    const unknownTargets = targets.filter((t) => t.unknown_space && t.unknown_space.points_with_unknown_space);
    const unknownNote = unknownTargets.length
      ? ' ' + unknownTargets.map((t) => `${humanize(t.name)}: ${plural(t.unknown_space.points_with_unknown_space, 'peak')} without a stated coordinate space ${t.unknown_space.policy === 'exclude' ? 'excluded' : 'treated as MNI'}`).join('; ') + '.'
      : '';
    prose.push(h('p', {}, `Coordinate-based convergence maps were estimated using ${estName} with ${String(t0.corrector).toUpperCase()} multiple-comparisons correction in NiMARE.${unknownNote}`));
  }

  const critGrid = (obj) => h('div', { class: 'crit-grid' },
    Object.entries(obj || {}).flatMap(([k, v]) => [h('span', { class: 'id' }, k), h('span', {}, v)]));
  const crit = rep.criteria || {};
  const selBody = h('div', { class: 'disclosure-body' });
  if (crit.selection_global && Object.keys(crit.selection_global).length) {
    add(selBody, h('div', {}, h('div', { class: 'crit-group-title' }, 'Global criteria (every meta-analysis)'), critGrid(crit.selection_global)));
  }
  for (const [name, cMap] of Object.entries(crit.selection_targets || {})) {
    add(selBody, h('div', {}, h('div', { class: 'crit-group-title' }, humanize(name)), critGrid(cMap)));
  }

  const disclosures = h('div', { class: 'disclosures' },
    h('details', { class: 'disclosure' }, h('summary', {}, 'Abstract screening criteria'), h('div', { class: 'disclosure-body' }, critGrid(crit.abstract))),
    h('details', { class: 'disclosure' }, h('summary', {}, ov.neurostore_records ? 'Full-text (record) screening criteria' : 'Full-text screening criteria'),
      h('div', { class: 'disclosure-body' }, critGrid(crit.fulltext))),
    h('details', { class: 'disclosure' }, h('summary', {}, 'Analysis selection criteria'), selBody));

  if (rep.boilerplate) {
    const cleanBoiler = rep.boilerplate.replace(/\\cite[pt]?\{[^}]*\}|\\citealt\{[^}]*\}/g, '').replace(/\s+([.,])/g, '$1');
    const copyStatus = h('span', { class: 'subtle', 'aria-live': 'polite' });
    add(disclosures, h('details', { class: 'disclosure' }, h('summary', {}, 'NiMARE analysis description'),
      h('div', { class: 'disclosure-body' }, h('div', { class: 'boiler-wrap' },
        h('p', { class: 'boiler' }, cleanBoiler),
        h('div', { class: 'boiler-actions' },
          h('button', { type: 'button', class: 'util-btn', onclick: async () => {
            try { await navigator.clipboard.writeText(cleanBoiler); copyStatus.textContent = 'Copied to clipboard.'; }
            catch (e) { copyStatus.textContent = 'Clipboard unavailable in this browser.'; }
          } }, 'Copy description'), copyStatus)))));
  }

  if (ov.unavailable && ov.unavailable.length) {
    const rec = ov.neurostore_records;
    add(disclosures, h('details', { class: 'disclosure', id: 'unavailable' },
      h('summary', {}, h('span', { class: 'summary-title' }, h('span', {}, 'Unavailable studies'),
        h('span', { class: 'summary-meta' }, `${plural(ov.unavailable.length, 'study', 'studies')} without ${rec ? 'record or full text' : 'full text'}`))),
      h('div', { class: 'disclosure-body' },
        h('p', { class: 'subtle' }, 'Reported as unavailable, not excluded. Abstracts judged include come first. ' +
          (rec ? 'List PMC or a local folder after the neurostore source and re-run retrieval to read their articles.' : 'Add full texts to a local folder and re-run retrieval.')),
        h('ul', { class: 'clean small' }, ov.unavailable.map((it) => h('li', {}, it.title || '(no title)',
          h('div', { class: 'tiny' }, it.abstract === 'uncertain' ? `abstract uncertain, passed to ${nextStageName()} · ` : '', it.no_record ? `${it.no_record} · ` : '', studyLinks(it))))))));
  }

  const methodMeta = [
    t0 && t0.estimator ? `${ESTIMATOR_LABELS[String(t0.estimator).toLowerCase()] || String(t0.estimator).toUpperCase()} · ${String(t0.corrector).toUpperCase()}` : null,
    `Protocol v${ov.protocol.version}`,
    'Search query & criteria',
  ].filter(Boolean).join(' · ');

  return h('section', { class: 'report-section method-section' },
    h('details', { class: 'disclosure method-disclosure', id: 'method-disclosure' },
      h('summary', {},
        h('span', { class: 'summary-title' },
          h('span', { class: 'method-heading' }, 'Method & protocol'),
          h('span', { class: 'summary-meta' }, methodMeta))),
      h('div', { class: 'disclosure-body' },
        h('div', { class: 'method-prose' }, prose),
        search.query ? h('div', { class: 'query-block' },
          h('span', { class: 'query-label' }, rep.neurostore_search ? 'NeuroStore search query' : 'PubMed search query'),
          search.query) : null,
        disclosures)));
}
// Open what a check or a named study points at.
const EVERY = { known: 1e9, close: 1e9, none_selected: 1e9, selected: 1e9 };
function follow(g) {
  if (g.anchor) {
    const parentMethod = document.getElementById('method-disclosure');
    const el = document.getElementById(g.anchor);
    if (el) {
      if (parentMethod && parentMethod.contains(el)) parentMethod.open = true;
      el.open = true;
      el.scrollIntoView({ block: 'start' });
    }
  } else if (g.view === 'targets') {
    Object.assign(targetsUi(), { cur: g.target, row: null, map: true });
    go('targets');
  } else {
    Object.assign(stageUi(g.view), { criterion: '', unreviewed: false, cell: null, cur: g.pmid || null,
      only: g.pmids ? { label: g.label, pmids: new Set(g.pmids) } : null, caps: g.pmid ? Object.assign({}, EVERY) : {} });
    go(g.view);
  }
}
function bar(fraction, width) {
  const el = h('span', { class: 'bar' });
  el.style.display = 'block';
  el.style.width = Math.max(2, Math.round((width || 180) * Math.min(1, fraction))) + 'px';
  return el;
}
// Inline style attributes are blocked by the page's content security policy, so widths are set
// through the element's style object.
function meter(fraction) {
  const fill = h('span', { class: 'fill' });
  fill.style.width = Math.round(100 * Math.min(1, fraction)) + '%';
  return h('span', { class: 'meter' }, fill);
}

// ------------------------------------------------------------------ stage views
function stageUi(stage) {
  // One object per stage, kept across renders: the filter, the current item, how much of each group is shown.
  const ui = S.ui[stage] || (S.ui[stage] = {});
  for (const [k, v] of Object.entries({ criterion: '', unreviewed: false, caps: {}, cur: null, cell: null, only: null })) {
    if (!(k in ui)) ui[k] = v;
  }
  return ui;
}
const reviewed = (stage, it) => (stage === 'selection' ? it.reviewed >= it.n_cells : !!it.verdict);

function groups(stage) {
  const { items, lanes } = S.data[stage], ui = stageUi(stage);
  return lanes.map((lane) => {
    let rows = items.filter((it) => it.lane === lane.id && (!ui.criterion || (it.deciding || []).includes(ui.criterion))
      && (!ui.only || ui.only.pmids.has(it.pmid)));
    if (ui.criterion) rows = rows.filter((it) => it.deciding.length === 1).concat(rows.filter((it) => it.deciding.length > 1));
    const total = rows.length, done = rows.filter((it) => reviewed(stage, it)).length;
    if (ui.unreviewed) rows = rows.filter((it) => !reviewed(stage, it) || it.pmid === ui.cur);
    const cap = ui.caps[lane.id] != null ? ui.caps[lane.id] : (total <= 15 ? total : 10);
    return { lane, total, done, rows, shown: rows.slice(0, cap) };
  });
}

async function viewStage(main, stage) {
  if (!S.data[stage]) S.data[stage] = await api('stage/' + stage);
  const data = S.data[stage], ui = stageUi(stage);
  if (!data.items.length) {
    const stale = S.ov.superseded[stage];
    set(main, h('div', { class: 'empty' }, h('h2', {}, 'No current decisions here yet'),
      h('p', {}, stale ? `${plural(stale, 'earlier decision')} at this stage ${stale === 1 ? 'is' : 'are'} no longer current: the criteria or the texts changed since, for example through an amendment. They are waiting for the judges. Select Reload after the stage has run again.`
        : 'The judges have not run this stage. Select Reload after it has run.')));
    return;
  }
  const gs = groups(stage), flat = gs.flatMap((g) => g.shown);
  if (!flat.some((it) => it.pmid === ui.cur)) {
    ui.cur = (flat.find((it) => !reviewed(stage, it)) || flat[0] || {}).pmid || null;
    ui.cell = null;
  }
  const move = (step) => {
    const i = flat.findIndex((it) => it.pmid === ui.cur);
    const next = flat[Math.max(0, Math.min(flat.length - 1, i + step))];
    if (next) { ui.cur = next.pmid; ui.cell = null; render(); }
  };
  S.advance = () => {
    const i = flat.findIndex((it) => it.pmid === ui.cur);
    const next = flat.slice(i + 1).find((it) => !reviewed(stage, it)) || flat.find((it) => !reviewed(stage, it) && it.pmid !== ui.cur);
    if (next) { ui.cur = next.pmid; ui.cell = null; }
    render();
  };
  Object.assign(S.keys, { j: () => move(1), k: () => move(-1) });

  // sidebar
  const crits = stage === 'selection' ? [] : Object.keys(data.criteria);
  const filters = h('div', { class: 'filters' });
  if (crits.length) {
    const sel = h('select', { 'aria-label': 'Filter by deciding criterion', onchange: (e) => { ui.criterion = e.target.value; ui.cur = null; render(); } },
      h('option', { value: '' }, 'Decided by any criterion'),
      crits.map((c) => h('option', { value: c, selected: ui.criterion === c }, `${c}: ${data.criteria[c].slice(0, 70)}`)));
    add(filters, sel);
  }
  if (ui.only) {
    add(filters, h('div', { class: 'row' }, h('span', { class: 'chip uncertain' }, ui.only.label), h('span', { class: 'spacer' }),
      h('button', { class: 'btn link small', onclick: () => { ui.only = null; ui.cur = null; render(); } }, 'Show all')));
  }
  const box = h('input', { type: 'checkbox', id: 'unrev', checked: ui.unreviewed, onchange: (e) => { ui.unreviewed = e.target.checked; render(); } });
  add(filters, h('div', { class: 'row' }, h('label', { for: 'unrev' }, box, ' Hide what I have reviewed'), h('span', { class: 'spacer' }),
    h('span', { class: 'tiny', title: 'Next and previous' }, h('kbd', {}, 'J'), h('kbd', {}, 'K'))));
  const side = h('div', { class: 'side' }, filters);
  for (const g of gs) {
    if (!g.total) continue;
    add(side, h('div', { class: 'lane-head', 'data-lane': g.lane.id, title: g.lane.hint },
      h('h3', {}, h('span', {}, g.lane.label), h('span', { class: 'tiny num' }, `${fmt(g.done)} of ${fmt(g.total)} reviewed`))));
    add(side, h('ul', {}, g.shown.map((it) => h('li', {}, sideItem(stage, it, ui)))));
    const left = g.rows.length - g.shown.length;
    if (left > 0) {
      add(side, h('button', { class: 'btn more small', onclick: () => { ui.caps[g.lane.id] = g.shown.length + 10; render(); } },
        `Show 10 more of ${fmt(left)}`));
    }
  }
  const pane = h('div', { class: 'pane' });
  set(main, h('div', { class: 'stage' }, side, pane));
  const cur = data.items.find((it) => it.pmid === ui.cur);
  if (!cur) { add(pane, h('div', { class: 'empty' }, 'Nothing matches this filter.')); return; }
  if (stage === 'selection') await paneSelection(pane, cur, ui); else await paneScreening(pane, stage, cur);
  pane.scrollTop = 0;
  const active = side.querySelector('[aria-current="true"]');
  if (active) active.scrollIntoView({ block: 'nearest' });
}

function sideItem(stage, it, ui) {
  let mark = '', cls = '', meta;
  if (stage === 'selection') {
    if (it.disagree) { mark = '✗'; cls = 'disagree'; } else if (reviewed(stage, it)) { mark = '✓'; cls = 'agree'; }
    meta = plural(it.n_analyses, 'analysis', 'analyses')
      + (it.n_selected ? ` · ${it.n_selected} selected` : (it.out_by.length ? ' · ' + it.out_by.join(' ') : ''))
      + (it.close ? ` · ${fmt(it.close)} borderline` : '') + (it.reviewed && !reviewed(stage, it) ? ' · partly reviewed' : '');
  } else {
    if (it.verdict) { mark = it.verdict.verdict === 'agree' ? '✓' : '✗'; cls = it.verdict.verdict; }
    meta = it.decision + (it.no_analysis ? ' · no analysis selected' : '') + (it.outside ? ' · no criterion unclear' : '') + (it.deciding.length ? ' · ' + it.deciding.join(', ') : '')
      + (it.close.length ? ' · unclear ' + it.close.join(', ') : '');
  }
  return h('button', { class: 'item', 'aria-current': String(it.pmid === ui.cur), onclick: () => { ui.cur = it.pmid; ui.cell = null; render(); } },
    h('span', { class: 'v ' + cls, title: cls ? `You ${cls}d` : 'Not reviewed' }, mark),
    h('span', {}, h('span', { class: 't' }, it.title || '(no title)'), h('span', { class: 'm' }, meta)));
}

async function paneScreening(pane, stage, it) {
  const texts = (id) => S.data[stage].criteria[id];
  const read = h('div', { class: 'read' });
  add(read, h('h2', {}, it.title || '(no title)'),
    h('div', { class: 'meta' }, studyLinks(it),
      it.record ? " · judged from NeuroStore's record, not the article" : it.source ? ` · text from ${it.source}` : ''),
    h('div', { class: 'decision' }, h('span', { class: 'small muted' }, 'The judge decided'), chip(it.decision),
      it.deciding.length ? h('span', { class: 'small muted' }, 'because of') : null,
      it.deciding.map((c) => critTag(c, it.criteria[c], texts(c)))),
    it.deciding.map((c) => h('div', { class: 'small muted' }, critChip(c), ' ', texts(c))),
    h('p', { class: 'reason' }, it.reason),
    it.close.length ? h('p', { class: 'small unsure', title: BORDERLINE }, 'Borderline: the judge left ', it.close.map((c) => [critChip(c, texts(c)), ' ']),
      'unclear. Reading it the other way would change the decision.') : null,
    it.outside ? h('div', { class: 'judge-note' },
      h('strong', {}, 'Uncertain, though no inclusion criterion is unclear. '),
      "The judge's doubt is about something outside the abstract criteria (see its reason below).") : null,
    // Combined mode: the judge screened it in, but the study was then excluded because none of its
    // analyses was selected. Say so here, where it otherwise looks like it should have passed.
    it.no_analysis ? h('div', { class: 'judge-note' },
      h('strong', {}, 'Excluded at analysis selection: no qualifying analysis. '),
      'The study meets the study criteria, but none of its analyses was selected for any meta-analysis. ',
      'Your verdict here is on the study criteria only. ',
      h('button', { type: 'button', class: 'link-btn', onclick: () => { Object.assign(stageUi('selection'), { cur: it.pmid, cell: null, criterion: '', unreviewed: false, only: null, caps: Object.assign({}, EVERY) }); go('selection'); } },
        'Audit its analyses ›')) : null,
    it.flags.map((f) => h('p', { class: 'flag' }, '⚠ ' + f)));

  if (stage === 'abstract') {
    add(read, h('div', { class: 'section' }, h('h4', {}, 'Abstract'),
      h('div', { class: 'abstract' }, it.abstract || 'This record has no abstract. It was judged on its title and metadata.')));
  } else {
    const where = it.record ? 'in the NeuroStore record' : 'in the paper';
    const evidence = h('div', { class: 'section' }, h('h4', {}, `The quotes the judge relied on, ${where}`), h('p', { class: 'muted small' }, 'Loading…'));
    const more = h('div', {});
    add(read, evidence, more);
    const key = 'fulltext:' + it.pmid;
    const fill = (d) => {
      set(evidence, h('h4', {}, `The quotes the judge relied on, ${where}`),
        d.contexts.length ? d.contexts.map((c, i) => h('div', { class: 'quote' },
          i && d.contexts[i - 1].criterion === c.criterion ? null
            : h('div', { class: 'small' }, critChip(c.criterion), ' ', h('span', { class: 'muted' }, texts(c.criterion) || '')),
          c.found ? h('div', { class: 'ctx' }, (c.cut_before ? '…' : '') + c.before, h('mark', {}, c.match), c.after + (c.cut_after ? '…' : ''))
            : h('div', {}, h('div', { class: 'ctx' }, `“${c.quote}”`), h('div', { class: 'flag' }, `⚠ These words were not found ${where} as quoted.`))))
          : h('p', { class: 'muted small' }, 'The judge quoted nothing for this decision.'));
      set(more, 
        h('details', {}, h('summary', {}, 'Abstract'), h('div', { class: 'abstract' }, d.abstract || 'No abstract.')),
        d.tables.length ? h('details', {}, h('summary', {}, `${plural(d.tables.length, 'table')} in the file`),
          d.tables.map((t) => h('details', {}, h('summary', {}, `${t.label || 'Table'}${t.coordinates ? ' (coordinates)' : ''}: ${t.caption || ''}`),
            h('div', { class: 'grid-wrap' }, h('table', { class: 'grid' }, t.grid.map((row) => h('tr', {}, row.map((c) => h('td', {}, c)))))),
            t.rows > t.grid.length ? h('p', { class: 'tiny' }, `First ${t.grid.length} of ${t.rows} rows.`) : null,
            t.footer ? h('p', { class: 'tiny' }, t.footer) : null)))
          : h('p', { class: 'muted small' }, d.record
            ? 'A NeuroStore record has no tables: it lists each analysis with its features and its number of peaks.'
            : 'The file has no parsed tables.'),
        fullTextToggle(it.pmid, d.record));
    };
    if (S.detail[key]) fill(S.detail[key]);
    else api('detail/fulltext/' + it.pmid).then((d) => { S.detail[key] = d; if (stageUi(stage).cur === it.pmid && S.view === stage) fill(d); }).catch((e) => banner(e.message));
  }
  add(read, h('details', {}, h('summary', {}, `All ${Object.keys(it.criteria).length} criteria, as the judge marked them`), criteriaTable(it.criteria, texts)));
  if (stage === 'fulltext') add(read, parsePanel(it.pmid));
  set(pane, read, verdictBar({
    existing: it.verdict, criteria: it.criteria, texts, deciding: it.deciding, outcome: outcomes(stage, it.decision),
    onSave: async (verdict, criteria, note) => {
      const changing = !!it.verdict;
      it.verdict = await api('verdict', { stage, pmid: it.pmid, verdict, criteria, note });
      S.ovStale = true;
      if (changing) render(); else S.advance();
    },
  }));
}

function fullTextToggle(pmid, record) {
  const holder = h('div', {});
  const btn = h('button', { class: 'btn small', onclick: async () => {
    btn.disabled = true;
    try {
      const d = await api('text/' + pmid);
      set(holder, h('div', { class: 'fulltext' }, d.text), d.truncated ? h('p', { class: 'tiny' }, 'The text is cut here.') : null);
    } catch (e) { banner(e.message); btn.disabled = false; }
  } }, record ? "Read NeuroStore's record" : 'Read the full text');
  add(holder, btn);
  return h('div', { class: 'section' }, holder);
}

// ------------------------------------------------------------------ analyses (selection)
const mark = (v) => (v ? h('span', { class: 'v ' + v, title: `You ${v}d` }, v === 'agree' ? '✓' : '✗') : null);
// Long target names break at their underscores.
const breakable = (name) => name.split('_').flatMap((part, i) => (i ? [h('wbr'), '_' + part] : [part]));
const tableLabel = (t) => (!t || t === 'record' || /^tbl/i.test(t) ? '' : (/^\d+$/.test(t) ? 'Table ' + t : t));

const BORDERLINE = 'Borderline: the judge left a criterion unclear, so reading it the other way would change the decision.';
const CLOSE = 'Borderline: selected on a criterion the judge marked unclear, or left out although no criterion failed.';
async function paneSelection(pane, it, ui) {
  const key = 'selection:' + it.pmid;
  if (!S.detail[key]) {
    set(pane, h('p', { class: 'loading' }, 'Loading…'));
    S.detail[key] = await api('detail/selection/' + it.pmid);
    if (stageUi('selection').cur !== it.pmid || S.view !== 'selection') return;
  }
  const d = S.detail[key], targets = S.data.selection.targets, all = S.data.selection.criteria;
  const texts = (target) => (id) => (id.startsWith('G') ? all[id] : all[`${target}:${id}`]);
  const changed = () => {
    const cells = Object.values(d.cells).flatMap((row) => Object.values(row));
    it.reviewed = cells.filter((c) => c.verdict).length;
    it.disagree = cells.filter((c) => c.verdict && c.verdict.verdict === 'disagree').length;
    delete S.data.targets;
    S.ovStale = true;
  };
  const cellsOf = (aid) => targets.map((t) => (d.cells[aid] || {})[t]).filter(Boolean);
  // An analysis left out of every target is one decision to the reader, so its row is one cell
  // that says why: the shared criteria that decided, and the reason for the target it came closest to.
  const outOfAll = (aid) => {
    const row = cellsOf(aid);
    return row.length > 1 && row.length === targets.length && !row.some((c) => c.include);
  };
  const sharedOut = (aid) => {
    const row = cellsOf(aid);
    return row[0].deciding.filter((id) => id.startsWith('G') && row.every((c) => c.deciding.includes(id)));
  };
  const closest = (aid) => cellsOf(aid).reduce((best, c) => (c.deciding.length < best.deciding.length ? c : best));
  const said = (row) => {
    const vs = row.map((c) => c.verdict && c.verdict.verdict);
    return vs.every(Boolean) ? (vs.includes('disagree') ? 'disagree' : 'agree') : null;
  };
  const open = (aid, target) => {
    ui.cell = ui.cell && ui.cell[0] === aid && ui.cell[1] === target ? null : [aid, target];
    render();
  };
  const [curAid, curTarget] = ui.cell || [];

  const read = h('div', { class: 'read wide' });
  add(read, h('h2', {}, it.title || '(no title)'), h('div', { class: 'meta' }, studyLinks(it)),
    !it.n_selected ? h('p', { class: 'flag' }, '⚠ Included at full text, but no analysis was selected for any meta-analysis, so this study is in no map.') : null);
  const table = h('table', { class: 'matrix' }, h('tr', {}, h('th', {}, 'Analysis'), targets.map((t) => h('th', {}, humanize(t))), h('th', {})));
  for (const a of d.analyses) {
    const aid = a.analysis_id, row = cellsOf(aid), on = curAid === aid;
    const desc = a.description ? h('div', { class: 'desc', title: 'Select to expand', onclick: (e) => e.currentTarget.classList.toggle('open') }, a.description) : null;
    const name = h('td', { class: 'name' },
      h('button', { class: 'btn link plain', 'aria-expanded': String(on), onclick: () => open(aid, '*') }, a.name || a.table || aid),
      h('div', { class: 'tiny' }, [tableLabel(a.table), plural(a.n_points || 0, 'peak')].filter(Boolean).join(' · '),
        row.some((c) => c.close) ? h('span', { class: 'unsure', title: CLOSE }, ' · borderline') : null), desc);
    let cells;
    if (outOfAll(aid)) {
      cells = h('td', { colspan: targets.length }, h('button', { class: 'cell out wide', 'aria-expanded': String(on), onclick: () => open(aid, '*') },
        h('span', { class: 'lead' }, 'Excluded from every meta-analysis '), sharedOut(aid).map((id) => [critChip(id, all[id] || ''), ' ']),
        closest(aid).reason));
    } else {
      cells = targets.map((t) => {
        const c = (d.cells[aid] || {})[t];
        if (!c) return h('td', {}, h('span', { class: 'tiny' }, 'not judged'));
        return h('td', {}, h('button', { class: 'cell ' + (c.include ? 'in' : 'out'), 'aria-pressed': String(on && curTarget === t), title: c.reason,
          onclick: () => open(aid, t) }, c.include ? 'Include' : 'Exclude',
          c.verdict ? h('span', { class: 'v ' + c.verdict.verdict }, c.verdict.verdict === 'agree' ? ' ✓' : ' ✗') : null));
      });
    }
    add(table, h('tr', { class: on ? 'on' : null }, name, cells, h('td', { class: 'num' }, mark(said(row)))));
    if (on) {
      // Every target's reason for this analysis, under its row. Selecting a target takes a verdict on it.
      const shared = outOfAll(aid) ? sharedOut(aid) : [];
      add(table, h('tr', { class: 'why-row' }, h('td', { colspan: targets.length + 2 },
        a.evidence ? h('div', { class: 'small muted' }, '“', a.evidence, '”',
          a.evidence_match === 'none' ? h('span', { class: 'flag' }, ' · ⚠ quote not found in paper') : null) : null,
        shared.map((id) => h('div', { class: 'small muted' }, critChip(id), ' ', all[id])),
        h('table', { class: 'plain' }, targets.map((t) => {
          const c = (d.cells[aid] || {})[t];
          if (!c) return null;
          return h('tr', { class: curTarget === t ? 'on' : null },
            h('td', {}, h('button', { class: 'btn link', 'aria-pressed': String(curTarget === t), onclick: () => { ui.cell = [aid, t]; render(); } }, t)),
            h('td', {}, h('span', { class: 'chip ' + (c.include ? 'include' : 'exclude') }, c.include ? 'Include' : 'Exclude'),
              c.close ? h('span', { class: 'unsure tiny', title: CLOSE }, ' borderline') : null),
            h('td', { class: 'ids' }, c.deciding.filter((id) => !shared.includes(id)).map((id) => [critChip(id, texts(t)(id) || ''), ' '])),
            h('td', {}, c.reason,
              c.instruction != null ? h('div', { class: 'small muted' }, 'Excluded by a review instruction',
                c.instruction ? [': “', c.instruction, '”'] : ' (not quoted)') : null),
            h('td', { class: 'quick' }, c.verdict ? [mark(c.verdict.verdict), ' ',
              h('button', { class: 'btn link small', title: 'Edit or change your verdict on this cell', onclick: () => { ui.cell = [aid, t]; render(); } }, 'Change')] : [
              h('button', { class: 'btn small good', title: `Agree: ${c.include ? 'include it in' : 'leave it out of'} ${t}`,
                onclick: () => quickVerdict(aid, t, c, 'agree') }, '✓ Agree'),
              h('button', { class: 'btn small bad', title: `Disagree: it should be ${c.include ? 'left out of' : 'included in'} ${t}`,
                onclick: () => quickVerdict(aid, t, c, 'disagree') }, c.include ? '✗ Should be out' : '✗ Should be in')]));
        })))));
    }
  }
  add(read, h('div', { class: 'matrix-wrap' }, table));

  let barEl;
  async function quickVerdict(aid, target, c, verdict) {
    try {
      c.verdict = await api('verdict', { stage: 'selection', pmid: it.pmid, analysis_id: aid, target, verdict, criteria: [], note: '' });
      changed();
      render();
    } catch (e) { banner(e.message); }
  }
  const hint = (text, button) => h('div', { class: 'verdict' }, h('div', { class: 'inner' }, h('div', { class: 'row' },
    h('span', { class: 'muted' }, text), h('span', { class: 'spacer' }), button)));
  const cur = curAid && d.cells[curAid];
  if (cur && cur[curTarget]) {
    const c = cur[curTarget];
    barEl = verdictBar({
      existing: c.verdict, criteria: c.criteria, texts: texts(curTarget), deciding: c.deciding,
      outcome: outcomes('selection', c.include), quick: true,
      onSave: async (verdict, picked, note) => {
        c.verdict = await api('verdict', { stage: 'selection', pmid: it.pmid, analysis_id: curAid, target: curTarget, verdict, criteria: picked, note });
        changed();
        ui.cell = [curAid, '*'];
        render();
      },
    });
  } else if (cur) {
    const row = cellsOf(curAid), left = row.filter((c) => !c.verdict);
    const shared = outOfAll(curAid) ? sharedOut(curAid) : [];
    const saveAll = async (verdict, picked, note, overwrite = false) => {
      for (const t of targets) {
        const c = cur[t];
        if (!c || (!overwrite && verdict === 'agree' && c.verdict)) continue;
        c.verdict = await api('verdict', { stage: 'selection', pmid: it.pmid, analysis_id: curAid, target: t, verdict, criteria: picked, note });
      }
      changed();
      ui.cell = null;
      render();
    };
    if (shared.length) {
      // A shared criterion decides for every target, so one verdict covers them all.
      const criteria = Object.fromEntries(Object.entries(row[0].criteria).filter(([id]) => id.startsWith('G')));
      const existing = left.length ? null : (row.find((c) => c.verdict.verdict === 'disagree') || row[0]).verdict;
      barEl = verdictBar({ existing, criteria, texts: (id) => all[id], deciding: shared, onSave: (v, picked, note) => saveAll(v, picked, note, true),
        outcome: { agree: 'Exclude from every meta-analysis', disagree: 'Include' }, quick: true });
    } else {
      const agree = () => saveAll('agree', [], '').catch((e) => banner(e.message));
      if (left.length) S.keys.a = agree;
      barEl = hint(left.length ? 'Agree or disagree per meta-analysis in the row above, or agree with all of them here.' : 'You have reviewed this analysis for every meta-analysis.',
        left.length ? h('button', { class: 'btn good', onclick: agree }, 'Agree', h('kbd', {}, 'A')) : null);
    }
  } else {
    const left = it.n_cells - it.reviewed;
    const agreeAll = async () => {
      try {
        await api('agree-rest', { pmid: it.pmid });
        for (const row of Object.values(d.cells)) for (const c of Object.values(row)) if (!c.verdict) c.verdict = { verdict: 'agree', criteria: [], note: null, via: 'page' };
        changed();
        S.advance();
      } catch (e) { banner(e.message); }
    };
    // No key for this one: it agrees with decisions the reader may not have opened.
    barEl = hint(left > 0 ? 'Select an analysis to read its reasons or to disagree.' : 'You have reviewed every analysis of this study.',
      left > 0 ? h('button', { class: 'btn good', onclick: agreeAll }, it.reviewed ? 'Agree with the rest' : `Agree with all ${plural(it.n_analyses, 'analysis', 'analyses')}`) : null);
  }
  if (d.fulltext_reason) add(read, h('details', {}, h('summary', {}, 'Why this study was included at full text'), h('p', { class: 'reason' }, d.fulltext_reason)));
  if (d.record) add(read, h('p', { class: 'muted small' }, "Judged from NeuroStore's record: each analysis's description is its block of extracted features. Select one to expand it."));
  if (d.has_text) add(read, fullTextToggle(it.pmid, d.record));
  add(read, parsePanel(it.pmid));
  set(pane, read, barEl);
}

// ------------------------------------------------------------------ targets
// One target at a time: the analyses it collected, with the judge's reason beside each name.
// Reading down the list is the check; a row that does not belong takes a verdict.
function targetsUi() {
  return S.ui.targets || (S.ui.targets = { cur: null, row: null, caps: {} });
}
async function viewTargets(main) {
  if (!S.data.targets) S.data.targets = await api('targets');
  const d = S.data.targets, ui = targetsUi();
  if (S.view !== 'targets') return;
  if (!d.targets.some((t) => t.considered)) {
    set(main, h('div', { class: 'empty' }, h('h2', {}, 'No analyses selected yet'),
      h('p', {}, 'The judges have not run analysis selection. Select Reload after it has run.')));
    return;
  }
  if (!d.targets.some((t) => t.name === ui.cur)) { ui.cur = d.targets[0].name; ui.row = null; }
  const t = d.targets.find((x) => x.name === ui.cur);
  const texts = (id) => (id.startsWith('G') ? d.global[id] : t.criteria[id]);
  // Studies come in a seeded random order, so the ones shown first are a sample of the target.
  const studies = t.by_study.slice(0, ui.caps[t.name] || 20);
  const rows = studies.flatMap((s) => s.analyses.map((a) => ({ s, a, key: s.pmid + '|' + a.analysis_id })));
  const cur = rows.find((r) => r.key === ui.row);
  const move = (step) => {
    const i = rows.findIndex((r) => r.key === ui.row);
    const next = rows[Math.max(0, Math.min(rows.length - 1, i + step))];
    if (next) { ui.row = next.key; render(); }
  };
  Object.assign(S.keys, { j: () => move(1), k: () => move(-1) });

  const page = h('div', { class: 'page wide' });
  add(page, h('div', { class: 'seg', role: 'tablist' }, d.targets.map((x) =>
    h('button', { role: 'tab', 'aria-selected': String(x.name === ui.cur), onclick: () => { ui.cur = x.name; ui.row = null; render(); } },
      humanize(x.name), h('span', { class: 'count num' }, fmt(x.analyses))))));

  const m = t.map, counts = Object.fromEntries(t.left_out_by.map((c) => [c.id, c.n]));
  add(page, h('div', { class: 'target-head' },
    t.description ? h('p', { class: 'muted' }, t.description) : null,
    h('p', {}, h('strong', {}, `${plural(t.analyses, 'analysis', 'analyses')} from ${plural(t.studies, 'study', 'studies')}`),
      !S.ov.pilot && t.studies < 17 ? h('span', { class: 'flag' }, ' · ⚠ few studies for a meta-analysis (17 or more is usual)') : null,
      m ? h('span', { class: 'muted' }, ` · map: ${plural(m.clusters, 'significant cluster')}`) : null,
      m && m.stale ? h('span', { class: 'flag' }, ' · ⚠ fitted before the current selection') : null),
    t.words.length ? h('p', { class: 'strip small' }, h('span', { class: 'muted' }, 'Most frequent words in their names'),
      t.words.map((w) => h('span', {}, w.word, ' ', h('span', { class: 'num muted' }, fmt(w.n))))) : null,
    t.left_out ? h('p', { class: 'strip small' }, h('span', { class: 'muted' }, `${fmt(t.left_out)} left out by`),
      t.left_out_by.map((c) => h('span', { title: c.text || '' }, critChip(c.id), ' ', h('span', { class: 'num' }, fmt(c.n)))),
      t.no_criterion ? h('span', { title: 'No criterion failed; the judge gave another reason' }, critChip('other'), ' ', h('span', { class: 'num' }, fmt(t.no_criterion))) : null) : null));
  add(page, h('div', { class: 'fold' },
    h('details', {}, h('summary', {}, 'Criteria'),
      Object.entries(Object.assign({}, d.global, t.criteria)).map(([id, text]) => h('div', { class: 'bar-row small' },
        h('span', {}, critChip(id), ' ', text), h('span', { class: 'n' }, counts[id] ? fmt(counts[id]) : ''), bar((counts[id] || 0) / Math.max(1, t.considered), 120)))),
    m ? h('details', { open: ui.map || null, ontoggle: (e) => { ui.map = e.target.open; } }, h('summary', {}, 'The map',
        m.fragile ? h('span', { class: 'flag' }, ` · ${fmt(m.fragile)} of ${fmt(m.clusters)} clusters hold peaks from 3 or fewer studies`) : null),
      h('p', { class: 'small' }, `${m.estimator} with ${m.corrector} correction, fitted on ${m.analyses} analyses from ${plural(m.studies, 'study', 'studies')}.` +
        (m.unknown_space_points ? ` ${plural(m.unknown_space_points, 'peak')} had no stated space and were treated as MNI.` : '')),
      m.largest.length ? h('table', { class: 'plain narrow' }, h('tr', {}, h('th', {}, 'Largest clusters: peak (x, y, z)'), h('th', { class: 'num' }, 'Peak z'), h('th', { class: 'num' }, 'Size (mm³)'),
          m.largest[0].studies == null ? null : h('th', { class: 'num', title: 'Studies with a peak inside the cluster' }, 'Studies')),
        m.largest.map((c) => h('tr', {}, h('td', {}, `${Math.round(c.x)}, ${Math.round(c.y)}, ${Math.round(c.z)}`),
          h('td', { class: 'num' }, Number(c.peak).toFixed(2)), h('td', { class: 'num' }, fmt(c.mm3)),
          c.studies == null ? null : h('td', { class: 'num' + (c.studies <= 3 ? ' unsure' : '') }, fmt(c.studies))))) : null,
      m.thin && m.thin.length ? h('table', { class: 'plain thin' }, h('tr', {}, h('th', {}, 'Peak (x, y, z)'), h('th', { class: 'num' }, 'Size (mm³)'), h('th', {}, 'Clusters holding peaks from 3 or fewer studies: the studies')),
        m.thin.map((c) => h('tr', {}, h('td', {}, `${Math.round(c.x)}, ${Math.round(c.y)}, ${Math.round(c.z)}`), h('td', { class: 'num' }, fmt(c.mm3)),
          h('td', {}, c.from.length ? null : h('span', { class: 'muted' }, 'No peak inside the cluster, only nearby ones.'), c.from.map((s) => h('div', {}, h('button', { class: 'btn link plain clip', title: s.title, onclick: () => follow({ view: 'selection', pmid: s.pmid }) }, s.title || s.pmid))))))) : null) : null));

  if (!rows.length) {
    add(page, h('p', { class: 'empty' }, '⚠ No analysis was selected for this meta-analysis.'));
  } else {
    const table = h('table', { class: 'matrix picked' }, h('tr', {}, h('th', {}, 'Study'), h('th', {}, 'Analysis selected, and why'), h('th', { class: 'num' }, 'Peaks'), h('th', {})));
    for (const s of studies) {
      s.analyses.forEach((a, i) => {
        const key = s.pmid + '|' + a.analysis_id, on = key === ui.row;
        add(table, h('tr', { class: on ? 'on' : null },
          i ? null : h('td', { class: 'study', rowspan: s.analyses.length }, h('div', { class: 'clamp2' }, s.title || s.pmid), h('div', { class: 'tiny' }, s.year || '')),
          h('td', {}, h('button', { class: 'rowbtn', 'aria-expanded': String(on), onclick: () => { ui.row = on ? null : key; render(); } },
              h('span', {}, a.name || a.analysis_id), h('span', { class: 'why ' + (on ? '' : 'clip') }, a.reason || 'The judge gave no reason.')),
            on ? h('button', { class: 'btn link small', onclick: () => {
              Object.assign(stageUi('selection'), { cur: s.pmid, cell: [a.analysis_id, t.name], caps: Object.assign({}, EVERY), unreviewed: false, criterion: '', only: null });
              go('selection');
            } }, 'See every analysis of this study') : null),
          h('td', { class: 'num' }, a.n_points == null ? '' : a.n_points),
          h('td', { class: 'num' }, mark(a.verdict && a.verdict.verdict))));
      });
    }
    add(page, h('div', { class: 'matrix-wrap' }, table));
    const left = t.by_study.length - studies.length;
    if (left > 0) {
      add(page, h('button', { class: 'btn small more', onclick: () => { ui.caps[t.name] = studies.length + 20; render(); } },
        `Show 20 more of ${plural(left, 'study', 'studies')}`));
    }
  }
  if (d.without_coordinates.length) {
    add(page, h('details', { class: 'card' }, h('summary', {}, `${plural(d.without_coordinates.length, 'included study', 'included studies')} without coordinates, in no map`),
      h('p', { class: 'muted small' }, 'Report these as included, with coordinates unavailable.'),
      h('ul', { class: 'clean small' }, d.without_coordinates.map((s) => h('li', {}, s.title, h('div', { class: 'tiny' }, studyLinks(s)))))));
  }

  const barEl = cur ? verdictBar({
    existing: cur.a.verdict, criteria: cur.a.criteria, texts, deciding: [], outcome: outcomes('selection', true), quick: true,
    onSave: async (verdict, picked, note) => {
      const changing = !!cur.a.verdict;
      cur.a.verdict = await api('verdict', { stage: 'selection', pmid: cur.s.pmid, analysis_id: cur.a.analysis_id, target: t.name, verdict, criteria: picked, note });
      delete S.detail['selection:' + cur.s.pmid];
      delete S.data.selection;
      S.ovStale = true;
      if (!changing) {
        const next = rows.slice(rows.indexOf(cur) + 1).find((r) => !r.a.verdict);
        ui.row = next ? next.key : null;
      }
      render();
    },
  }) : null;
  set(main, page, barEl);
  const active = main.querySelector('tr.on');
  if (active) active.scrollIntoView({ block: 'nearest' });
}

// ------------------------------------------------------------------ findings
async function viewFindings(main) {
  const d = await api('findings');
  const page = h('div', { class: 'page' });
  // d.stages holds each stage's findings, plus parse_flags and general_feedback.
  const stages = Object.entries(d.stages).filter(([k]) => k in STAGE_NAME);
  const total = stages.reduce((n, [, s]) => n + s.reviewed, 0) + (d.stages.parse_flags || []).length;
  add(page, h('div', { class: 'card' }, h('h2', {}, 'Your audit feedback'),
    h('p', {}, total ? 'Your disagreements are grouped by the criterion you named, because a criterion is what an amendment can change. Your verdicts never change a decision themselves.'
      : 'You have not reviewed any decision yet. Select Audit decisions & give feedback on the Report tab, or open Abstracts, Full records, or Analyses above.'),
    generalFeedback(d.stages.general_feedback),
    h('div', { class: 'row' },
      h('button', { class: 'btn primary', onclick: finish }, 'Finish review'),
      h('button', { class: 'btn', onclick: () => copy(d.markdown) }, 'Copy the summary'),
      h('span', { class: 'tiny', id: 'copied' }, ''))));
  for (const [stage, s] of stages) {
    if (!s.reviewed && !s.criteria.length) continue;
    const card = h('div', { class: 'card' }, h('h2', {}, STAGE_NAME[stage][0].toUpperCase() + STAGE_NAME[stage].slice(1)),
      h('table', { class: 'plain' }, h('tr', {}, h('th', {}, 'Group'), h('th', { class: 'num' }, 'Decisions'), h('th', { class: 'num' }, 'Reviewed'), h('th', { class: 'num' }, 'Agreed')),
        s.lanes.filter((l) => l.size).map((l) => h('tr', {}, h('td', {}, l.label), h('td', { class: 'num' }, l.size), h('td', { class: 'num' }, l.reviewed),
          h('td', { class: 'num' }, l.reviewed ? `${l.agree} of ${l.reviewed}` : '')))));
    for (const c of s.criteria) add(card, criterionBlock(stage, c));
    const others = Object.keys(s.all_criteria).filter((id) => !s.criteria.some((c) => c.id === id));
    if (others.length) {
      const sel = h('select', {}, others.map((id) => h('option', { value: id }, `${id}: ${(s.all_criteria[id] || '').slice(0, 80)}`)));
      let detailsEl;
      detailsEl = h('details', {}, h('summary', {}, 'Note something about another criterion'),
        h('div', { class: 'row' }, sel, h('button', { class: 'btn small', onclick: () => {
          if (!sel.value) return;
          const id = sel.value;
          const entry = { id, text: s.all_criteria[id], items: [], note: '' };
          s.criteria.push(entry);
          card.insertBefore(criterionBlock(stage, entry), detailsEl);
          sel.remove(sel.selectedIndex);
          if (!sel.options.length) detailsEl.remove();
        } }, 'Add a note')));
      add(card, detailsEl);
    }
    if (s.disagree || s.criteria.length) add(card, h('p', { class: 'tiny' }, `Changing a criterion here is an amendment, and it re-opens all ${fmt(s.decisions)} ${STAGE_NAME[stage]} decisions${S.ov.pilot ? '' : ', which the judges then decide again'}.`));
    add(page, card);
  }
  const flags = d.stages.parse_flags || [];
  if (flags.length) {
    add(page, h('div', { class: 'card' }, h('h2', {}, 'Parses you flagged as wrong'),
      h('p', { class: 'small muted' }, 'A flag says what the judge read was wrong, not how it judged, so no criteria edit fixes it. After the review the agent asks what to do about each one.'),
      h('ul', { class: 'clean small' }, flags.map((f) => h('li', {},
        h('div', {}, `${f.pmid}: ${f.title || ''}`),
        h('div', { class: 'tiny' }, `Parsed by ${f.parsed_by} · ${f.issue_text}` + (f.analyses.length ? ` · ${f.analyses.join('; ')}` : '') + (f.note ? ` · “${f.note}”` : '')),
        h('div', { class: 'tiny muted' }, parseNext(f)))))));
  }
  set(main, page);
}

// What a parse flag leads to, in the words the agent will use after the review.
function parseNext(f) {
  if (f.reparse_requested) return 'Reparse requested: judges read the article and extract its tables.';
  if (f.parsed_by === 'neurostore') {
    const a = f.article || {};
    const where = a.pmcid ? `It is in PMC (${a.pmcid}), so its article can be fetched.`
      : a.local_sources && a.local_sources.length ? `Not in PMC; its article must be in a local folder (${a.local_sources.join(', ')}).`
      : 'Not in PMC: a reparse needs you to supply its full text in a local folder.';
    return `The agent will offer to reparse it from its article, judged then in full-text mode. ${where} The flag can also go to NeuroStore.`;
  }
  return 'Parsed by this review: the agent will ask you what is wrong, to fix the extraction instructions.';
}

// Flag a study's parse as wrong, whoever made it (NeuroStore, a records folder, or the judges).
function parsePanel(pmid) {
  const body = h('div', {}, h('p', { class: 'muted small' }, 'Loading…'));
  const box = h('details', { class: 'section parse' }, h('summary', {}, 'Was this study parsed wrongly?'), body);
  let loaded = false;
  box.addEventListener('toggle', async () => {
    if (!box.open || loaded) return;
    loaded = true;
    try { fill(await api('parse/' + pmid)); } catch (e) { set(body, h('p', { class: 'muted small' }, 'This study has no parsed analyses.')); }
  });
  function fill(d) {
    const issue = h('select', {}, h('option', { value: '' }, 'Choose what is wrong'),
      Object.entries(d.issues).filter(([k]) => k !== 'features' || d.parsed_by === 'neurostore')
        .map(([k, text]) => h('option', { value: k }, text)));
    if (d.flag) issue.value = d.flag.issue;
    const ticks = d.analyses.map((a) => {
      const cb = h('input', { type: 'checkbox', value: a.analysis_id });
      cb.checked = !!(d.flag && d.flag.analysis_ids.includes(a.analysis_id));
      return [cb, h('label', { class: 'small' }, cb, ` ${a.name || a.analysis_id}` + (a.n_points ? ` (${plural(a.n_points, 'peak')})` : ''))];
    });
    const note = h('textarea', { rows: 3, placeholder: 'What is wrong, in a sentence: for example "Table 1 has Reduce > Maintain and Maintain > Reduce blocks; they were merged."' });
    note.value = (d.flag && d.flag.note) || '';
    const status = h('span', { class: 'tiny' }, '');
    const save = async (withdraw) => {
      if (!withdraw && !issue.value) { status.textContent = 'Choose what is wrong first.'; return; }
      try {
        const out = await api('parse-flag', { pmid, issue: withdraw ? null : issue.value, note: note.value,
          analysis_ids: withdraw ? [] : ticks.filter(([cb]) => cb.checked).map(([cb]) => cb.value) });
        S.ovStale = true;
        fill(out);
      } catch (e) { banner(e.message); }
    };
    const who = { neurostore: "NeuroStore's parse", records: 'the records folder', judges: "this review's judges" }[d.parsed_by] || d.parsed_by;
    set(body,
      h('p', { class: 'small muted' }, `The analyses were parsed by ${who}. Flag the parse when what the judge read was wrong, for example two contrasts merged into one analysis. A flag never changes a decision.`),
      d.flag ? h('p', { class: 'flag' }, `⚠ Flagged: ${d.issues[d.flag.issue]}` + (d.flag.current ? '' : ' (about an earlier parse; this study has been reparsed since)')) : null,
      h('div', { class: 'row' }, issue),
      ticks.length ? h('div', { class: 'ticks' }, h('div', { class: 'tiny muted' }, 'Which analyses (optional):'), ticks.map(([, label]) => h('div', {}, label))) : null,
      note,
      h('div', { class: 'row' }, h('button', { class: 'btn small', onclick: () => save(false) }, d.flag ? 'Update the flag' : 'Flag the parse'),
        d.flag ? h('button', { class: 'btn small', onclick: () => save(true) }, 'Withdraw the flag') : null, status),
      d.flag ? h('p', { class: 'tiny muted' }, parseNext({ ...d.flag, parsed_by: d.parsed_by, article: d.article, reparse_requested: d.reparse_requested })) : null);
  }
  return box;
}
function criterionBlock(stage, c) {
  let notebox = null;
  if (c.id !== 'unspecified') {
    const area = h('textarea', { placeholder: 'What should this criterion say? (optional)', rows: 2 });
    area.value = c.note || '';
    const status = h('span', { class: 'tiny' }, '');
    const save = async () => {
      try { await api('criterion-note', { stage, criterion: c.id, note: area.value }); status.textContent = 'Saved.'; }
      catch (e) { banner(e.message); }
    };
    notebox = h('div', { class: 'notebox' }, area, h('div', { class: 'row' }, h('button', { class: 'btn small', onclick: save }, 'Save note'), status));
  }
  return h('div', { class: 'section' },
    h('h3', {}, critChip(c.id), ' ', c.text || 'No criterion named'),
    c.items.length ? h('ul', { class: 'clean small' }, c.items.map((it) => h('li', {},
      h('span', { class: 'state-not_met' }, `Judged ${it.judged}. `), it.note || 'No note.',
      h('div', { class: 'tiny' }, (it.analysis_id ? `${it.analysis || it.analysis_id} × ${it.target} · ` : '') + (it.title || it.pmid))))) : null,
    notebox);
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); $('#copied').textContent = 'Copied.'; }
  catch (e) { banner('Copying is blocked here. The same summary is written to pilot/findings.md when you finish.'); }
}
// General feedback: what no single decision or criterion carries. Saved when the box loses focus
// and again on Finish review, so nothing typed is lost.
function generalFeedback(saved) {
  const area = h('textarea', { rows: 3, placeholder: 'Anything not tied to one decision or criterion, for example “the population rule feels too strict overall” or “maintain should also take passive viewing”.' });
  area.value = saved || '';
  const status = h('span', { class: 'tiny' }, '');
  let last = area.value;
  S.saveGeneral = async () => {
    if (area.value === last) return;
    await api('general', { note: area.value });
    last = area.value;
    status.textContent = 'Saved.';
  };
  area.addEventListener('blur', () => S.saveGeneral().catch((e) => banner(e.message)));
  return h('div', { class: 'section general' },
    h('h4', {}, 'General feedback (optional)'),
    h('p', { class: 'tiny muted' }, 'The agent reads it with your verdicts and turns it into proposed criteria edits.'),
    area, status);
}

async function finish() {
  try {
    if (S.view === 'findings' && S.saveGeneral) await S.saveGeneral();
    const d = await api('done', {});
    S.keys = {};
    set($('#top'), h('div', { class: 'top-row' }, h('h1', {}, humanize(S.ov.name))));
    set($('#main'), h('div', { class: 'empty done' }, h('h2', {}, 'Review finished. You can close this tab.'),
      h('p', {}, 'Your verdicts and notes are saved, and the summary is in:'), h('p', { class: 'small' }, d.findings),
      h('p', {}, 'Return to your agent. Nothing has changed yet—it will propose criteria edits from your feedback for you to approve, or continue the run if no edits are needed.'),
      h('button', { class: 'btn primary', onclick: () => { window.close(); banner('Your browser keeps tabs it did not open itself: close this one with its ×.'); } }, 'Close this tab')));
    // Closes the tab when the browser allows a page to; most keep a tab the user opened.
    window.close();
  } catch (e) { banner(e.message); }
}

// ------------------------------------------------------------------ help
// A few steps per view, each pointing at a part of the page. Shown the first time a view opens
// (remembered in this browser where storage works) and again from the "?" button.
// Abstracts and full texts work the same way, so they share one tour: seen in one, it is not
// shown again in the other. Steps whose part of the page is absent are skipped.
const SCREENING_TOUR = [
  ['.side', 'Decisions in groups', 'The judges’ decisions, grouped so the ones most worth a look come first. J and K move down and up.'],
  [['.lane-head[data-lane="close"]', '.side'], 'Borderline decisions', 'A decision is borderline when the judge left a criterion unclear, so reading it the other way would change the decision: an include resting on an unclear criterion, or an exclude on a single failed criterion with another left unclear. They come first because one reading can flip them.'],
  ['.read .decision', 'What the judge decided, and why', 'The decision, the criteria that decided it, and the judge’s reason. At full text, the quotes the judge relied on are shown in the text they read: the article, or NeuroStore’s record of the study.'],
  ['.verdict', 'Your verdict', 'Agree, or disagree. Each button says what the decision becomes: “Disagree: include” means the study should have been included. A disagreement names the criterion the judge got wrong. Your verdicts never change a decision; they become proposed criteria edits.'],
];
const TOURS = {
  overview: [
    ['.prisma', 'Study selection & interactive audit', 'Each row tracks studies through the review, with the reasons they were excluded. To begin, click Audit decisions & give feedback. Later, a row or an exclusion criterion opens just its studies. Your verdicts are feedback—decisions stay unchanged until you approve the criteria edits the agent proposes from them.'],
    ['#maps-section', 'Convergence maps', 'Use the checkboxes on the right to overlay multiple maps in distinct colors, or open the Cluster report and Contributing studies accordions below.'],
  ],
  abstract: SCREENING_TOUR,
  fulltext: SCREENING_TOUR,
  selection: [
    ['.matrix', 'Analyses × meta-analyses', 'One row per analysis the study reports, one column per meta-analysis. Include means the analysis goes into that meta-analysis’s map; Exclude means it does not. A borderline cell rests on a criterion the judge marked unclear.'],
    ['.matrix td.name', 'Read an analysis', 'Select its name to see every meta-analysis’s reason, and agree or disagree with each in one click. Select a description to expand it.'],
    ['.verdict', 'Agree with all', 'When every cell of a study looks right, agree with all of them at once. A disagreement on a cell needs no reason: include or exclude says it.'],
  ],
  targets: [
    ['.seg', 'One meta-analysis at a time', 'Each button is a meta-analysis, with the number of analyses it collected.'],
    ['.target-head', 'What the meta-analysis collected', 'How many analyses and studies, what kept the others out, and its map’s largest clusters.'],
    ['.matrix.picked', 'Read down the list', 'Every analysis the meta-analysis collected, with the judge’s reason. Select one that does not belong and disagree: it should be excluded.'],
  ],
  findings: [
    ['.card', 'Your audit feedback', 'Your study-level disagreements, grouped by the criterion you named, and a box for general feedback. Finish the review to hand them back to the agent, which proposes criteria edits from them.'],
  ],
};
const tourKey = (view) => (view === 'abstract' || view === 'fulltext' ? 'screening' : view);
function seenTour(view, mark) {
  const key = 'review-tour-' + tourKey(view);
  try {
    if (mark) localStorage.setItem(key, '1');
    return localStorage.getItem(key) === '1';
  } catch (e) { return mark; }   // storage blocked: show each tour once per page load
}
const shownTours = new Set();
function tour(view, force) {
  const find = (sel) => (Array.isArray(sel) ? sel.map((s) => document.querySelector(s)).find(Boolean) : document.querySelector(sel));
  const steps = (TOURS[view] || []).filter(([sel]) => find(sel));
  if (!steps.length || (!force && (seenTour(view) || shownTours.has(tourKey(view))))) return;
  shownTours.add(tourKey(view));
  let i = 0, lit = null;
  const pop = h('div', { class: 'tour', role: 'dialog', 'aria-live': 'polite' });
  const close = () => {
    if (lit) lit.classList.remove('tour-on');
    pop.remove();
    window.removeEventListener('resize', place);
    seenTour(view, true);
    if (S.closeTour === close) S.closeTour = null;
  };
  // Leaving the view ends its tour, and counts as having seen it.
  if (S.closeTour) S.closeTour();
  S.closeTour = close;
  const show = () => {
    if (lit) lit.classList.remove('tour-on');
    const [sel, title, text] = steps[i];
    lit = find(sel);
    if (!lit) { close(); return; }
    lit.classList.add('tour-on');
    lit.scrollIntoView({ block: 'nearest' });
    set(pop, h('div', { class: 'tiny muted' }, `${i + 1} of ${steps.length}`), h('h3', {}, title), h('p', { class: 'small' }, text),
      h('div', { class: 'row' }, h('button', { class: 'btn link small', onclick: close }, 'Skip'), h('span', { class: 'spacer' }),
        i ? h('button', { class: 'btn small', onclick: () => { i -= 1; show(); } }, 'Back') : null,
        h('button', { class: 'btn small primary', onclick: () => { if (i + 1 < steps.length) { i += 1; show(); } else close(); } },
          i + 1 < steps.length ? 'Next' : 'Done')));
    place();
  };
  // Beside the element where there is room; a tall element (a table) gets the box in the
  // bottom-right corner, so it never covers what it explains. Always inside the window, and
  // placed again when the window changes size (a page opened in a hidden pane measures 0).
  const place = () => {
    if (!lit || !pop.isConnected) return;
    const r = lit.getBoundingClientRect(), W = window.innerWidth, H = window.innerHeight, ph = pop.offsetHeight;
    const room = (y) => y >= 8 && y + ph <= H - 8;
    const below = r.bottom + 10, above = r.top - 10 - ph;
    const corner = !room(below) && !room(above);
    const top = room(below) ? below : room(above) ? above : H - ph - 16;
    const left = corner ? W - 340 : Math.min(r.left, W - 340);
    pop.style.top = `${Math.max(8, top)}px`;
    pop.style.left = `${Math.max(8, left)}px`;
  };
  window.addEventListener('resize', place);
  document.querySelectorAll('.tour').forEach((x) => x.remove());
  document.body.appendChild(pop);
  show();
}

// ------------------------------------------------------------------ routing
async function render() {
  S.keys = {};
  if (S.closeTour) S.closeTour();
  const m = location.hash.match(/^#\/(\w+)/);
  S.view = m && VIEWS.some(([id]) => id === m[1]) ? m[1] : 'overview';
  const main = $('#main');
  try {
    if (S.view === 'overview' && S.ovStale) {
      const [ov, rep] = await Promise.all([api('overview'), api('report')]);
      S.ov = ov; S.report = rep; S.ovStale = false;
    }
    renderTop();
    if (S.view === 'overview') viewOverview(main);
    else if (S.view === 'targets') await viewTargets(main);
    else if (S.view === 'findings') await viewFindings(main);
    else await viewStage(main, S.view);
    tour(S.view, false);
  } catch (e) { banner(e.message); }
}

document.addEventListener('keydown', (e) => {
  const tag = (e.target.tagName || '').toLowerCase();
  const typing = tag === 'textarea' || tag === 'input' || tag === 'select';
  const submit = e.key === 'Enter' && (e.metaKey || e.ctrlKey);
  if ((e.metaKey || e.ctrlKey || e.altKey) && !submit) return;
  let fn = null;
  if (typing) fn = e.key === 'Escape' ? S.keys.Escape : (submit ? S.keys.Submit : null);
  else if (tag === 'button' && e.key === 'Enter' && !S.keys.Enter) fn = null;
  else fn = S.keys[e.key];
  if (fn) { e.preventDefault(); fn(e); }
});
window.addEventListener('hashchange', () => {
  if (/^#t=/.test(location.hash)) location.reload(); else render();   // a fresh link carries a fresh token
});

(async function boot() {
  applyStoredTheme();
  S.token = takeToken();
  if (!S.token) {
    set($('#main'), h('div', { class: 'empty' }, h('h2', {}, 'This page needs its link'),
      h('p', {}, 'Open the review page from the link that review_page.py opens. If the agent started it, ask it to open the page again.')));
    return;
  }
  try {
    const [ov, rep] = await Promise.all([api('overview'), api('report')]);
    S.ov = ov; S.report = rep;
  } catch (e) { banner(e.message); set($('#main'), ); return; }
  document.title = `${humanize(S.ov.name)} · Synthesizer`;
  render();
})();
