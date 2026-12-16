// Quarterly digest: renders data/quarters.json (blackout/quarters.py).
(function () {
  'use strict';
  const SHOW = 10;
  const $ = (id) => document.getElementById(id);
  const num = (v, d = 0) => (v === null || v === undefined ? '' : Number(v).toLocaleString(undefined, { maximumFractionDigits: d }));
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const day = (iso) => {
    const d = new Date(iso + 'T00:00:00Z');
    return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
  };
  let all = false;
  let doc = null;

  function render() {
    const q = doc.quarters.find((x) => x.quarter === $('q-pick').value) || doc.quarters[0];
    const t = q.total;
    $('q-state').textContent = q.complete
      ? `Complete: all ${q.days} days, ${day(q.first)} to ${day(q.last)} (UTC).`
      : `Partial: ${q.days_held} of ${q.days} days held, ${day(q.held_from)} to ${day(q.held_to)} (UTC).`;
    $('q-total').innerHTML = `<p>${num(t.countries_with_outage)} countries with outage hours; ${num(t.episodes)} IODA episodes; `
      + `${num(t.hours, 1)} outage hours (${num(t.standing_hours, 1)} more standing); `
      + `${t.radar_outages === null ? 'no' : num(t.radar_outages)} Radar-annotated outages and `
      + `${t.radar_anomalies === null ? 'no' : num(t.radar_anomalies)} verified Radar anomalies; `
      + `${t.netblocks === null ? 'no' : num(t.netblocks)} NetBlocks connectivity posts.</p>`;
    $('q-months').innerHTML = '<thead><tr><th scope="col">Month</th><th scope="col">Episodes</th><th scope="col">Outage hours</th></tr></thead><tbody>'
      + q.months.map((m) => `<tr><th scope="row">${esc(m.month)}</th><td>${num(m.episodes)}</td><td>${num(m.hours, 1)}</td></tr>`).join('')
      + '</tbody>';
    const prev = q.previous ? `<th scope="col">Hours, ${esc(q.previous)}</th>` : '';
    const rows = all ? q.countries : q.countries.slice(0, SHOW);
    $('q-countries').innerHTML = '<thead><tr><th scope="col">Country</th><th scope="col">Outage hours</th>' + prev
      + '<th scope="col">Days with outage</th><th scope="col">Episodes</th><th scope="col">Standing hours</th>'
      + '<th scope="col">Radar outages</th><th scope="col">Radar anomalies</th><th scope="col">NetBlocks posts</th></tr></thead><tbody>'
      + rows.map((c) => `<tr><th scope="row">${esc(c.name)} <span class="muted">${esc(c.cc)}</span></th>`
        + `<td>${num(c.hours, 1)}</td>${q.previous ? `<td>${num(c.hours_previous, 1)}</td>` : ''}<td>${num(c.outage_days)}</td>`
        + `<td>${num(c.episodes)}</td><td>${num(c.standing_hours, 1)}</td><td>${num(c.radar_outages)}</td><td>${num(c.radar_anomalies)}</td><td>${num(c.netblocks)}</td></tr>`).join('')
      + '</tbody>';
    const more = $('q-more');
    more.hidden = q.countries.length <= SHOW;
    more.textContent = all ? `Show first ${SHOW}` : `Show all ${q.countries.length}`;
  }

  async function start() {
    try {
      const r = await fetch('data/quarters.json', { cache: 'no-cache' });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      doc = await r.json();
    } catch (e) {
      $('q-state').textContent = `The digest could not be read (${e.message}).`;
      return;
    }
    if (!doc.quarters || !doc.quarters.length) {
      $('q-state').textContent = 'No archived days yet.';
      return;
    }
    $('q-pick').innerHTML = doc.quarters.map((q) => `<option value="${esc(q.quarter)}">${esc(q.quarter)}${q.complete ? '' : ' (partial)'}</option>`).join('');
    $('q-pick').addEventListener('change', () => { all = false; render(); });
    $('q-more').addEventListener('click', () => { all = !all; render(); });
    render();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
