// Boats N Hoes Meme Lab: an in-browser meme maker and the approved-memes gallery.
// Everything is drawn locally on a <canvas>. Nothing is uploaded unless the visitor
// chooses to send a meme through the submission form on the same page.
(() => {
  const $ = (id) => document.getElementById(id);
  const canvas = $('meme-canvas');
  if (!canvas || !canvas.getContext) return;
  const ctx = canvas.getContext('2d');
  const top = $('meme-top'), bottom = $('meme-bottom'), size = $('meme-size');
  const format = $('meme-format'), ink = $('meme-ink'), mark = $('meme-mark');
  const ownFile = $('meme-own'), status = $('meme-status');
  const FORMATS = { square: [1080, 1080], wide: [1200, 675], tall: [1080, 1350] };
  const ORANGE = ['#ffb21e', '#ff493e'];
  const images = {};
  let template = 'boat';
  let own = null;

  // SVGs need a width/height to draw on a canvas in every browser, so they are loaded as
  // text, given one, and drawn from a data: URL (allowed by the site's image policy).
  function loadSvg(name, url, w, h) {
    return fetch(url).then((r) => (r.ok ? r.text() : Promise.reject(r.status))).then((text) => {
      const sized = text.replace('<svg ', `<svg width="${w}" height="${h}" `);
      return loadImage(name, 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(sized));
    });
  }
  function loadImage(name, src) {
    return new Promise((resolve) => {
      const img = new Image();
      img.onload = () => { images[name] = img; resolve(img); };
      img.onerror = () => resolve(null);
      img.src = src;
    });
  }

  function gradient(w, h) {
    const g = ctx.createLinearGradient(0, 0, w, h);
    g.addColorStop(0, ORANGE[0]); g.addColorStop(1, ORANGE[1]);
    return g;
  }
  function darkBackground(w, h) {
    ctx.fillStyle = '#090705'; ctx.fillRect(0, 0, w, h);
    const glow = ctx.createRadialGradient(w / 2, h / 2, 0, w / 2, h / 2, Math.max(w, h) * 0.6);
    glow.addColorStop(0, '#3a1a0b'); glow.addColorStop(1, '#090705');
    ctx.fillStyle = glow; ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = '#2a211b'; ctx.lineWidth = 2;
    for (let r = 1; r <= 5; r++) {
      ctx.beginPath(); ctx.arc(w / 2, h / 2, Math.min(w, h) * 0.12 * r, 0, Math.PI * 2); ctx.stroke();
    }
  }
  function fit(img, w, h, scale, cover) {
    const k = (cover ? Math.max : Math.min)(w / img.width, h / img.height) * scale;
    const dw = img.width * k, dh = img.height * k;
    ctx.drawImage(img, (w - dw) / 2, (h - dh) / 2, dw, dh);
  }

  function drawBackground(w, h) {
    if (template === 'boat') {
      darkBackground(w, h);
      if (images.boat) fit(images.boat, w, h, 0.62, false);
    } else if (template === 'logo') {
      ctx.fillStyle = gradient(w, h); ctx.fillRect(0, 0, w, h);
      if (images.mark) fit(images.mark, w, h, 0.5, false);
    } else if (template === 'card') {
      ctx.fillStyle = '#090705'; ctx.fillRect(0, 0, w, h);
      if (images.card) fit(images.card, w, h, 1, true);
    } else if (template === 'orange') {
      ctx.fillStyle = gradient(w, h); ctx.fillRect(0, 0, w, h);
    } else if (template === 'own' && own) {
      ctx.fillStyle = '#000'; ctx.fillRect(0, 0, w, h);
      fit(own, w, h, 1, true);
    } else {
      darkBackground(w, h);
    }
  }

  // text-fit-v1: every word typed ends up in the picture. Before 0.5.230 the text kept at
  // most 4 lines and never shrank, so long captions lost words (while the preview's label
  // still read them all out), one long word ran off both edges, and big top and bottom
  // text were drawn over each other.
  const LINE = 1.08; // line height, as a multiple of the font size
  const BLOCK = 0.44; // each caption keeps to its own 44% of the height, so they never meet
  const fontAt = (px) => `900 ${px}px Impact, "Arial Black", "Helvetica Neue", sans-serif`;
  function pieces(word) { // letters as people see them (an emoji with a skin tone stays whole)
    if (typeof Intl !== 'undefined' && Intl.Segmenter) {
      return Array.from(new Intl.Segmenter().segment(word), (s) => s.segment);
    }
    return Array.from(word);
  }
  function wrap(words, maxWidth) {
    const fits = (s) => ctx.measureText(s).width <= maxWidth;
    const lines = [];
    let line = '';
    lines.broken = false;
    for (const word of words) {
      const next = line ? line + ' ' + word : word;
      if (fits(next)) { line = next; continue; }
      if (line) lines.push(line);
      line = '';
      for (const c of pieces(word)) { // a word wider than a whole line breaks where it must
        if (line && !fits(line + c)) { lines.push(line); line = c; lines.broken = true; } else line += c;
      }
    }
    if (line) lines.push(line);
    return lines;
  }
  // The slider sets the largest size; the text only gets smaller when it wouldn't fit.
  function layout(text, w, h) {
    const words = text.toUpperCase().split(/\s+/).filter(Boolean);
    if (!words.length) return null;
    const wanted = Math.round((Number(size.value) / 1080) * w);
    const floor = Math.max(8, Math.round((16 / 1080) * w));
    let px = wanted;
    for (;;) {
      ctx.font = fontAt(px);
      const lines = wrap(words, w * 0.9);
      const room = Math.max(1, Math.floor((h * BLOCK) / (px * LINE)));
      // A word is only broken once shrinking to 60% of the chosen size can't keep it whole.
      const whole = !lines.broken || px <= Math.max(floor, wanted * 0.6);
      if (lines.length <= room && whole) return { px, lines, shrunk: px < wanted, cut: false };
      if (px <= floor) return { px, lines: lines.slice(0, room), shrunk: true, cut: true };
      px = Math.max(floor, Math.floor(px * 0.94));
    }
  }

  function drawText(text, w, h, atTop) {
    const fit = layout(text, w, h);
    if (!fit) return null;
    const { px, lines } = fit;
    ctx.font = fontAt(px);
    ctx.textAlign = 'center';
    ctx.textBaseline = atTop ? 'top' : 'bottom';
    ctx.lineJoin = 'round';
    const lh = px * LINE;
    const dark = ink.value === 'black';
    ctx.lineWidth = Math.max(4, px / 8);
    ctx.strokeStyle = dark ? '#ffffff' : '#000000';
    ctx.fillStyle = dark ? '#000000' : '#ffffff';
    lines.forEach((line, i) => {
      const y = atTop ? h * 0.04 + i * lh : h * 0.96 - (lines.length - 1 - i) * lh;
      ctx.strokeText(line, w / 2, y);
      ctx.fillText(line, w / 2, y);
    });
    return fit;
  }

  // Says so (once, not on every key) when the text had to get smaller or didn't all fit.
  const SHRUNK = 'The text is smaller than the size you picked, so all of it fits.';
  const CUT = 'Some of the text doesn\'t fit. Please shorten it.';
  let lastNote = '';
  function fitNote(fits) {
    const note = fits.some((f) => f && f.cut) ? CUT : fits.some((f) => f && f.shrunk) ? SHRUNK : '';
    if (note === lastNote) return; // only a change is news; other messages stay put
    if (note) status.textContent = note;
    else if (status.textContent === lastNote) status.textContent = '';
    lastNote = note;
  }
  // What a screen reader hears is what the picture shows: the typed words when all of them
  // fit, otherwise only the lines really drawn.
  function spoken(text, fit) {
    if (!fit) return '';
    return fit.cut ? fit.lines.join(' ') + ' (cut short)' : text.trim().split(/\s+/).join(' ');
  }

  function draw() {
    const [w, h] = FORMATS[format.value] || FORMATS.square;
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    ctx.clearRect(0, 0, w, h);
    drawBackground(w, h);
    const fitTop = drawText(top.value, w, h, true);
    const fitBottom = drawText(bottom.value, w, h, false);
    if (mark.checked) {
      const px = Math.round(w / 45);
      ctx.font = `700 ${px}px ui-monospace, "SF Mono", monospace`;
      ctx.textAlign = 'right'; ctx.textBaseline = 'bottom';
      ctx.fillStyle = 'rgba(255,255,255,.75)';
      ctx.fillText('boatsnhoes.meme', w - px, h - px * 0.6);
    }
    const words = [spoken(top.value, fitTop), spoken(bottom.value, fitBottom)].filter(Boolean).join(' / ');
    canvas.setAttribute('aria-label', 'Meme preview' + (words ? ': ' + words : ' with no text yet'));
    fitNote([fitTop, fitBottom]);
  }

  function choose(name) {
    template = name;
    document.querySelectorAll('[data-template]').forEach((b) =>
      b.setAttribute('aria-pressed', String(b.dataset.template === name)));
    $('meme-own-row').hidden = name !== 'own';
    draw();
  }

  // Resolves to null (never throws) when the browser can't make the picture, e.g. a
  // canvas it considers "tainted" (SecurityError) or one too big for its memory.
  function toBlob() {
    return new Promise((resolve) => {
      try { canvas.toBlob((b) => resolve(b && b.size ? b : null), 'image/png'); }
      catch (e) { resolve(null); }
    });
  }

  document.querySelectorAll('[data-template]').forEach((b) =>
    b.addEventListener('click', () => choose(b.dataset.template)));
  [top, bottom, size, format, ink, mark].forEach((el) => el.addEventListener('input', draw));

  let ownTurn = 0; // only the newest picture chosen counts, however long an older one takes
  ownFile.addEventListener('change', () => {
    const turn = ++ownTurn;
    const file = ownFile.files && ownFile.files[0];
    if (!file) return;
    if (!/^image\/(png|jpeg|gif|webp)$/.test(file.type) || file.size > 15 * 1024 * 1024) {
      status.textContent = 'Use a PNG, JPEG, GIF or WebP picture under 15 MB.';
      return;
    }
    const reader = new FileReader(); // read locally; the picture never leaves this browser
    reader.onload = () => loadImage('own', reader.result).then((img) => {
      if (turn !== ownTurn) return; // a newer choice came in while this one was loading
      own = img;
      status.textContent = img ? 'Your picture is loaded (it stays on your device).' : 'That picture could not be opened.';
      draw();
    });
    reader.readAsDataURL(file);
  });

  // The submission form: Netlify refuses a whole form post over 8 MB, which would lose
  // what the visitor typed, so the picture is checked here before anything is sent.
  // This is a convenience, not a gate: the owner's review and `app.meme_gallery add`
  // check every file again before anything is posted.
  const SUBMIT_MAX_BYTES = 7.5 * 1024 * 1024; // keep in step with the "under 7.5 MB" line on the page
  const submitFile = $('submit-file'), submitStatus = $('submit-status');
  function looksLikePicture(b) {
    const at = (i, text) => [...text].every((c, k) => b[i + k] === c.charCodeAt(0));
    return (b.length >= 8 && b[0] === 0x89 && at(1, 'PNG\r\n\x1a\n'))
      || (b.length >= 3 && b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff)
      || (b.length >= 6 && (at(0, 'GIF87a') || at(0, 'GIF89a')))
      || (b.length >= 12 && at(0, 'RIFF') && at(8, 'WEBP'));
  }
  async function checkSubmission() {
    if (!submitFile) return true;
    const file = submitFile.files && submitFile.files[0];
    let problem = '';
    if (file) {
      if (file.size > SUBMIT_MAX_BYTES) {
        problem = `That picture is ${(file.size / 1048576).toFixed(1)} MB. Please send one under 7.5 MB.`;
      } else {
        let head = new Uint8Array(0);
        try { head = new Uint8Array(await file.slice(0, 16).arrayBuffer()); } catch (e) { /* unreadable */ }
        if (!looksLikePicture(head)) problem = 'That file isn\'t a PNG, JPEG, GIF or WebP picture.';
      }
    }
    // Only the newest choice counts: a slow read of an older file must not overwrite it.
    if (file !== (submitFile.files && submitFile.files[0])) return false;
    submitFile.setCustomValidity(problem);
    if (submitStatus) submitStatus.textContent = problem;
    return !problem;
  }
  if (submitFile) {
    submitFile.addEventListener('change', () => { checkSubmission(); });
    // If the visitor presses Send before the check above has finished, wait for it.
    // (Browsers without requestSubmit still get the check through "change".)
    const form = submitFile.form;
    let checked = false;
    if (form && form.requestSubmit) form.addEventListener('submit', async (ev) => {
      if (checked) return;
      ev.preventDefault();
      if (await checkSubmission()) {
        checked = true; // requestSubmit validates and fires "submit" right away
        try { form.requestSubmit(); } finally { checked = false; }
      } else submitFile.reportValidity();
    });
  }

  $('meme-download').addEventListener('click', async () => {
    const blob = await toBlob();
    if (!blob) { status.textContent = 'Your browser could not make the picture.'; return; }
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = 'bnh-meme.png';
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    status.textContent = 'Saved as bnh-meme.png.';
  });

  $('meme-use').addEventListener('click', async () => {
    const input = $('submit-file');
    const blob = await toBlob();
    if (!blob) { status.textContent = 'Your browser could not make the picture.'; return; }
    try {
      const dt = new DataTransfer();
      dt.items.add(new File([blob], 'bnh-meme.png', { type: 'image/png' }));
      input.files = dt.files;
      await checkSubmission(); // setting .files doesn't fire "change"
      status.textContent = 'Added to the submission form below.';
      $('submit').scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
      input.focus({ preventScroll: true });
    } catch (e) {
      status.textContent = 'Your browser can\'t attach it directly: download it, then choose the file in the form below.';
    }
  });

  Promise.all([
    loadSvg('boat', '/assets/boat-orange.svg', 800, 600),
    loadSvg('mark', '/assets/mark-orange.svg', 512, 512),
    loadImage('card', '/assets/og-home.png'),
  ]).then(draw);
  choose('boat');

  // Approved memes: the owner adds files to /assets/memes/ and lists them in gallery.json.
  const gallery = $('meme-gallery');
  if (gallery) {
    fetch('/assets/memes/gallery.json', { cache: 'no-cache' })
      .then((r) => (r.ok ? r.json() : { memes: [] }))
      .catch(() => ({ memes: [] }))
      .then((data) => {
        const memes = (data && Array.isArray(data.memes) ? data.memes : [])
          .filter((m) => m && typeof m.file === 'string' && /^\/assets\/memes\/[A-Za-z0-9._-]+\.(png|jpe?g|gif|webp)$/.test(m.file)
            && typeof m.alt === 'string' && m.alt.trim());
        if (!memes.length) return;
        gallery.textContent = '';
        gallery.className = 'kit';
        memes.slice(0, 60).forEach((m) => {
          const fig = document.createElement('figure');
          fig.className = 'asset';
          fig.style.margin = '0';
          const img = document.createElement('img');
          img.src = m.file; img.alt = m.alt.slice(0, 300); img.loading = 'lazy';
          img.style.borderRadius = '8px';
          fig.appendChild(img);
          if (typeof m.credit === 'string' && m.credit.trim()) {
            const cap = document.createElement('figcaption');
            cap.className = 'fine';
            cap.textContent = 'By ' + m.credit.slice(0, 60);
            fig.appendChild(cap);
          }
          gallery.appendChild(fig);
        });
      });
  }
})();
