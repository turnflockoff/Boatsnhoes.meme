// Boats N Hoes: public logbook (/reports/). Lists published periods from /reports/index.json.
// Builds every element with textContent, never innerHTML, so nothing in the index can run.
// The phone menu and the command Copy buttons come from /assets/nav.js, loaded first.
// logbook-page-v1: a list that didn't load says so (never "nothing published"), each period
// names the key that signed it, and one damaged entry can't hide the others.
(() => {
  const $ = (s) => document.querySelector(s);
  const GITHUB = 'https://github.com/turnflockoff/Boatsnhoes.meme/tree/main/reports';

  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  };
  const text = (t) => document.createTextNode(t);
  // Unix seconds from the index. Anything else (a string, a negative or far-off number) is a
  // damaged entry: throw, and that one period shows as "can't be shown here".
  const day = (t) => {
    if (typeof t !== 'number' || !Number.isFinite(t) || t < 0 || t > 253402300799) throw new Error('bad time');
    return new Date(t * 1000).toISOString().replace('T', ' ').slice(0, 16) + ' UTC';
  };
  const num = (n) => Number(n || 0).toLocaleString('en-US');
  const safePath = (p) => typeof p === 'string' && /^[A-Za-z0-9._-]+\/[A-Za-z0-9._-]+$/.test(p) && !p.includes('..');
  const kb = (b) => (b >= 1024 * 1024 ? (b / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(b / 1024)) + ' KB');
  const FP = /^[0-9a-f]{4}(-[0-9a-f]{4}){3}$/;
  const github = () => { const a = el('a', '', 'reports folder on GitHub'); a.href = GITHUB; return a; };

  // The grey box the page starts with: a tagline, a heading and a line ending in the GitHub link.
  function note(tagline, heading, lead) {
    const box = el('div', 'fact');
    box.appendChild(el('span', 'tagline', tagline));
    box.appendChild(el('h3', '', heading));
    const p = el('p', '', lead);
    p.appendChild(github()); p.appendChild(text('.'));
    box.appendChild(p);
    return box;
  }

  function card(p, currentFp) {
    const box = el('article', 'period');
    box.appendChild(el('span', 'tagline', 'Period'));
    // publish_report writes since 0 for the first period: "everything up to here".
    const from = p.since === 0 ? 'Start of the test network' : day(p.since);
    box.appendChild(el('h3', '', from + ' → ' + day(p.until)));
    const stats = el('ul', 'stats');
    [['Rigs', num(p.rigs)], ['Results', num(p.accepted_results)], ['Simulated points', num(p.payable_points)],
     ['Scoring', String(p.scoring_version || '?')], ['Posted', day(p.published_at)]].forEach(([k, v]) => {
      const li = el('li'); li.appendChild(text(k + ': ')); li.appendChild(el('b', '', v)); stats.appendChild(li);
    });
    box.appendChild(stats);
    // Which key signed this period. After a key rotation an older period carries an earlier
    // key; `publish_report check` (step 2) follows the handover history to the current one.
    const fp = p.signed_by && p.signed_by.fingerprint;
    if (typeof fp !== 'string' || !FP.test(fp)) throw new Error('no signing key');
    const signed = el('p', 'fine', 'Signed with key ');
    signed.appendChild(el('b', '', fp));
    if (currentFp && fp !== currentFp) {
      signed.appendChild(text(', an earlier key than the one above. Step 2 below checks it was handed over to the current key (key-history.json); by hand, use this period\'s own key, listed with it in index.json.'));
    }
    box.appendChild(signed);
    // reports-rules-v1: which "do two answers agree?" rule judged this period's checked results.
    if (Array.isArray(p.agree_rules)) {
      const rules = p.agree_rules.filter((r) => r && typeof r.rule === 'string' && /^[a-z0-9][a-z0-9.-]{0,63}$/.test(r.rule));
      const line = el('p', 'fine', rules.length ? 'Answers compared under: '
        : 'No result in this period was settled by comparing two answers.');
      rules.forEach((r, i) => {
        if (i) line.appendChild(text('; '));
        line.appendChild(el('b', '', r.rule));
        const n = Number(r.results) || 0;
        line.appendChild(text(' (' + String(r.means || '').slice(0, 80) + '), ' + num(n) + (n === 1 ? ' result' : ' results')));
      });
      box.appendChild(line);
    }
    if (p.previous && p.previous.history_unchanged) {
      box.appendChild(el('p', 'fine ok', '✓ Earlier history unchanged since the previous period'));
    }
    const files = el('div', 'files');
    [['report', 'Signed report (JSON)'], ['ledger_copy', 'Ledger copy (SQLite)']].forEach(([key, label]) => {
      const f = (p.files || {})[key];
      if (!f || !safePath(f.path)) return;
      const a = el('a', 'btn ghost', label + ' · ' + kb(f.bytes || 0));
      a.href = '/reports/' + f.path; a.setAttribute('download', '');
      files.appendChild(a);
    });
    box.appendChild(files);
    box.appendChild(el('code', 'hash', 'report sha256 ' + String(p.report_sha256 || '')));
    return box;
  }

  function broken() {
    const box = el('article', 'period');
    box.appendChild(el('span', 'tagline', 'Period'));
    box.appendChild(el('h3', '', "This period can't be shown here."));
    const p = el('p', 'fine', 'Its entry in the list is damaged. Its files are in the ');
    p.appendChild(github()); p.appendChild(text('.'));
    box.appendChild(p);
    return box;
  }

  const until = (p) => (p && typeof p.until === 'number' && Number.isFinite(p.until) ? p.until : -Infinity);

  async function load() {
    const list = $('#periodlist');
    const keyline = $('#keyline');
    let index;
    try {
      const r = await fetch('/reports/index.json', { cache: 'no-store' });
      if (!r.ok) throw new Error(String(r.status));
      index = await r.json();
      if (!index || index.format !== 'bnh-reports-index/1' || !Array.isArray(index.periods)) throw new Error('format');
    } catch {
      // Never fall back to "nothing published": we don't know that.
      keyline.textContent = "Coordinator signing key: couldn't load it just now. It is also in index.json in the reports folder on GitHub.";
      list.replaceChildren(note("Couldn't load", "Couldn't load the list just now.",
        'Try again in a minute. Every published file also lives in the '));
      return;
    }
    const coord = index.coordinator;
    const currentFp = coord && typeof coord.fingerprint === 'string' && FP.test(coord.fingerprint) ? coord.fingerprint : '';
    if (coord && typeof coord.public_key === 'string' && currentFp) {
      keyline.textContent = 'Coordinator signing key, fingerprint ';
      keyline.appendChild(el('b', '', currentFp));
      keyline.appendChild(text(': '));
      keyline.appendChild(el('code', '', coord.public_key));
    } else if (!index.periods.length) {
      keyline.textContent = 'Coordinator signing key: not published yet.';
    } else {
      keyline.textContent = "Coordinator signing key: missing from the list. It is in index.json in the reports folder on GitHub.";
    }
    if (!index.periods.length) {
      list.replaceChildren(note('Nothing yet', 'No periods published.',
        'The first one appears after test rigs start running real jobs and the period has been closed for 7 days. Every file will also live in the '));
      return;
    }
    list.replaceChildren(...index.periods.slice().sort((a, b) => until(b) - until(a)).map((p) => {
      try { return card(p, currentFp); } catch { return broken(); }
    }));
  }

  const list = $('#periodlist');
  if (list) {
    list.setAttribute('aria-busy', 'true');
    load().finally(() => list.removeAttribute('aria-busy'));
  }
})();
