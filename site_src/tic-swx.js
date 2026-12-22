/*! tic-swx.js v1.0 · The Intelligence Company: "Space weather now", NOAA's three space weather scales and any ICAO
 *  aviation advisory in force, in one line · canonical copy: the hub's site/shared/tic-swx.js
 *  (copy into each site with tic-swx.css; keep the version line).
 *  SPDX-License-Identifier: MIT. Copyright (c) 2026 The Intelligence Company. MIT in every repository it is
 *  copied into, whatever that repository's own licence.
 *
 *  It reads Noisefloor's current space weather file (contract nf-swx/1, data/swx/current.json: NOAA SWPC's scales
 *  and the ICAO space weather centres' advisories, rebuilt about once an hour) once when the script runs, without
 *  cookies, and always checks a cached copy with the server first. The site's CSP connect-src must allow https://noisefloor.theintelligence.company.
 *
 *  Use: an empty, hidden element where the line goes. It may be a <p> or a <div>: only inline content goes in.
 *    <p data-tic-swx hidden></p>
 *  or, from a script:
 *    TicSwx.render(el, { label: "Space weather now", effect: "hf", link: true })
 *  Options (attributes on the element): data-label, the bold lead-in; data-effect, one of the file's effect lines
 *  (its `effects` keys, such as "hf", "satcom" or "spacecraft") quoted after the levels in Noisefloor's own words;
 *  data-link="off", no link to Noisefloor. TicSwx.read() gives the same read to a page that wants the whole file.
 *
 *  What it shows: for each NOAA scale its name in words and the level now, in the file's own text ("below G1",
 *  "G3 (strong)"), with the highest level of the last 24 hours when that was higher; then whether an ICAO centre has
 *  an advisory in force; then when the file was read from NOAA: the time alone, in the viewer's zone and named,
 *  through tic-time.js when the page has it (a line on screen is never more than three hours old), or the date and
 *  time in UTC without it.
 *
 *  What it never shows: a reading past its time. The element stays hidden when the file is older than its own
 *  valid_for_s (three hours), when the file marks NOAA's data stale, when NOAA's levels could not be read, when the
 *  contract is not nf-swx/1, or when the read fails. Hidden means no current reading, never quiet. A line on screen
 *  is checked every five minutes, read again once it is over an hour old, and hidden when it passes its time.
 *  An advisory list the file could not read is said to be unread, never "none in force". A forecast level is called
 *  a forecast. A level of 1 or more is bold, never colour alone. No inline styles, no HTML strings.
 */
(function () {
  "use strict";
  var NF = "https://noisefloor.theintelligence.company";
  var FILE = NF + "/data/swx/current.json";
  var VALID_S = 10800;          // the contract's default life of a reading, when the file states none
  var AHEAD_MS = 10 * 60e3;     // a file dated further ahead than this is not trusted
  var CHECK_MS = 5 * 60e3;      // how often a line on screen is checked against its time
  var REREAD_MS = 65 * 60e3;    // the file is rebuilt about hourly: read again once the copy held is older
  var RETRY_MS = 15 * 60e3;     // and no more often than this
  var SCALES = [["G", "Geomagnetic storm"], ["R", "Radio blackout"], ["S", "Solar radiation storm"]];
  var WORDS = ["", "minor", "moderate", "strong", "severe", "extreme"];   // NOAA's descriptors for levels 1 to 5
  // The centres' effect codes and levels in plain words. Keys are lower case; an unknown code falls back to the
  // file's own name for it.
  var EFFECTS = { "gnss": "satellite navigation", "hf com": "HF radio", "satcom": "satellite communications",
    "radiation": "radiation" };
  var LEVELS = { mod: "moderate", sev: "severe" };
  var held = null, reading = null, lastRead = 0, targets = [], timer = null, tracked = false;

  function el(tag, cls, kids, attrs) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    for (var k in attrs || {}) if (attrs[k] != null) e.setAttribute(k, attrs[k]);
    (kids || []).forEach(function (c) { if (c != null) e.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return e;
  }
  function short(v, max) { return typeof v === "string" && v.trim() && v.length <= max ? v.trim() : null; }
  function level(v) { return typeof v === "number" && v >= 0 && v <= 5 && Math.floor(v) === v ? v : null; }

  // The file as the line needs it, or null when there is no current reading. Pure: `now` is passed in.
  function model(d, now) {
    if (!d || typeof d !== "object") return null;
    if (d.contract != null && !/^nf-swx\/1(\.|$)/.test(String(d.contract))) return null;
    var gen = Date.parse(d.generated);
    if (isNaN(gen)) return null;
    var life = Number(d.valid_for_s) > 0 ? Number(d.valid_for_s) : VALID_S;
    if (now - gen > life * 1000 || gen - now > AHEAD_MS) return null;
    var noaaStale = (Array.isArray(d.sources) ? d.sources : []).some(function (s) {
      return s && s.id === "noaa-swpc" && s.stale === true;
    });
    if (noaaStale) return null;
    var sc = d.scales && typeof d.scales === "object" ? d.scales : {};
    var scales = SCALES.map(function (row) {
      var s = sc[row[0]] && typeof sc[row[0]] === "object" ? sc[row[0]] : {};
      var n = level(s.now), max = level(s.max_24h);
      return { letter: row[0], name: row[1], now: n,
        text: n === null ? "not read" : short(s.text, 40) || (n ? row[0] + n + " (" + WORDS[n] + ")" : "below " + row[0] + "1"),
        max24: n !== null && max !== null && max > n ? row[0] + max : null };
    });
    if (scales.every(function (s) { return s.now === null; })) return null;
    return { generated: new Date(gen).toISOString().replace(/\.\d{3}Z$/, "Z"), expires: gen + life * 1000, scales: scales,
      advisories: advisories(d), effects: effects(d), link: ownLink(d.about) };
  }

  // { state: "unread" } when the file says the centres' listing could not be read, "none" when it was read and
  // nothing is in force, "in force" with one short phrase per advisory, or null when the file carries no list.
  function advisories(d) {
    if (typeof d.advisories_state === "string" && d.advisories_state.trim()) return { state: "unread", list: [] };
    if (!Array.isArray(d.advisories)) return null;
    var list = d.advisories.filter(function (a) { return a && (a.in_force === true || a.status === "in force"); })
      .map(function (a) {
        var effect = String(a.effect || "").split(/\s+and\s+/i).map(function (e) {
          return EFFECTS[e.trim().toLowerCase()] || null;
        });
        var what = effect.length && effect.every(Boolean) ? effect.join(" and ") : short(a.effect_name, 40) || "space weather";
        var observed = a.observed !== false;   // the file sets observed: false when only a forecast level is given
        var code = String((observed ? a.level : a.forecast_level) || "").toLowerCase();
        var word = LEVELS[code] || (observed ? short(a.level_name, 20) : null);
        var centre = short(a.centre, 20);
        return (observed ? "" : "forecast ") + (word ? word + " " : "") + what + " effects" + (centre ? " (" + centre + ")" : "");
      });
    return { state: list.length ? "in force" : "none", list: list };
  }

  // The file's effect lines, each quoted whole; none when the file marks them stale.
  function effects(d) {
    var out = {}, e = d.effects && typeof d.effects === "object" ? d.effects : null;
    if (!e || e.stale === true) return out;
    Object.keys(e).forEach(function (k) {
      var t = e[k] && short(e[k].text, 600);
      if (t) out[k] = t;
    });
    return out;
  }

  // The file's own page for the reading, used only when it is an https address on Noisefloor.
  function ownLink(about) {
    try {
      var u = new URL(about);
      return u.protocol === "https:" && u.origin === NF ? u.href : NF + "/";
    } catch (e) { return NF + "/"; }
  }

  function read(force) {
    if (!reading || force) {
      lastRead = Date.now();
      var ctl = "AbortController" in window ? new AbortController() : null;
      var stop = ctl ? setTimeout(function () { ctl.abort(); }, 8000) : null;
      // no-cache: the browser checks its copy with Noisefloor before using it (the file may be served from a
      // browser's cache for up to an hour after it has been replaced), and gets a short "not modified" when it is current.
      var opts = { credentials: "omit", cache: "no-cache" };
      if (ctl) opts.signal = ctl.signal;
      var p = fetch(FILE, opts).then(function (r) {
        if (stop) clearTimeout(stop);
        if (!r.ok) throw new Error("space weather file " + r.status);
        return r.json();
      }).then(function (d) { held = d; return d; });
      if (!reading) reading = p;
      else p.then(function () { reading = p; }, function () { /* keep the copy held */ });
      return p;
    }
    return reading;
  }

  function sep() { return el("span", "tic-swx-sep", [" · "], { "aria-hidden": "true" }); }

  function draw(target, now) {
    var opts = target._ticSwx || {}, m = held ? model(held, now) : null;
    if (!m) { target.hidden = true; target.replaceChildren(); return false; }
    var kids = [el("strong", "tic-swx-h", [opts.label || "Space weather now"])];
    m.scales.forEach(function (s) {
      var value = s.now ? el("strong", "tic-swx-up", [s.text]) : el("span", "tic-swx-v", [s.text]);
      var part = [s.name + ": ", value];
      if (s.max24) part.push(" (" + s.max24 + " in the last 24 hours)");
      kids.push(sep(), el("span", "tic-swx-s", part));
    });
    var a = m.advisories;
    if (a) {
      var text = a.state === "unread" ? "ICAO aviation advisories not read"
        : a.state === "none" ? "No ICAO aviation advisory in force"
        : "ICAO aviation " + (a.list.length > 1 ? "advisories" : "advisory") + " in force: " + a.list.slice(0, 2).join("; ") +
          (a.list.length > 2 ? "; and " + (a.list.length - 2) + " more" : "");
      kids.push(sep(), a.state === "in force" ? el("strong", "tic-swx-adv tic-swx-up", [text]) : el("span", "tic-swx-adv", [text]));
    }
    if (opts.effect && m.effects[opts.effect]) kids.push(sep(), el("span", "tic-swx-fx", [m.effects[opts.effect]]));
    kids.push(sep(), el("span", "tic-swx-src", ["NOAA scales read ",
      el("time", "tic-swx-when", [m.generated.replace("T", " ").slice(0, 16) + " UTC"], { datetime: m.generated, "data-tic": "time" })]));
    if (opts.link !== false) {
      var away = window.location.origin !== NF;
      kids.push(sep(), el("a", "tic-swx-open", away
        ? ["Space weather on Noisefloor ↗", el("span", "tic-swx-sr", [" (opens in a new tab)"])]
        : ["Sources and method"], away ? { href: m.link, target: "_blank", rel: "noopener" } : { href: m.link }));
    }
    target.classList.add("tic-swx");
    target.replaceChildren.apply(target, kids);
    if (window.TicTime) window.TicTime.renderAll(target);
    target.hidden = false;
    return true;
  }

  function drawAll(now) { targets.forEach(function (t) { if (t.isConnected) draw(t, now); }); }

  // Checks every line against the clock; reads the file again when the copy held is over an hour old.
  function check(now) {
    now = now || Date.now();
    var gen = held ? Date.parse(held.generated) : NaN;
    if (targets.length && (isNaN(gen) || now - gen > REREAD_MS) && Date.now() - lastRead >= RETRY_MS) {
      return read(true).then(function () { drawAll(now); return true; }, function () { drawAll(now); return false; });
    }
    drawAll(now);
    return Promise.resolve(true);
  }

  function watch() {
    if (!tracked && window.TicTime && window.TicTime.onChange) {
      tracked = true;
      window.TicTime.onChange(function () { targets.forEach(function (t) { window.TicTime.renderAll(t); }); });
    }
    if (timer) return;
    timer = setInterval(function () { if (!document.hidden) check(); }, CHECK_MS);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) check(); });
  }

  // Resolves true when the line is on screen, false when there is no current reading or the read failed.
  function render(target, opts) {
    if (!target) return Promise.resolve(false);
    target._ticSwx = opts || {};
    if (targets.indexOf(target) < 0) targets.push(target);
    watch();
    return read().then(function () { return draw(target, Date.now()); }, function () { target.hidden = true; return false; });
  }

  function auto() {
    var els = document.querySelectorAll("[data-tic-swx]");
    for (var i = 0; i < els.length; i++) {
      render(els[i], { label: els[i].getAttribute("data-label") || "", effect: els[i].getAttribute("data-effect") || "",
        link: els[i].getAttribute("data-link") !== "off" });
    }
  }

  window.TicSwx = { version: "1.0", render: render, read: function () { return read(); }, file: FILE,
    _model: model, _check: check };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", auto); else auto();
})();
