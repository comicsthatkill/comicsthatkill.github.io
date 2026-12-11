/* CTK tracking: UTM pass-through, click events, and Mit's no-track flag.
   Loaded (synchronously) before the Google tag on every page so the
   no-track flag can disable GA before gtag('config', ...) runs.
   - UTMs on arrival are saved for 30 days (a newer tagged visit replaces
     the old set whole, so campaigns never mix) and appended at click time
     to SimpleTix / Eventbrite / Cal.com links, including links rendered
     later from shows.json. UTMs already on a destination link win.
   - GA4 events: ticket_click for those outbound links, internal_click for
     same-site links (GA4 enhanced measurement only records outbound).
   - ?notrack=1 on any page turns GA off on that device; ?notrack=0 clears it. */
(function () {
  'use strict';
  var GA_ID = 'G-E1DWNVW1QV';
  var UTM_KEYS = ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term'];
  var KEY_DOMAINS = ['simpletix.com', 'eventbrite.com', 'cal.com'];
  var UTM_STORE = 'ctk_utms';
  var NOTRACK_STORE = 'ctk_notrack';
  var MAX_AGE_MS = 30 * 24 * 60 * 60 * 1000;

  function parseUtms(search) {
    var params = new URLSearchParams(search || '');
    var utms = {};
    UTM_KEYS.forEach(function (k) {
      var v = params.get(k);
      if (v) utms[k] = v;
    });
    return Object.keys(utms).length ? utms : null;
  }

  function freshUtms(stored, now) {
    if (!stored || !stored.utms || typeof stored.ts !== 'number') return null;
    if (now - stored.ts > MAX_AGE_MS) return null;
    var utms = {};
    UTM_KEYS.forEach(function (k) { if (stored.utms[k]) utms[k] = String(stored.utms[k]); });
    return Object.keys(utms).length ? utms : null;
  }

  function isKeyDomain(hostname) {
    var h = String(hostname || '').toLowerCase();
    return KEY_DOMAINS.some(function (d) { return h === d || h.slice(-(d.length + 1)) === '.' + d; });
  }

  function appendUtms(href, utms, base) {
    if (!utms) return href;
    var url;
    try { url = new URL(href, base); } catch (e) { return href; }
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return href;
    UTM_KEYS.forEach(function (k) {
      if (utms[k] && !url.searchParams.has(k)) url.searchParams.set(k, utms[k]);
    });
    return url.toString();
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { parseUtms: parseUtms, freshUtms: freshUtms, isKeyDomain: isKeyDomain, appendUtms: appendUtms };
  }
  if (typeof window === 'undefined' || typeof document === 'undefined') return;

  function store(op, key, value) {
    try {
      if (op === 'get') return window.localStorage.getItem(key);
      if (op === 'set') window.localStorage.setItem(key, value);
      if (op === 'remove') window.localStorage.removeItem(key);
    } catch (e) { /* private mode etc.: tracking just degrades */ }
    return null;
  }

  var query = new URLSearchParams(window.location.search);
  if (query.get('notrack') === '1') store('set', NOTRACK_STORE, '1');
  if (query.get('notrack') === '0') store('remove', NOTRACK_STORE);
  var notrack = store('get', NOTRACK_STORE) === '1';
  if (notrack) window['ga-disable-' + GA_ID] = true;

  var arrived = parseUtms(window.location.search);
  if (arrived) store('set', UTM_STORE, JSON.stringify({ utms: arrived, ts: Date.now() }));
  var saved = null;
  try { saved = JSON.parse(store('get', UTM_STORE) || 'null'); } catch (e) { saved = null; }
  var utms = arrived || freshUtms(saved, Date.now());

  function send(name, params) {
    if (notrack || typeof window.gtag !== 'function') return;
    params.transport_type = 'beacon';
    window.gtag('event', name, params);
  }

  function onClick(e) {
    var a = e.target && e.target.closest ? e.target.closest('a[href]') : null;
    if (!a) return;
    var url;
    try { url = new URL(a.getAttribute('href'), window.location.href); } catch (err) { return; }
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return;
    var text = (a.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 100);
    var params = { link_url: url.toString(), link_domain: url.hostname, link_text: text, page_path: window.location.pathname };
    if (utms) UTM_KEYS.forEach(function (k) { if (utms[k]) params['ctk_' + k] = utms[k]; });

    if (url.origin !== window.location.origin && isKeyDomain(url.hostname)) {
      var tagged = appendUtms(url.toString(), utms, window.location.href);
      if (tagged !== url.toString()) a.setAttribute('href', tagged);
      params.link_url = tagged;
      send('ticket_click', params);
    } else if (url.origin === window.location.origin) {
      /* Skip pure in-page anchors; everything else same-site counts. */
      if (url.pathname === window.location.pathname && url.search === window.location.search && url.hash) return;
      send('internal_click', params);
    }
    /* Other outbound links: GA4 enhanced measurement already records them. */
  }

  document.addEventListener('click', onClick, true);
  document.addEventListener('auxclick', onClick, true);
})();
