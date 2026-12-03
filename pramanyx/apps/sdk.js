/* Pramanyx — the SDK every custom app's frame is given (Arc CA, CA-2). A page never imports it: the host injects it
 * before the page's own scripts, and it is the page's only way to data.
 *
 * Every call goes to the host by postMessage and is answered by the platform as the person reading the page, through
 * the doors a person's own query goes through (row policies, masked properties, the guards). A page writes no SQL.
 *
 *   const orders = Pramanyx.query('orders', { object_type: 'Order', measures: [{ agg: 'count', name: 'orders' }],
 *                                             by: ['status'] });
 *   orders.on(r => draw(r.records));          // every answer, on load and after each filter
 *   orders.run();
 *
 *   Pramanyx.metric('gmv', { metric: 'gmv', grain: 'month' })      a governed metric, by its name
 *   Pramanyx.rows('lines', { entity: 'Order', columns: [...], limit: 50 })   the objects behind a figure
 *   Pramanyx.values('Order.status')                                a property's values, for a filter's choices
 *   Pramanyx.catalog()                                             what there is to ask for
 *   Pramanyx.link(byStatus, [trend, table], 'status')              a click on byStatus filters the others
 *   Pramanyx.select(byStatus, ['Shipped'])                         that click; [] clears it
 *
 * A result is { columns, rows, records, sql, … }: `records` are the rows as objects keyed by column name. Figures are
 * the database's values as given; a page formats them, it never recomputes a governed figure.
 */
(function () {
  'use strict';
  if (window.Pramanyx) return;
  var host = window.parent;
  var pending = {};
  var seq = 0;
  var queries = {};
  var links = [];
  // Arc CA, one canvas — the filters a reader chose on the canvas this app is placed on (a table, a column, values)
  var canvasFocus = [];
  window.addEventListener('message', function (event) {
    var m = event.data;
    if (!m || m.type !== 'pramanyx:focus') return;
    var next = Array.isArray(m.focus) ? m.focus : [];
    if (JSON.stringify(next) === JSON.stringify(canvasFocus)) return;
    canvasFocus = JSON.parse(JSON.stringify(next));
    Object.keys(queries).forEach(function (name) { queries[name].run().catch(function () {}); });
  });

  function PramanyxError(message, op, name) {
    var e = new Error(message);
    e.name = 'PramanyxError';
    e.op = op;
    e.query = name || '';
    return e;
  }

  function post(message) {
    try { host.postMessage(message, '*'); } catch (_) { /* no host: nothing to tell */ }
  }

  function call(op, args) {
    var id = ++seq;
    return new Promise(function (resolve, reject) {
      pending[id] = { resolve: resolve, reject: reject, op: op };
      post({ type: 'pramanyx:call', id: id, op: op, args: args || {} });
    });
  }

  window.addEventListener('message', function (event) {
    var m = event.data;
    if (!m || m.type !== 'pramanyx:result' || !pending[m.id]) return;
    var p = pending[m.id];
    delete pending[m.id];
    if (m.ok) p.resolve(m.result);
    else p.reject(PramanyxError(m.error || 'the call failed', p.op));
  });

  function withRecords(result) {
    var r = result || {};
    var cols = r.columns || [];
    r.records = (r.rows || []).map(function (row) {
      var o = {};
      for (var i = 0; i < cols.length; i++) o[cols[i]] = row[i];
      return o;
    });
    return r;
  }

  function copy(o) { return JSON.parse(JSON.stringify(o || {})); }
  // A query's kept edit is what a person changed of it, laid over the page's own arguments: what the page reckons as it
  // runs (a period from today, a week a reader chose) stays the page's; only what was changed by hand is replaced.
  function over(own, patch) { return Object.assign(copy(own), copy(patch || {})); }

  // ── Edits (the user, 2026-12-02: "each and every component is editable just like a visualisation is") ───────────────
  // What a person changed in Edit without the model is kept beside the page, in <script id="pramanyx-edits"
  // type="application/json"> — never in the page's own code: a query's arguments by its name, a part drawn by the
  // platform's own chart (its query, and the one chart editor's setup and settings), a setting's value, a part added to a
  // board. The page as the model wrote it stays as it was; these are laid over it, here, the same way in the app, in its
  // test, and in the editor's preview.
  var edits = null;
  function editsNow() {
    if (edits) return edits;
    var el = document.getElementById('pramanyx-edits');
    try { edits = el ? JSON.parse(el.textContent || '{}') : {}; }
    catch (err) {
      edits = {};
      post({ type: 'pramanyx:error', message: 'the kept edits could not be read: ' + err.message });
    }
    ['queries', 'charts', 'settings'].forEach(function (k) { if (!edits[k] || typeof edits[k] !== 'object') edits[k] = {}; });
    if (!Array.isArray(edits.added)) edits.added = [];
    return edits;
  }

  // A page that uses the platform wrongly is told — and so are its test and Inspect, even when the page catches the
  // error and prints it (2026-12-02: Cohort Retention made a query of the same name per chunk, caught the refusal, wrote
  // it in its blocks, and passed: a block with an error in it had "drawn something").
  function misused(message, op, name) {
    post({ type: 'pramanyx:error', message: message, query: name || '' });
    return PramanyxError(message, op, name);
  }

  function named(name, op, args) {
    if (!name || typeof name !== 'string') throw misused('a query needs a name of its own', op);
    if (queries[name]) throw misused('a query named "' + name + '" already exists on this page: make each query once, '
                                     + 'and run it again with other arguments (q.run({filters}))', op, name);
    var keptArgs = editsNow().queries[name];
    var q = { name: name, op: op, args: over(args, keptArgs), own: copy(args), edited: !!keptArgs, focus: {},
              status: 'idle', result: null, error: null };
    var listeners = [];
    var failures = [];
    var run = 0;
    var latest = null;
    q.on = function (fn, onError) {
      if (typeof fn === 'function') listeners.push(fn);
      if (typeof onError === 'function') failures.push(onError);
      return q;
    };
    q.asked = function () {
      var asked = copy(q.args);
      var extra = [];
      Object.keys(q.focus).forEach(function (k) { extra = extra.concat(q.focus[k]); });
      if (extra.length) asked.filters = (asked.filters || []).concat(extra);
      // the filters of the canvas the app is placed on, followed by the platform into what each call reads
      if (canvasFocus.length && op !== 'values') asked.focus = copy(canvasFocus);
      return asked;
    };
    q.run = function (over) {
      if (over) q.args = Object.assign(copy(q.args), copy(over));
      var mine = ++run;
      var asked = q.asked();
      var started = Date.now();
      q.status = 'running';
      post({ type: 'pramanyx:query', name: name, op: op, args: asked, status: 'running' });
      // A run answers whoever awaits it with ITS OWN answer, for what it asked — never with nothing (2026-12-02: a page
      // awaiting its first run got null when the frame asked again on learning the canvas's look) and never with another
      // run's (a page reading cohorts in parts, one query run at once with other arguments, got the last part every time).
      // Only the query's own state and its listeners follow the newest run.
      latest = call(op, asked).then(function (result) {
        if (mine !== run) return withRecords(result);
        q.status = 'done';
        q.error = null;
        q.result = withRecords(result);
        post({ type: 'pramanyx:query', name: name, op: op, args: asked, status: 'done', ms: Date.now() - started,
               rows: (result.rows || []).length, columns: result.columns || [], sql: result.sql || '',
               governed: !!result.governed, truncated: !!result.truncated, own: q.own, edited: q.edited,
               unfollowed: result.unfollowed || [] });
        listeners.forEach(function (fn) { fn(q.result, q); });
        redrawFor(name);
        return q.result;
      }, function (err) {
        if (mine !== run) throw err;
        q.status = 'failed';
        q.error = err;
        post({ type: 'pramanyx:query', name: name, op: op, args: asked, status: 'failed', ms: Date.now() - started,
               error: err.message });
        if (failures.length) failures.forEach(function (fn) { fn(err, q); });
        else throw err;
      });
      return latest;
    };
    q.where = function (filters) {
      q.args.filters = copy(filters || []);
      return q.run();
    };
    queries[name] = q;
    post({ type: 'pramanyx:query', name: name, op: op, args: q.args, status: 'idle', own: q.own, edited: q.edited });
    return q;
  }

  function select(from, values, path) {
    var pathFor = path;
    var targets = [];
    links.forEach(function (l) {
      if (l.from === from) { targets = targets.concat(l.to); pathFor = pathFor || l.path; }
    });
    if (!pathFor) throw PramanyxError('select needs a path, or a link from "' + from.name + '"', from.op, from.name);
    var chosen = (values || []).filter(function (v) { return v !== undefined; });
    var condition = chosen.length ? [{ path: pathFor, op: 'in', values: chosen }] : [];
    post({ type: 'pramanyx:select', from: from.name, path: pathFor, values: chosen });
    return Promise.all(targets.map(function (t) {
      if (condition.length) t.focus[from.name] = condition;
      else delete t.focus[from.name];
      return t.run();
    }));
  }

  window.addEventListener('error', function (event) {
    post({ type: 'pramanyx:error', message: String((event && event.message) || 'error'),
           source: String((event && event.filename) || ''), line: (event && event.lineno) || 0 });
  });
  window.addEventListener('unhandledrejection', function (event) {
    var r = event && event.reason;
    post({ type: 'pramanyx:error', message: String((r && r.message) || r || 'a promise was rejected'),
           query: (r && r.query) || '' });
  });

  function structure() {
    return Array.prototype.map.call(document.querySelectorAll('[data-pramanyx-block],[data-pramanyx-container]'),
      function (el) {
        var r = el.getBoundingClientRect();
        var parent = el.parentElement && el.parentElement.closest('[data-pramanyx-block],[data-pramanyx-container]');
        return {
          id: el.getAttribute('data-pramanyx-block') || el.getAttribute('data-pramanyx-container'),
          kind: el.hasAttribute('data-pramanyx-block') ? 'block' : 'container',
          label: el.getAttribute('data-pramanyx-label') || '',
          queries: (el.getAttribute('data-pramanyx-query') || '').split(/\s+/).filter(Boolean),
          parent: parent ? (parent.getAttribute('data-pramanyx-block') || parent.getAttribute('data-pramanyx-container')) : '',
          width: Math.round(r.width), height: Math.round(r.height),
          drawn: (el.innerText || '').trim().length > 0 || !!el.querySelector('canvas,svg,img,table,input,select,button'),
          chart: chartOf[el.getAttribute('data-pramanyx-block') || el.getAttribute('data-pramanyx-container')] || null,
          platform: !!editsNow().charts[el.getAttribute('data-pramanyx-block') || el.getAttribute('data-pramanyx-container')],
          added: el.hasAttribute('data-pramanyx-added')
        };
      });
  }


  // ── the house (Arc CA, 2026-12-02 — the user: "Our team design styles, font selections font sizes are not followed";
  //    "The chart style is also not Vega Light, which we have everywhere else") ──────────────────────────────────────
  // The page is given the platform's fonts, its tokens (live values sent by the host, re-sent when the theme flips) and a
  // few classes on the type scale. Charts are drawn with the platform's own Vega-Lite theme. Composition stays the page's.
  var HOUSE_CSS = [
    ':root{--bg-0:#111113;--bg-1:#18191b;--bg-2:#1d1e21;--bg-3:#232428;--bg-4:#2b2d31;--t1:#ededef;--t2:#b0b4ba;--t3:#7c7f86;',
    '--t4:#5c5f66;--card-edge:#2e3035;--accent:#8e7cf0;--accent-text:#b9adff;--good:#3dd68c;--bad:#ff6369;--warn:#ffb224;',
    '--r1:3px;--r2:4px;--r3:8px;--font-sans:"Source Sans 3",system-ui,sans-serif;--font-mono:"JetBrains Mono",ui-monospace,monospace;',
    'color-scheme:dark}',
    'html,body{margin:0;background:var(--bg-0);color:var(--t1);font-family:var(--font-sans);font-size:13px;line-height:1.45}',
    'h1{font-size:22px;font-weight:600;margin:0}h2{font-size:18px;font-weight:600;margin:0}h3{font-size:14px;font-weight:600;margin:0}',
    '.px-card{background:var(--bg-2);border:1px solid var(--card-edge);border-radius:var(--r3);padding:14px 16px;min-width:0}',
    '.px-label{font-size:12px;color:var(--t2)}.px-meta{font-size:11px;color:var(--t3)}.px-lead{font-size:14px;color:var(--t2)}',
    '.px-figure{font-family:var(--font-mono);font-variant-numeric:tabular-nums;font-size:22px;font-weight:500}',
    '.px-num{font-family:var(--font-mono);font-variant-numeric:tabular-nums}.px-good{color:var(--good)}.px-bad{color:var(--bad)}',
    // the page's own controls and tables wear the house; the platform's table (`.pmx-web`) wears the app's own, untouched
    ':where(button,select,input):not(.pmx-web *){font:inherit;font-size:12px;color:var(--t1);background:var(--bg-3);',
    'border:1px solid var(--card-edge);border-radius:var(--r2);padding:5px 10px}:where(button):not(.pmx-web *){cursor:pointer}',
    // a chosen control is a faint accent tint with the strong text colour: whatever colour a page gives its text, it stays
    // readable (a solid accent fill hid every label a page coloured with the accent, 2026-12-02)
    ':where(button[aria-pressed="true"],button.on):not(.pmx-web *){background:color-mix(in srgb,var(--accent) 22%,transparent);',
    'border-color:var(--accent);color:var(--t1)}:where(table):not(.pmx-web *){border-collapse:collapse;width:100%}',
    ':where(th):not(.pmx-web *){font-weight:500;color:var(--t2);font-size:12px;text-align:left}',
    ':where(td,th):not(.pmx-web *){padding:6px 8px;border-bottom:1px solid var(--card-edge)}'
  ].join('');
  var vegaConfig = null;
  // Before the host's own theme arrives a chart is still drawn in the house — no background of its own, words and lines
  // in the frame's tokens — never Vega's white page (2026-12-02: a page that wrote its axes in the house's light ink
  // failed its test, light on white, because the test's frame — and the product's first paint — had no theme yet).
  function houseVega() {
    if (vegaConfig) return vegaConfig;
    var root = getComputedStyle(document.documentElement);
    var t = function (n) { return root.getPropertyValue(n).trim(); };
    var ink = t('--t2'), line = t('--card-edge');
    return { background: null, view: { stroke: null },
             axis: { labelColor: ink, titleColor: ink, gridColor: line, domainColor: line, tickColor: line },
             legend: { labelColor: ink, titleColor: ink }, header: { labelColor: ink, titleColor: ink },
             title: { color: t('--t1'), subtitleColor: ink }, text: { color: t('--t1') },
             range: { category: ['#8e7cf0', '#3dd68c', '#ffb224', '#ff6369', '#4cc3ff', '#f76b15'] } };
  }
  var charts = [];
  var houseNow = null;          // the app's light or dark and the person's look, as the host last said them

  // ── The platform's own result table (`PramanyxWeb`, bundled from the web app's `SqlResultTable` with its stylesheet;
  //    the host gives it to a frame whose page draws one). Without it a table is drawn plainly and the host is asked for it.
  // The unit an answer carries (a metric's: "$", "ratio") for the columns a part shows, so its figure or chart is written
  // in money or as a share as the platform writes that metric everywhere.
  function unitsOf(result, shown) {
    var unit = result && result.unit;
    if (!unit) return null;
    var out = {};
    ((shown && shown.series) || []).forEach(function (s) { if (s && s.column) out[s.column] = unit; });
    return out;
  }

  function tableInto(holder, columns, rows, name, units, signals) {
    if (window.PramanyxWeb) {
      if (houseNow && !holder.hasAttribute('data-pramanyx-worn')) {
        window.PramanyxWeb.wear(houseNow);
        holder.setAttribute('data-pramanyx-worn', '');
      }
      window.PramanyxWeb.draw(holder, { columns: columns, rows: rows, name: name || 'table', units: units || null,
                                          signals: signals || null });
      return;
    }
    post({ type: 'pramanyx:needs-web' });
    holder.innerHTML = '<div style="overflow:auto;max-height:420px"><table><thead><tr>' +
      columns.map(function (c) { return '<th>' + esc(c) + '</th>'; }).join('') + '</tr></thead><tbody>' +
      rows.map(function (r) {
        return '<tr>' + r.map(function (v) { return '<td' + (typeof v === 'number' ? ' class="px-num"' : '') + '>' + esc(v) + '</td>'; }).join('') + '</tr>';
      }).join('') + '</tbody></table></div>';
  }
  // the platform's own figure (`PramanyxWeb.figure`): the value, its label, its change on the period before
  function figureInto(holder, shaped, label) {
    if (window.PramanyxWeb) {
      if (houseNow && !holder.hasAttribute('data-pramanyx-worn')) {
        window.PramanyxWeb.wear(houseNow);
        holder.setAttribute('data-pramanyx-worn', '');
      }
      window.PramanyxWeb.figure(holder, { shaped: shaped, label: label || shaped.label });
      return;
    }
    post({ type: 'pramanyx:needs-web' });
    holder.textContent = shaped.value === null || shaped.value === undefined ? '—' : String(shaped.value);
  }
  function tableOut(holder) {
    if (window.PramanyxWeb && holder) window.PramanyxWeb.drop(holder);
  }

  // Pramanyx.figure(el, query, {label, measure, units}) — one number as the platform's own figure: a series over time read
  // at its latest period with its change on the period before; or {value, prior, format} a page worked out itself.
  function figure(el, query, opts) {
    if (!el || !query) throw PramanyxError('figure needs an element, and a query or {value}', 'figure');
    opts = opts || {};
    var owner = partOf(el);
    if (!query.on) {
      var given = query;
      var mine = { update: function (next) {
        given = next || given;
        if (platformDrawn(el)) return;
        figureInto(el, { as: 'figure', value: given.value, label: opts.label || '', said: [], format: given.format,
                         prior: given.prior || null }, opts.label);
      } };
      mine.update(given);
      return mine;
    }
    if (owner) chartOf[partIdOf(owner)] = { query: query.name, select: '', mark: 'figure' };
    function drawn(r) {
      if (platformDrawn(el) || !window.PramanyxCharts) return;
      var cols = (r && r.columns) || [];
      var measure = opts.measure || cols.filter(function (c) { return c !== 'period'; }).slice(-1)[0] || '';
      var shown = { as: 'figure', summed: false, x: '', bucket: '', series: [{ column: measure, agg: 'sum' }], split: '',
                    top: 5, segments: 'stacked', running: false, labels: false, columns: [], sort: '', descending: true,
                    label: opts.label || '' };
      var out = window.PramanyxCharts.drawPart(cols, (r && r.rows) || [], shown, {}, colours(), null, opts.units || unitsOf(r, shown));
      figureInto(el, out.shaped, opts.label);
    }
    query.on(drawn);
    if (query.result) drawn(query.result);
    return { draw: function () { if (query.result) drawn(query.result); } };
  }

  // Pramanyx.table(el, query, {name}) — the query's rows as the platform's own result table: sort and ▾ on a head, the
  // hovered row lit, Σ Totals, Copy and CSV — the table every surface of the platform draws a result with.
  function table(el, query, opts) {
    if (!el || !query) throw PramanyxError('table needs an element, and a query or {columns, rows}', 'table');
    opts = opts || {};
    // rows the page shaped itself — a figure it derived beside the platform's — drawn by the same table; `update` again
    if (!query.on && Array.isArray(query.columns) && Array.isArray(query.rows)) {
      var given = query;
      var own = { update: function (next) { given = next || given; if (!platformDrawn(el)) tableInto(el, given.columns, given.rows, opts.name, opts.units, opts.signals); } };
      own.update(given);
      return own;
    }
    var owner = partOf(el);
    if (owner) chartOf[partIdOf(owner)] = { query: query.name, select: '', mark: 'table' };
    function drawn(r) {
      if (platformDrawn(el)) return;
      tableInto(el, (r && r.columns) || [], (r && r.rows) || [], opts.name || query.name, opts.units, opts.signals);
    }
    query.on(drawn);
    if (query.result) drawn(query.result);
    return { draw: function () { if (query.result) drawn(query.result); } };
  }

  function addHead(tag, attrs, text) {
    var el = document.createElement(tag);
    Object.keys(attrs).forEach(function (k) { el.setAttribute(k, attrs[k]); });
    if (text) el.textContent = text;
    (document.head || document.documentElement).appendChild(el);
    return el;
  }
  addHead('link', { rel: 'stylesheet', href: 'https://fonts.googleapis.com/css2?family=Source+Sans+3:wght@400;500;600&family=JetBrains+Mono:wght@400;500&display=swap' });
  var houseStyle = addHead('style', { id: 'pramanyx-house' }, HOUSE_CSS);
  // the page's own styles come after the house's, so it composes on top of them
  if (document.head && document.head.firstChild !== houseStyle) document.head.insertBefore(houseStyle, document.head.firstChild);

  window.addEventListener('message', function (event) {
    var m = event.data;
    if (!m || m.type !== 'pramanyx:house') return;
    var vars = m.vars || {};
    Object.keys(vars).forEach(function (k) { if (/^--[a-z0-9-]+$/.test(k)) document.documentElement.style.setProperty(k, vars[k]); });
    if (m.mode) document.documentElement.style.colorScheme = m.mode;
    if (m.colours) houseColours = m.colours;
    if (window.PramanyxWeb) window.PramanyxWeb.wear({ mode: m.mode, look: m.look || null });
    houseNow = { mode: m.mode, look: m.look || null };
    if (m.vega) {
      vegaConfig = m.vega;
      charts.forEach(function (c) { c.draw(); });
      Object.keys(editsNow().charts).forEach(drawPlatformPart);
    }
  });

  var vegaLoading = null;
  function loadVega() {
    if (window.vega && window.vegaLite) return Promise.resolve();
    if (vegaLoading) return vegaLoading;
    function script(src) {
      return new Promise(function (resolve, reject) {
        var el = document.createElement('script');
        el.src = src; el.onload = resolve; el.onerror = function () { reject(new Error('could not load ' + src)); };
        document.head.appendChild(el);
      });
    }
    vegaLoading = script('https://cdn.jsdelivr.net/npm/vega@6.4.0/build/vega.min.js')
      .then(function () { return script('https://cdn.jsdelivr.net/npm/vega-lite@6.5.0/build/vega-lite.min.js'); });
    return vegaLoading;
  }

  // Pramanyx.chart(el, query, spec, {select: 'field'}) — the query's records drawn by a Vega-Lite spec (no data of its own:
  // the records are its data), in the platform's theme. With `select`, a click on a mark filters the page by that field
  // (the query must be linked: Pramanyx.link(query, [...others], path)); the chosen marks stay lit, the rest dim.
  function chart(el, query, spec, opts) {
    if (!el || !query || !spec) throw PramanyxError('chart needs an element, a query and a Vega-Lite spec', 'chart');
    opts = opts || {};
    var chosen = [];
    var view = null;
    var records = null;
    var owner = partOf(el);
    var mark = spec && (typeof spec.mark === 'string' ? spec.mark : spec.mark && spec.mark.type);
    if (owner) chartOf[partIdOf(owner)] = { query: query.name, select: opts.select || '', mark: mark || '' };
    if (owner && opts.select) clickField[partIdOf(owner)] = { query: query.name, field: opts.select };
    var c = {
      draw: function () {
        if (!records || platformDrawn(el)) return;
        loadVega().then(function () {
          var vl = JSON.parse(JSON.stringify(spec));
          vl.data = { values: records };
          if (!vl.width) vl.width = 'container';
          if (!vl.height) vl.height = Math.max(160, (el.clientHeight || 240) - 8);
          vl.autosize = vl.autosize || { type: 'fit', contains: 'padding' };
          if (opts.select && chosen.length && vl.encoding) {
            vl.encoding.opacity = { condition: { test: 'indexof(' + JSON.stringify(chosen) + ', datum[' + JSON.stringify(opts.select) + ']) >= 0', value: 1 }, value: 0.3 };
          }
          var compiled = window.vegaLite.compile(vl, { config: houseVega() }).spec;
          if (view) view.finalize();
          view = new window.vega.View(window.vega.parse(compiled), { renderer: 'svg', container: el, hover: true });
          if (opts.select) {
            view.addEventListener('click', function (_e, item) {
              var d = item && item.datum;
              if (!d || d[opts.select] === undefined) return;
              var v = d[opts.select];
              chosen = chosen.indexOf(v) >= 0 ? chosen.filter(function (x) { return x !== v; }) : chosen.concat([v]);
              select(query, chosen);
              c.draw();
            });
          }
          return view.runAsync();
        }).catch(function (err) {
          el.textContent = 'The chart could not be drawn: ' + err.message;
          post({ type: 'pramanyx:error', message: 'chart: ' + err.message, query: query.name });
        });
      }
    };
    query.on(function (r) { records = r.records; c.draw(); });
    if (query.result) { records = query.result.records; c.draw(); }
    charts.push(c);
    return c;
  }

  // ── Parts drawn by the platform (Edit): a part set up in the one chart editor is drawn as an answer's chart and a
  //    dashboard card are — its query's rows shaped and drawn by the platform's own code (`PramanyxCharts`, bundled from
  //    the web app), in its theme. The page's own drawing of that part stands aside, still running, never removed: its
  //    code keeps writing to elements that are only hidden, so nothing it does breaks.
  var clickField = {};          // part id → the field a click on the page's own chart chose by, and its query
  var chartOf = {};             // part id → the page's own Pramanyx.chart in it: its query, and what a click chooses by
  var drawnParts = {};          // part id → { chosen, view }
  var watching = {};            // query names whose rows the host's editor reads
  function partOf(el) { return el && el.closest ? el.closest('[data-pramanyx-block],[data-pramanyx-container]') : null; }
  function partIdOf(el) { return el.getAttribute('data-pramanyx-block') || el.getAttribute('data-pramanyx-container') || ''; }
  function partEl(id) {
    var esc = String(id).replace(/["\\]/g, '\\$&');
    return document.querySelector('[data-pramanyx-block="' + esc + '"],[data-pramanyx-container="' + esc + '"]');
  }
  function platformDrawn(el) {
    var p = partOf(el);
    return !!(p && editsNow().charts[partIdOf(p)]);
  }
  function esc(v) {
    return String(v === null || v === undefined ? '' : v).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }
  function colours() {
    var range = (vegaConfig && vegaConfig.range && vegaConfig.range.category) || ['#8e7cf0', '#3dd68c', '#ffb224', '#ff6369', '#4cc3ff', '#f76b15'];
    return { palette: range, other: houseColours.other || '#5c5f66' };
  }
  var houseColours = {};
  function standAside(part, drawn, headings) {
    Array.prototype.forEach.call(part.children, function (child) {
      if (child === drawn || (!headings && /^H[1-6]$/.test(child.tagName))) return;
      if (!child.hasAttribute('data-pramanyx-aside')) {
        child.setAttribute('data-pramanyx-aside', child.style.display || '');
        child.style.display = 'none';
      }
    });
  }
  function headingOf(part, own) {
    var hd = part.querySelector(':scope > h1, :scope > h2, :scope > h3, :scope > h4');
    return (hd && hd.textContent.trim()) || (own ? '' : part.getAttribute('data-pramanyx-label') || '');
  }
  function comeBackHeadings(part) {
    Array.prototype.forEach.call(part.querySelectorAll(':scope > [data-pramanyx-aside]'), function (child) {
      if (!/^H[1-6]$/.test(child.tagName)) return;
      child.style.display = child.getAttribute('data-pramanyx-aside');
      child.removeAttribute('data-pramanyx-aside');
    });
  }
  function comeBack(part) {
    var heldFigure = part.querySelector(':scope > [data-pramanyx-drawn] > [data-pramanyx-figure]');
    if (heldFigure) tableOut(heldFigure);
    var heldTable = part.querySelector(':scope > [data-pramanyx-drawn] > [data-pramanyx-table]');
    if (heldTable) tableOut(heldTable);
    Array.prototype.forEach.call(part.querySelectorAll(':scope > [data-pramanyx-aside]'), function (child) {
      child.style.display = child.getAttribute('data-pramanyx-aside');
      child.removeAttribute('data-pramanyx-aside');
    });
    var drawn = part.querySelector(':scope > [data-pramanyx-drawn]');
    if (drawn) drawn.remove();
  }
  function drawPlatformPart(id) {
    var setup = editsNow().charts[id];
    var part = partEl(id);
    if (!setup || !part) return;
    var q = queries[setup.query];
    var drawn = part.querySelector(':scope > [data-pramanyx-drawn]');
    if (!drawn) {
      drawn = document.createElement('div');
      drawn.setAttribute('data-pramanyx-drawn', '');
      drawn.style.minHeight = '120px';
      part.appendChild(drawn);
    }
    standAside(part, drawn);
    if (!q) { drawn.textContent = 'This part reads the query "' + setup.query + '", which the page does not ask.'; return; }
    if (!q.result) { drawn.innerHTML = '<div class="px-meta">Loading…</div>'; return; }
    if (!window.PramanyxCharts) { drawn.textContent = 'The platform\'s charts did not load.'; return; }
    var state = drawnParts[id] || (drawnParts[id] = { chosen: [], view: null });
    var click = clickField[id];
    var clicks = !!(click && click.query === setup.query && setup.shown && setup.shown.x === click.field);
    var out;
    try {
      out = window.PramanyxCharts.drawPart(q.result.columns || [], q.result.rows || [], setup.shown, setup.viz || {},
                                           colours(), clicks && state.chosen.length ? state.chosen : null, unitsOf(q.result, setup.shown));
    } catch (err) {
      drawn.textContent = 'This part could not be drawn as set up: ' + err.message;
      post({ type: 'pramanyx:error', message: 'part ' + id + ': ' + err.message, query: setup.query });
      return;
    }
    var said = (out.said || []).length ? '<div class="px-meta" data-pramanyx-said>' + esc(out.said.join(' ')) + '</div>' : '';
    if (state.view) { state.view.finalize(); state.view = null; }
    var held = drawn.querySelector(':scope > [data-pramanyx-table]');
    if (out.as === 'figure') {
      var fig = drawn.querySelector(':scope > [data-pramanyx-figure]');
      if (!fig) {
        if (held) tableOut(held);
        drawn.innerHTML = '';
        fig = document.createElement('div');
        fig.setAttribute('data-pramanyx-figure', '');
        drawn.appendChild(fig);
      }
      // the platform's figure says its own label: the part's heading stands aside with the rest of the page's drawing
      standAside(part, drawn, true);
      // its name: as set in Edit, the part's own heading, the measure's own name (the answer's label), the part's label
      figureInto(fig, out.shaped, (setup.shown && setup.shown.label) || headingOf(part, true) || q.result.label
                                  || part.getAttribute('data-pramanyx-label') || '');
      return;
    }
    var heldFig = drawn.querySelector(':scope > [data-pramanyx-figure]');
    if (heldFig) { tableOut(heldFig); heldFig.remove(); comeBackHeadings(part); }
    if (out.as === 'table') {
      if (!held) {
        tableOut(null);
        drawn.innerHTML = '';
        held = document.createElement('div');
        held.setAttribute('data-pramanyx-table', '');
        drawn.appendChild(held);
      }
      Array.prototype.forEach.call(drawn.querySelectorAll(':scope > [data-pramanyx-said]'), function (x) { x.remove(); });
      tableInto(held, out.columns, out.rows, setup.query, null, (setup.viz || {}).signals);
      if (said) drawn.insertAdjacentHTML('beforeend', said);
      return;
    }
    if (held) tableOut(held);
    drawn.innerHTML = '<div data-pramanyx-chart style="width:100%;height:240px"></div>' + said;
    var holder = drawn.firstChild;
    loadVega().then(function () {
      var vl = JSON.parse(JSON.stringify(out.spec));
      if (!vl.width) vl.width = 'container';
      vl.height = vl.height || 220;
      vl.autosize = vl.autosize || { type: 'fit', contains: 'padding' };
      var compiled = window.vegaLite.compile(vl, { config: houseVega() }).spec;
      var view = new window.vega.View(window.vega.parse(compiled), { renderer: 'svg', container: holder, hover: true });
      state.view = view;
      if (clicks) {
        view.addEventListener('click', function (_e, item) {
          var d = item && item.datum;
          var v = d && (d.xr !== undefined ? d.xr : d.x);
          if (v === undefined) return;
          state.chosen = state.chosen.indexOf(v) >= 0 ? state.chosen.filter(function (x) { return x !== v; }) : state.chosen.concat([v]);
          try { select(q, state.chosen); }
          catch (err) { post({ type: 'pramanyx:error', message: 'part ' + id + ': ' + err.message, query: setup.query }); }
          drawPlatformPart(id);
        });
      }
      return view.runAsync();
    }).catch(function (err) {
      holder.textContent = 'The chart could not be drawn: ' + err.message;
      post({ type: 'pramanyx:error', message: 'part ' + id + ': ' + err.message, query: setup.query });
    });
  }
  function redrawFor(name) {
    var e = editsNow();
    Object.keys(e.charts).forEach(function (id) { if (e.charts[id] && e.charts[id].query === name) drawPlatformPart(id); });
    if (watching[name]) sendRecords(name);
  }
  function sendRecords(name) {
    var q = queries[name];
    if (!q) { post({ type: 'pramanyx:records', name: name, missing: true }); return; }
    var r = q.result || {};
    post({ type: 'pramanyx:records', name: name, op: q.op, args: q.args, own: q.own, status: q.status,
           columns: r.columns || [], rows: (r.rows || []).slice(0, 2000), error: q.error ? q.error.message : '' });
  }

  // ── Settings (Pramanyx.setting): a number or a choice the page's own drawing reads — a top N, a threshold — said with
  //    the part it belongs to, so Edit offers it beside that part and a person changes it without the model.
  var settings = {};
  function setting(name, fallback, meta) {
    if (!name || typeof name !== 'string') throw PramanyxError('a setting needs a name of its own', 'setting');
    meta = meta || {};
    var kept = editsNow().settings[name];
    var value = kept === undefined ? fallback : kept;
    if (typeof fallback === 'number' && typeof value !== 'number') value = Number(value);
    if (typeof value === 'number' && !isFinite(value)) value = fallback;
    settings[name] = { name: name, value: value, fallback: fallback, part: meta.part || '', label: meta.label || name,
                       min: meta.min, max: meta.max, step: meta.step, options: meta.options || null, unit: meta.unit || '' };
    post({ type: 'pramanyx:setting', setting: settings[name] });
    return value;
  }

  // ── Parts added in Edit: a figure, a chart or a table on a board, reading a query of its own, drawn by the platform.
  function addParts() {
    editsNow().added.forEach(function (a) {
      if (!a || !a.id || partEl(a.id) || !a.query || !a.query.name) return;
      var into = (a.into && partEl(a.into)) || document.querySelector('main') || document.body;
      var el = document.createElement('div');
      el.className = 'px-card';
      el.setAttribute('data-pramanyx-block', a.id);
      el.setAttribute('data-pramanyx-label', a.label || a.id);
      el.setAttribute('data-pramanyx-query', a.query.name);
      el.setAttribute('data-pramanyx-added', '');
      if (a.label) { var h = document.createElement('h3'); h.textContent = a.label; el.appendChild(h); }
      into.appendChild(el);
      if (!queries[a.query.name]) {
        try { named(a.query.name, a.query.op || 'query', a.query.args || {}).run().catch(function () {}); }
        catch (err) { post({ type: 'pramanyx:error', message: 'added part ' + a.id + ': ' + err.message }); }
      }
      if (!editsNow().charts[a.id]) editsNow().charts[a.id] = { query: a.query.name, shown: a.shown, viz: a.viz || {} };
      drawPlatformPart(a.id);
    });
  }

  // ── What the host's Edit says while a person edits: a query's arguments, a part's setup — applied here at once;
  //    anything else (a setting, a part added) the host shows by opening the page again with the edits it holds.
  window.addEventListener('message', function (event) {
    var m = event.data;
    if (!m) return;
    if (m.type === 'pramanyx:records?') { watching[m.name] = true; sendRecords(m.name); return; }
    if (m.type === 'pramanyx:colours') { houseColours = m.colours || {}; return; }
    if (m.type !== 'pramanyx:edit') return;
    var e = editsNow();
    var nextQueries = (m.edits && m.edits.queries) || {};
    var nextCharts = copy((m.edits && m.edits.charts) || {});
    // an added part is drawn by its own setup, kept with it (never in `charts`): it is not undone by being absent there
    (Array.isArray(m.edits && m.edits.added) ? m.edits.added : e.added).forEach(function (a) {
      if (a && a.id && a.query && partEl(a.id)) nextCharts[a.id] = { query: a.query.name, shown: a.shown, viz: a.viz || {} };
    });
    var addedQueries = {};
    (Array.isArray(m.edits && m.edits.added) ? m.edits.added : []).forEach(function (a) {
      if (a && a.query && a.query.name) addedQueries[a.query.name] = a.query.args || {};
    });
    Object.keys(queries).forEach(function (name) {
      var q = queries[name];
      // an added part's query is its own: its arguments are the ones kept with it, whole
      var want = addedQueries[name] ? copy(addedQueries[name]) : over(q.own, nextQueries[name]);
      if (JSON.stringify(want) === JSON.stringify(q.args)) return;
      q.args = want;
      q.edited = !!nextQueries[name];
      q.run().catch(function () {});
    });
    e.queries = copy(nextQueries);
    var ids = {};
    Object.keys(e.charts).concat(Object.keys(nextCharts)).forEach(function (id) { ids[id] = true; });
    Object.keys(ids).forEach(function (id) {
      var was = JSON.stringify(e.charts[id] || null);
      var now = JSON.stringify(nextCharts[id] || null);
      if (was === now) return;
      if (nextCharts[id]) { e.charts[id] = copy(nextCharts[id]); drawPlatformPart(id); }
      else {
        delete e.charts[id];
        var part = partEl(id);
        if (part) comeBack(part);
        if (drawnParts[id] && drawnParts[id].view) drawnParts[id].view.finalize();
        delete drawnParts[id];
        charts.forEach(function (c) { c.draw(); });
      }
    });
  });

  window.Pramanyx = {
    version: 1,
    query: function (name, args) { return named(name, 'query', args); },
    metric: function (name, args) { return named(name, 'metric', args); },
    rows: function (name, args) { return named(name, 'rows', args); },
    // worked out where the rows live, over all of them (`semantic/journeys.py`): journeys through ordered steps, and
    // members followed from the period of their first row
    funnel: function (name, args) { return named(name, 'funnel', args); },
    cohort: function (name, args) { return named(name, 'cohort', args); },
    values: function (path, opts) {
      return call('values', Object.assign({ path: path }, opts || {})).then(withRecords);
    },
    catalog: function () { return call('catalog', {}); },
    link: function (from, to, path) {
      links.push({ from: from, to: [].concat(to || []), path: path || '' });
      return window.Pramanyx;
    },
    select: select,
    chart: chart,
    table: table,
    figure: figure,
    setting: setting,
    // a series colour from the platform's chart palette, and a token's live value, for a visual drawn by hand
    color: function (i) {
      var range = (vegaConfig && vegaConfig.range && vegaConfig.range.category) || ['#8e7cf0', '#3dd68c', '#ffb224', '#ff6369', '#4cc3ff', '#f76b15'];
      return range[Math.abs(i | 0) % range.length];
    },
    token: function (name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); },
    queries: function () { return Object.keys(queries).map(function (k) { return queries[k]; }); },
    structure: structure
  };

  // Picking (Edit, 2026-12-02): while the host's Edit is open, hovering outlines a part and a click picks it — the click
  // never reaches the page, so picking a button does not press it. The host asks the model to change what was picked.
  // A part is a block or a container of blocks (a click on a board's heading picks the board); the innermost under the
  // pointer is outlined, so a block inside a container is outlined alone.
  var PART = '[data-pramanyx-block],[data-pramanyx-container]';
  addHead('style', { id: 'pramanyx-picking' },
    '.px-picking [data-pramanyx-block],.px-picking [data-pramanyx-container]{cursor:crosshair}' +
    '.px-picking [data-pramanyx-hover]{outline:2px dashed var(--accent);outline-offset:3px}' +
    '[data-pramanyx-picked]{outline:2px solid var(--accent)!important;outline-offset:3px}');
  var picking = false;
  function partId(el) { return el.getAttribute('data-pramanyx-block') || el.getAttribute('data-pramanyx-container') || ''; }
  function unmark(name) {
    Array.prototype.forEach.call(document.querySelectorAll('[' + name + ']'), function (x) { x.removeAttribute(name); });
  }
  window.addEventListener('message', function (event) {
    var m = event.data;
    if (!m || m.type !== 'pramanyx:pick') return;
    picking = !!m.on;
    document.documentElement.classList.toggle('px-picking', picking);
    if (!picking) unmark('data-pramanyx-hover');
    Array.prototype.forEach.call(document.querySelectorAll('[data-pramanyx-picked]'), function (el) {
      if (!picking || partId(el) !== m.picked) el.removeAttribute('data-pramanyx-picked');
    });
    // a part picked in Edit's own list is outlined as one picked on the page is
    var chosen = picking && m.picked ? partEl(m.picked) : null;
    if (chosen) chosen.setAttribute('data-pramanyx-picked', '');
  });
  document.addEventListener('mouseover', function (event) {
    if (!picking) return;
    var el = event.target && event.target.closest && event.target.closest(PART);
    if (el && el.hasAttribute('data-pramanyx-hover')) return;
    unmark('data-pramanyx-hover');
    if (el) el.setAttribute('data-pramanyx-hover', '');
  }, true);
  document.addEventListener('click', function (event) {
    if (!picking) return;
    var el = event.target && event.target.closest && event.target.closest(PART);
    event.preventDefault();
    event.stopPropagation();
    if (!el) return;
    unmark('data-pramanyx-picked');
    el.setAttribute('data-pramanyx-picked', '');
    var label = el.getAttribute('data-pramanyx-label') || '';
    if (!label) { var h = el.querySelector('h1,h2,h3'); label = h ? h.textContent.trim() : ''; }
    post({ type: 'pramanyx:picked', id: partId(el), label: label });
  }, true);

  function ready() {
    try { addParts(); } catch (err) { post({ type: 'pramanyx:error', message: 'added parts: ' + err.message }); }
    Object.keys(editsNow().charts).forEach(drawPlatformPart);
    post({ type: 'pramanyx:ready', structure: structure(), settings: Object.keys(settings).map(function (k) { return settings[k]; }) });
  }
  if (document.readyState === 'complete') setTimeout(ready, 0);
  else window.addEventListener('load', function () { setTimeout(ready, 0); });
  window.addEventListener('message', function (event) {
    var m = event.data;
    if (m && m.type === 'pramanyx:structure?') post({ type: 'pramanyx:structure', structure: structure() });
  });
})();
