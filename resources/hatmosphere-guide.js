/* HATMOSPHERE map guide: one walk and one reading at a time, a legend for what is
   showing, and example views you can link to (for example index.html#mvan-depot). */
(function () {
  document.title = 'HATMOSPHERE map';

  var RUNS = [
    { id: 'Mvan', label: 'Mvan, Yaoundé' },
    { id: 'Tropicana', label: 'Tropicana, Yaoundé' },
    { id: 'SIL', label: 'SIL' },
    { id: 'Eggertsville', label: 'Eggertsville, Buffalo NY' },
    { id: 'Yatto', label: 'Yatto (estimated route)',
      warn: 'The GPS did not log on this walk. The route was estimated from the waypoints I recorded and the photos, so the path is real but the position of each dot along it is approximate.' },
    { id: 'Souza', label: 'Souza (one location only)',
      warn: 'No route was recorded here. The dots are spread along a short line around one known spot, so their order and spacing mean nothing.' }
  ];
  var VARS = [
    ['PM2.5', 'PM2.5 (fine particles)', 'Fine particles in micrograms per cubic metre, humidity corrected. Colours follow the US air quality scale.'],
    ['PM1.0', 'PM1.0 (finest particles)', 'Very fine particles. There is no official scale for PM1.0, so the colours reuse the PM2.5 bands.'],
    ['PM10', 'PM10 (coarse dust)', 'Coarse particles such as road dust, in micrograms per cubic metre.'],
    ['CO', 'Carbon monoxide (relative)', 'Compared with a rolling 15 minute baseline. This shows change, not exact amounts, because the gas sensor ran at 3.3 V.'],
    ['NO2', 'Nitrogen dioxide (relative)', 'Compared with a rolling 15 minute baseline. This shows change, not exact amounts.'],
    ['NH3', 'Ammonia (relative)', 'Compared with a rolling 15 minute baseline. This shows change, not exact amounts.'],
    ['CO2', 'Carbon dioxide', 'Parts per million from the CO2 sensor, grouped by how stuffy the air is.'],
    ['RelativeLoudness', 'Sound level (relative)', 'How loud it was compared with the rest of the walk. The microphone is not calibrated.'],
    ['Humidity', 'Humidity', ''],
    ['Temp', 'Temperature', ''],
    ['Light', 'Light', 'From the UV and light sensor. Dark readings usually mean the hat was indoors.']
  ];
  // Highlights: each opens the map on one walk and one reading. "win" is a list of time windows
  // (local time of the walk) whose points the map zooms to and rings. The highlights page
  // (highlights/index.html) links here with these ids, for example index.html#mvan-depot.
  var EXAMPLES = [
    { id: 'mvan-depot', n: 1, run: 'Mvan', v: 'PM2.5', label: 'Mvan: the depot plume', ring: true,
      win: [['2026-07-04T18:12:47', '2026-07-04T18:15:27']],
      note: 'The ringed dots are the plume: PM2.5 went from 34 to 495 micrograms per cubic metre in 50 seconds and was back near 40 within about two and a half minutes. The raw reading was about 946, above the sensor's range of about 500, so the size of the peak is uncertain.' },
    { id: 'mvan-dusk', n: 2, run: 'Mvan', v: 'PM2.5', label: 'Mvan: the evening build-up',
      note: 'The whole outdoor walk. Click dots to see their times. Readings logged between about 18:15 and 18:45, as the light faded, run about 2.4 times higher than those from 17:46 to 18:00.' },
    { id: 'eggertsville-outside', n: 3, run: 'Eggertsville', v: 'PM2.5', label: 'Eggertsville: stepping outside', ring: true,
      win: [['2026-07-17T19:06:27', '2026-07-17T19:14:37']],
      note: 'The ringed dots are the outdoor part of the walk, where PM2.5 sat near 27 against about 3 indoors. The scatter of dots off the route is the hat warming up indoors, where the GPS drifts.' },
    { id: 'tropicana-stretch', n: 4, run: 'Tropicana', v: 'PM2.5', label: 'Tropicana: a stretch of coarser air', ring: true,
      win: [['2026-07-06T13:34:00', '2026-07-06T13:54:00']],
      note: 'The ringed stretch is twenty minutes of the walk, from 13:34 to 13:54. PM2.5 there ran about 1.6 times higher than on the rest of the walk, and the particles were coarser. Switch the reading to PM10 to see the coarse particles, or click dots to compare.' },
    { id: 'tropicana-roadside', n: 5, run: 'Tropicana', v: 'PM2.5', label: 'Tropicana: a spike while standing still', ring: true,
      win: [['2026-07-06T14:14:09', '2026-07-06T14:18:09']],
      note: 'Ringed: about 70 metres covered in four minutes. PM2.5 jumped from 17 to 160 in 20 seconds, then stayed between about 23 and 63 in repeated pulses. The data cannot say what the source was.' },
    { id: 'yatto-lane-road', n: 8, run: 'Yatto', v: 'PM2.5', label: 'Yatto: the lane versus the road end', ring: true,
      win: [['2026-06-26T16:28:20', '2026-06-26T16:37:10']],
      note: 'Positions here are reconstructed, and the two lines are the way out and the way back, drawn side by side. On the way out the lane read about 7 micrograms per cubic metre (green). The ringed stretch, 16:28:20 to 16:37:10, read about 13 (yellow), through the turnaround at the main road and part of the way back.' }
  ];

  var small = window.innerWidth < 700;
  var byTitle = {}, groups = [];
  layersList.forEach(function (g) {
    if (!g.getLayers) return;
    groups.push(g);
    g.getLayers().forEach(function (l) { byTitle[l.get('popuplayertitle')] = l; l.__run = g; });
  });
  function allLayers() { var a = []; groups.forEach(function (g) { g.getLayers().forEach(function (l) { a.push(l); }); }); return a; }

  // Slightly smaller dots with a thin white edge, and smaller photo stars, so overlapping points stay readable.
  var cache = {};
  function restyle(l, kind) {
    var base = l.getStyle();
    if (typeof base !== 'function') return;
    l.setStyle(function (f, r) {
      var s = base(f, r); if (!s) return s;
      return (Array.isArray(s) ? s : [s]).map(function (st) {
        var im = st.getImage && st.getImage(); if (!im) return st;
        var fill = im.getFill && im.getFill(); var key = kind + (fill ? fill.getColor() : '');
        if (!cache[key]) {
          cache[key] = new ol.style.Style({
            image: kind === 'photo'
              ? new ol.style.RegularShape({ radius: 8, radius2: 4, points: 5, fill: fill, stroke: new ol.style.Stroke({ color: '#222', width: 0.8 }) })
              : new ol.style.Circle({ radius: 3.4, fill: fill, stroke: new ol.style.Stroke({ color: 'rgba(70,70,70,0.75)', width: 0.6 }) })
          });
        }
        return cache[key];
      });
    });
  }
  allLayers().forEach(function (l) {
    var t = l.get('popuplayertitle') || '';
    if (/PhotoPath$|PhotoPoints$/.test(t)) restyle(l, 'photo');
    else if (/Raw/.test(t)) restyle(l, 'dot');
  });

  var state = { run: 'Mvan', v: 'PM2.5', photos: false, ex: null };

  function apply(fit) {
    ringLayer.getSource().clear();
    allLayers().forEach(function (l) {
      var t = l.get('popuplayertitle') || '';
      var on = false;
      if (t === state.run + 'Path') on = true;
      else if (t === state.run + 'Raw' + state.v) on = true;
      else if (state.photos && (t === state.run + 'PhotoPath' || t === state.run + 'PhotoPoints')) on = true;
      l.setVisible(on);
    });
    renderLegend(); renderWarn();
    try { layerSwitcher.renderPanel(); } catch (e) {}
    if (fit) fitRun();
  }
  function fitRun() {
    var p = byTitle[state.run + 'Path'] || byTitle[state.run + 'Raw' + state.v];
    var ext = p.getSource().getExtent();
    var pad = small ? [60, 20, 150, 20] : [50, 50, 50, 360];
    map.getView().fit(ext, { padding: pad, maxZoom: 18, duration: 500 });
  }
  var ringLayer = new ol.layer.Vector({ source: new ol.source.Vector(), zIndex: 1000, style: [
    new ol.style.Style({ stroke: new ol.style.Stroke({ color: 'rgba(255,255,255,0.95)', width: 7 }) }),
    new ol.style.Style({ stroke: new ol.style.Stroke({ color: '#111', width: 3 }) })
  ] });
  map.addLayer(ringLayer);
  function windowFeatures(ex) {
    var l = byTitle[ex.run + 'Raw' + ex.v], out = [];
    l.getSource().getFeatures().forEach(function (f) {
      var t = String(f.get('timestamp') || ''), g = f.getGeometry();
      if (!g) return;
      for (var i = 0; i < ex.win.length; i++) if (t >= ex.win[i][0] && t <= ex.win[i][1]) { out.push(f); return; }
    });
    return out;
  }
  function goWindow(ex) {
    ringLayer.getSource().clear();
    var fs = windowFeatures(ex);
    if (!fs.length) return fitRun();
    var ext = ol.extent.createEmpty();
    fs.forEach(function (f) { ol.extent.extend(ext, f.getGeometry().getExtent()); });
    var c = ol.extent.getCenter(ext), w = ol.extent.getWidth(ext), h = ol.extent.getHeight(ext);
    var r = Math.max(35, 0.5 * Math.sqrt(w * w + h * h) + 18);
    if (ex.ring) ringLayer.getSource().addFeature(new ol.Feature(new ol.geom.Circle(c, r)));
    var pad = small ? [90, 20, 150, 20] : [70, 50, 50, 360];
    map.getView().fit([c[0] - r * 1.5, c[1] - r * 1.5, c[0] + r * 1.5, c[1] + r * 1.5], { padding: pad, maxZoom: 19, duration: 600 });
  }

  function varInfo(v) { for (var i = 0; i < VARS.length; i++) if (VARS[i][0] === v) return VARS[i]; return VARS[0]; }
  function renderLegend() {
    var l = byTitle[state.run + 'Raw' + state.v], el = document.getElementById('hg-legend');
    if (!l) { el.style.display = 'none'; return; }
    var parts = String(l.get('title')).split(/<br\s*\/?>/i).map(function (s) { return s.trim(); }).filter(Boolean);
    var vi = varInfo(state.v), html = '<b>' + vi[1] + '</b>';
    parts.slice(1).forEach(function (p) { html += '<div class="hg-row">' + p + '</div>'; });
    if (vi[2]) html += '<div class="hg-cap">' + vi[2] + '</div>';
    el.innerHTML = html; el.style.display = '';
  }
  function renderWarn() {
    var r = RUNS.filter(function (x) { return x.id === state.run; })[0], w = document.getElementById('hg-warn');
    w.style.display = r.warn ? '' : 'none'; w.textContent = r.warn || '';
  }

  // ---- panel ----
  var panel = document.createElement('div'); panel.id = 'hg-panel';
  var h = '<div class="hg-head"><b>HATMOSPHERE map</b><a href="highlights/">← Highlights</a><a href="contents/">Contents</a><button type="button" id="hg-toggle" aria-label="Show or hide the guide"></button></div><div class="hg-body">';
  h += '<p>Each dot is one reading from the hat, taken every 10 seconds while I walked. Pick a walk and a reading, or jump to one of the highlights. Click a dot to see its numbers.</p>';
  h += '<label>Walk<select id="hg-run">' + RUNS.map(function (r) { return '<option value="' + r.id + '">' + r.label + '</option>'; }).join('') + '</select></label>';
  h += '<label>Reading<select id="hg-var">' + VARS.map(function (v) { return '<option value="' + v[0] + '">' + v[1] + '</option>'; }).join('') + '</select></label>';
  h += '<label class="hg-check" id="hg-photolabel"><input type="checkbox" id="hg-photos"> <span>Show the spots where the hat took a photo (stars)</span></label><div class="hg-photohint" id="hg-photohint" style="display:none">Tick the box above to see where photos were taken on this walk. The photos help show what was around the hat when the readings changed.</div>';
  h += '<div class="hg-warn" id="hg-warn" style="display:none"></div>';
  h += '<h4>Highlights on the map</h4>' + EXAMPLES.map(function (e) { return '<button type="button" class="hg-ex" data-id="' + e.id + '">' + e.label + '</button>'; }).join('');
  h += '<div class="hg-note" id="hg-note" style="display:none"></div></div>';
  panel.innerHTML = h; document.body.appendChild(panel);
  var legend = document.createElement('div'); legend.id = 'hg-legend'; document.body.appendChild(legend);
  var banner = document.createElement('div'); banner.id = 'hg-banner'; banner.style.display = 'none'; document.body.appendChild(banner);

  var $ = function (id) { return document.getElementById(id); };
  function setClosed(c) { panel.classList.toggle('hg-closed', c); $('hg-toggle').textContent = c ? 'Start here ▾' : 'Hide ▴'; }
  setClosed(small);
  $('hg-toggle').onclick = function () { setClosed(!panel.classList.contains('hg-closed')); };

  function sync() { $('hg-run').value = state.run; $('hg-var').value = state.v; $('hg-photos').checked = state.photos;
    Array.prototype.forEach.call(document.querySelectorAll('.hg-ex'), function (b) { b.classList.toggle('on', b.getAttribute('data-id') === state.ex); });
    var n = $('hg-note'), e = EXAMPLES.filter(function (x) { return x.id === state.ex; })[0];
    n.style.display = e ? '' : 'none'; n.textContent = e ? e.note : '';
    banner.style.display = e ? '' : 'none';
    $('hg-photolabel').classList.toggle('hg-hl', !!e); $('hg-photohint').style.display = e ? '' : 'none';
    if (e) { banner.innerHTML = '<span>Highlight ' + e.n + ' of 8: <b>' + e.label + '</b></span><a href="highlights/#h' + e.n + '">Chart and details</a><a href="highlights/">All highlights</a><button type="button" id="hg-bphoto">' + (state.photos ? 'Hide photo spots' : 'Show photo spots') + '</button>';
      $('hg-bphoto').onclick = function () { state.photos = !state.photos; sync(); apply(false); }; } }
  function setHash() { try { history.replaceState(null, '', '#' + (state.ex || ('run=' + state.run + '&v=' + encodeURIComponent(state.v)))); } catch (e) {} }

  $('hg-run').onchange = function () { state.run = this.value; state.ex = null; sync(); apply(true); setHash(); };
  $('hg-var').onchange = function () { state.v = this.value; state.ex = null; sync(); apply(false); setHash(); };
  $('hg-photos').onchange = function () { state.photos = this.checked; apply(false); };
  Array.prototype.forEach.call(document.querySelectorAll('.hg-ex'), function (b) {
    b.onclick = function () { openExample(b.getAttribute('data-id')); if (small) setClosed(false); };
  });
  function openExample(id) {
    var e = EXAMPLES.filter(function (x) { return x.id === id; })[0]; if (!e) return false;
    state.run = e.run; state.v = e.v; state.ex = id; state.photos = false; sync(); apply(false);
    if (e.win) goWindow(e); else fitRun();
    setHash(); return true;
  }
  function fromHash() {
    var hsh = decodeURIComponent((location.hash || '').replace(/^#/, ''));
    if (openExample(hsh)) return true;
    var m = /run=([^&]+)&v=(.+)$/.exec(hsh);
    if (m && RUNS.some(function (r) { return r.id === m[1]; }) && VARS.some(function (v) { return v[0] === m[2]; })) {
      state.run = m[1]; state.v = m[2]; state.ex = null; sync(); apply(true); return true;
    }
    return false;
  }
  window.addEventListener('hashchange', fromHash);
  sync(); apply(false);
  try { layerSwitcher.hidePanel(); } catch (e) {}
  if (!fromHash()) fitRun();
})();
