(function () {
  'use strict';
  var BASE = document.body.getAttribute('data-base') || '';

  // old WordPress search links (?s=...) -> the new search page
  var sp = new URLSearchParams(location.search);
  if (sp.get('s') && !document.getElementById('search-results')) {
    location.replace(BASE + '/search/?q=' + encodeURIComponent(sp.get('s')));
    return;
  }

  // phones and narrow screens: the sidebar drops below everything, so the newsletter sign-up is moved
  // into the page itself (at the end of the post, or after the third card on list pages) and back on wide screens
  var nl = document.querySelector('.widget_newsletter');
  if (nl && window.matchMedia) {
    var home = document.createComment('newsletter');
    nl.parentNode.insertBefore(home, nl);
    var narrow = window.matchMedia('(max-width: 1007px)');
    var place = function () {
      if (narrow.matches) {
        var body = document.querySelector('#content > article .entry-content');
        var article = document.querySelector('#content > article');
        var cards = document.querySelectorAll('#content .post-cards > .post-card');
        if (body) body.appendChild(nl);
        else if (cards.length) { var c = cards[Math.min(2, cards.length - 1)]; c.parentNode.insertBefore(nl, c.nextSibling); }
        else if (article) article.parentNode.insertBefore(nl, article.nextSibling);
        else return;
        nl.classList.add('newsletter-inline');
      } else {
        home.parentNode.insertBefore(nl, home.nextSibling);
        nl.classList.remove('newsletter-inline');
      }
    };
    place();
    if (narrow.addEventListener) narrow.addEventListener('change', place); else if (narrow.addListener) narrow.addListener(place);
  }

  // header search toggle
  var toggle = document.querySelector('.search-toggle');
  var box = document.getElementById('search-container');
  if (toggle && box) {
    toggle.addEventListener('click', function (e) {
      e.preventDefault();
      var open = box.classList.toggle('hide') === false;
      toggle.classList.toggle('active', open);
      toggle.querySelector('a').setAttribute('aria-expanded', open ? 'true' : 'false');
      if (open) { var f = box.querySelector('.search-field'); if (f) f.focus(); }
    });
  }

  // mobile menu
  var nav = document.getElementById('primary-navigation');
  var mt = nav && nav.querySelector('.menu-toggle');
  if (mt) {
    mt.addEventListener('click', function () {
      var on = nav.classList.toggle('toggled-on');
      mt.setAttribute('aria-expanded', on ? 'true' : 'false');
    });
  }

  // simple lightbox for links that point straight at an image
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('.entry-content a');
    if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
    var href = a.getAttribute('href') || '';
    if (!/\.(jpe?g|png|gif|webp|avif)(\?.*)?$/i.test(href) || !a.querySelector('img')) return;
    e.preventDefault();
    var lb = document.createElement('div');
    lb.className = 'mv-lightbox';
    var img = document.createElement('img');
    img.src = a.href;
    img.alt = '';
    lb.appendChild(img);
    lb.addEventListener('click', function () { lb.remove(); });
    document.addEventListener('keydown', function esc(ev) {
      if (ev.key === 'Escape') { lb.remove(); document.removeEventListener('keydown', esc); }
    });
    document.body.appendChild(lb);
  });

  // site search (search page only)
  var results = document.getElementById('search-results');
  if (!results) return;
  var params = new URLSearchParams(location.search);
  var q = (params.get('q') || '').trim();
  var input = document.querySelector('.search-page .search-field');
  if (input) input.value = q;
  if (!q) return;
  var title = document.getElementById('search-title');
  title.textContent = 'תוצאות חיפוש עבור: ' + q;
  document.title = 'חיפוש: ' + q + ' | ' + document.title.split(' | ').pop();
  results.innerHTML = '<p>מחפש…</p>';

  function norm(s) {
    return (s || '').toLowerCase()
      .replace(/[֑-ׇ]/g, '')                 // Hebrew points
      .replace(/["'`״׳“”„‘’\-–—:.,!?()\[\]]/g, ' ')
      .replace(/\s+/g, ' ');
  }
  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  var months = ['ינואר', 'פברואר', 'מרץ', 'אפריל', 'מאי', 'יוני', 'יולי', 'אוגוסט', 'ספטמבר', 'אוקטובר', 'נובמבר', 'דצמבר'];
  function hebDate(d) {
    var p = d.split('-');
    return +p[2] + ' ב' + months[+p[1] - 1] + ' ' + p[0];
  }

  fetch(BASE + '/search-index.json').then(function (r) { return r.json(); }).then(function (idx) {
    var terms = norm(q).split(' ').filter(Boolean);
    var hits = [];
    idx.forEach(function (p) {
      var t = norm(p.t), all = t + ' ' + norm(p.x) + ' ' + norm(p.c) + ' ' + norm(p.g);
      var score = 0;
      for (var i = 0; i < terms.length; i++) {
        if (all.indexOf(terms[i]) === -1) return;
        score += t.indexOf(terms[i]) !== -1 ? 3 : 1;
      }
      hits.push({ p: p, s: score });
    });
    hits.sort(function (a, b) { return b.s - a.s || (a.p.d < b.p.d ? 1 : -1); });
    if (!hits.length) {
      results.innerHTML = '<p>לא נמצאו תוצאות. אפשר לנסות מילים אחרות.</p>';
      return;
    }
    var shown = 0;
    function more() {
      var html = '';
      hits.slice(shown, shown + 30).forEach(function (h) {
        var p = h.p;
        html += '<div class="search-result">' +
          (p.i ? '<a href="' + esc(BASE + p.u) + '" tabindex="-1"><img loading="lazy" src="' + esc(p.i) + '" alt=""></a>' : '') +
          '<div><h2><a href="' + esc(BASE + p.u) + '">' + esc(p.t) + '</a></h2>' +
          '<p>' + hebDate(p.d) + ' · ' + esc(p.x.slice(0, 140)) + (p.x.length > 140 ? '…' : '') + '</p></div></div>';
      });
      shown += 30;
      var btn = results.querySelector('.search-more');
      if (btn) btn.remove();
      results.insertAdjacentHTML('beforeend', html);
      if (shown < hits.length) {
        results.insertAdjacentHTML('beforeend', '<button class="search-submit search-more">עוד תוצאות</button>');
        results.querySelector('.search-more').addEventListener('click', more);
      }
    }
    results.innerHTML = '<p>נמצאו ' + hits.length + ' תוצאות</p>';
    more();
  }).catch(function () {
    results.innerHTML = '<p>החיפוש לא זמין כרגע.</p>';
  });
})();

// ---- comment form (posts): reply links, send to the comments service, show the result
(function () {
  'use strict';
  var form = document.getElementById('commentform');
  if (!form) return;
  var respond = document.getElementById('respond');
  var home = respond.parentNode, homeNext = respond.nextSibling;
  var parentInput = document.getElementById('comment_parent');
  var cancel = document.getElementById('cancel-comment-reply-link');
  var title = document.getElementById('reply-title');
  var titleText = title.firstChild;
  var status = form.querySelector('.comment-status');
  var submit = form.querySelector('.submit');
  var opened = Date.now();

  function reset() {
    parentInput.value = '0';
    titleText.nodeValue = 'כתיבת תגובה ';
    cancel.hidden = true;
    home.insertBefore(respond, homeNext);
  }
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('.comment-reply-link');
    if (!a) return;
    e.preventDefault();
    parentInput.value = a.getAttribute('data-commentid');
    titleText.nodeValue = 'תגובה ל' + a.getAttribute('data-author') + ' ';
    cancel.hidden = false;
    a.closest('.comment-body').after(respond);
    form.querySelector('textarea').focus();
  });
  cancel.addEventListener('click', function (e) { e.preventDefault(); reset(); });

  function say(msg, ok, busy) {
    status.textContent = msg;
    status.className = 'comment-status ' + (busy ? 'is-busy' : ok ? 'is-ok' : 'is-error');
    if (!busy && status.scrollIntoView) status.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var data = {};
    new FormData(form).forEach(function (v, k) { data[k] = v; });
    if ((data.author || '').trim().length < 2) { say('נא לכתוב שם.', false); form.author.focus(); return; }
    if ((data.text || '').trim().length < 2) { say('נא לכתוב תגובה.', false); form.text.focus(); return; }
    if (data.email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(data.email)) { say('כתובת המייל לא תקינה.', false); form.email.focus(); return; }
    data.ts = opened;
    submit.disabled = true;
    submit.value = 'שולח…';
    say('שולח את התגובה…', true, true);
    fetch(form.getAttribute('data-endpoint'), {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data)
    }).then(function (r) { return r.json().catch(function () { return { ok: false }; }); })
      .then(function (res) {
        submit.disabled = false;
        submit.value = 'פרסום תגובה';
        if (res && res.ok) {
          form.text.value = '';
          say('✓ תודה! התגובה התקבלה ותופיע באתר אחרי אישור.', true);
        } else if (res && res.error === 'too_fast') {
          say('רגע, נסו לשלוח שוב בעוד כמה שניות.', false);
        } else if (res && res.error === 'links') {
          say('יש בתגובה יותר מדי קישורים.', false);
        } else {
          say('התגובה לא נשלחה. נסו שוב מאוחר יותר.', false);
        }
      })
      .catch(function () { submit.disabled = false; submit.value = 'פרסום תגובה'; say('התגובה לא נשלחה. בדקו את החיבור ונסו שוב.', false); });
  });
})();
