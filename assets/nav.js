// Boats N Hoes: what every subpage shares: the phone menu, the Copy buttons and the notice
// for a paste that didn't fit a field.
// Pages with more behaviour (the GPU page, the logbook) load this first, then their own script.
(() => {
  // ---- Phone menu (menu-keys-v1) ------------------------------------------------------
  // Escape closes it and puts focus back on the Menu button; moving focus out of it by
  // keyboard closes it too, so an open menu never sits over the page you tabbed into.
  const menu = document.getElementById('menubtn'), nav = document.getElementById('navlinks');
  if (menu && nav) {
    const isOpen = () => nav.classList.contains('open');
    const setOpen = (open) => { nav.classList.toggle('open', open); menu.setAttribute('aria-expanded', String(open)); };
    menu.addEventListener('click', () => setOpen(!isOpen()));
    nav.querySelectorAll('a').forEach((a) => a.addEventListener('click', () => setOpen(false)));
    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape' || !isOpen()) return;
      const wasInside = nav.contains(document.activeElement) || document.activeElement === menu;
      setOpen(false);
      if (wasInside) menu.focus();
    });
    const left = (e) => {
      const to = e.relatedTarget; // null when focus goes nowhere (a tap on empty page): keep it open
      if (to && to !== menu && !nav.contains(to)) setOpen(false);
    };
    menu.addEventListener('focusout', left);
    nav.addEventListener('focusout', left);
  }

  // ---- Copy buttons (copy-buttons-v1) ---------------------------------------------------
  // A Copy button only says "Copied" when the text really reached the clipboard. If the
  // browser refuses, it says so, selects the text on the page (press Ctrl+C) and tells a
  // screen reader too. Its own label is kept once, so quick clicks can't leave it stuck.
  const live = document.createElement('p');
  live.className = 'sr-only'; live.setAttribute('role', 'status'); live.setAttribute('aria-live', 'polite');
  document.body.appendChild(live);
  const say = (msg) => { live.textContent = ''; setTimeout(() => { live.textContent = msg; }, 50); };
  const labels = new WeakMap(), timers = new WeakMap();

  function oldWayCopy(text, btn) {
    const t = document.createElement('textarea');
    t.value = text; t.setAttribute('readonly', ''); t.setAttribute('aria-hidden', 'true');
    t.style.position = 'fixed'; t.style.top = '-1000px'; t.style.opacity = '0';
    document.body.appendChild(t); t.select();
    let ok = false;
    try { ok = document.execCommand('copy') === true; } catch { ok = false; }
    t.remove();
    btn.focus({ preventScroll: true }); // select() moved focus into the textarea
    return ok;
  }
  function selectText(node) {
    try { const r = document.createRange(); r.selectNodeContents(node); const s = getSelection(); s.removeAllRanges(); s.addRange(r); return true; }
    catch { return false; }
  }
  // text: what to copy; btn: the button; shown: the element showing the same text (selected
  // on failure), if any; hint: what to say on failure when there is nothing to select.
  async function copy(text, btn, shown, hint) {
    if (!labels.has(btn)) labels.set(btn, btn.textContent);
    let ok = false;
    try {
      if (!navigator.clipboard || !navigator.clipboard.writeText) throw new Error('no clipboard');
      await navigator.clipboard.writeText(text); ok = true;
    } catch { ok = oldWayCopy(text, btn); }
    clearTimeout(timers.get(btn));
    if (ok) {
      btn.textContent = 'Copied ✓';
      say('Copied.');
    } else {
      btn.textContent = 'Not copied';
      say(shown && selectText(shown)
        ? 'Your browser didn\'t allow copying. The text is selected: press Ctrl+C (Command+C on a Mac).'
        : (hint || 'Your browser didn\'t allow copying. Select the text and copy it yourself.'));
    }
    timers.set(btn, setTimeout(() => { btn.textContent = labels.get(btn); }, ok ? 1400 : 4000));
    return ok;
  }
  window.bnhCopy = copy;
  document.querySelectorAll('.cmd .copy').forEach((b) => b.addEventListener('click', () => {
    const code = b.parentElement.querySelector('code');
    copy(code.textContent, b, code);
  }));

  // ---- Pastes that don't fit (paste-fit-v1) ---------------------------------------------
  // A field with `maxlength` keeps only what fits when you paste and drops the rest without
  // a word. Say how much was left out, under the field and to screen readers. The note
  // goes when the field is next changed. A page that would rather keep the whole paste and
  // explain the limit itself (the GPU page's report field) removes its `maxlength` first.
  const fits = (f) => f && f.maxLength >= 0 && (f.tagName === 'TEXTAREA' ||
    (f.tagName === 'INPUT' && /^(text|search|url|tel)$/.test(f.type)));
  const notes = new WeakMap();
  let pasting = null;
  function noteFor(f) {
    let n = notes.get(f);
    if (!n) {
      n = document.createElement('span');
      n.className = 'fine'; n.id = 'paste-note-' + Math.random().toString(36).slice(2, 10);
      n.setAttribute('aria-hidden', 'true'); // spoken through the live region, not as the name
      n.hidden = true;
      (f.closest('label') || f.parentElement).appendChild(n);
      f.setAttribute('aria-describedby', ((f.getAttribute('aria-describedby') || '') + ' ' + n.id).trim());
      notes.set(f, n);
    }
    return n;
  }
  function pasteCut(f, pasted) {
    let text = pasted.replace(/\r\n?/g, '\n');
    if (f.tagName === 'INPUT') text = text.replace(/\n/g, ''); // one-line fields drop line breaks
    const start = f.selectionStart ?? f.value.length, end = f.selectionEnd ?? start;
    const room = Math.max(0, f.maxLength - (f.value.length - (end - start)));
    return Math.max(0, text.length - room);
  }
  document.addEventListener('paste', (e) => {
    const f = e.target;
    if (!fits(f) || !e.clipboardData) return;
    const cut = pasteCut(f, e.clipboardData.getData('text/plain') || '');
    if (!cut) return;
    const n = noteFor(f), max = f.maxLength.toLocaleString('en-US');
    n.textContent = `This field holds up to ${max} characters, so the last ${cut.toLocaleString('en-US')} `
      + `you pasted ${cut === 1 ? 'was' : 'were'} left out.`;
    n.hidden = false;
    say(n.textContent);
    pasting = f; setTimeout(() => { pasting = null; }, 0); // the paste's own input event keeps it
  }, true);
  document.addEventListener('input', (e) => {
    const n = notes.get(e.target);
    if (n && e.target !== pasting) { n.hidden = true; n.textContent = ''; }
  }, true);
})();
