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

  function named(name, op, args) {
    if (!name || typeof name !== 'string') throw PramanyxError('a query needs a name of its own', op);
    if (queries[name]) throw PramanyxError('a query named "' + name + '" already exists on this page', op, name);
    var q = { name: name, op: op, args: copy(args), focus: {}, status: 'idle', result: null, error: null };
    var listeners = [];
    var failures = [];
    var run = 0;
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
      return asked;
    };
    q.run = function (over) {
      if (over) q.args = Object.assign(copy(q.args), copy(over));
      var mine = ++run;
      var asked = q.asked();
      var started = Date.now();
      q.status = 'running';
      post({ type: 'pramanyx:query', name: name, op: op, args: asked, status: 'running' });
      return call(op, asked).then(function (result) {
        if (mine !== run) return q.result;            // a newer run answers instead
        q.status = 'done';
        q.error = null;
        q.result = withRecords(result);
        post({ type: 'pramanyx:query', name: name, op: op, args: asked, status: 'done', ms: Date.now() - started,
               rows: (result.rows || []).length, columns: result.columns || [], sql: result.sql || '',
               governed: !!result.governed, truncated: !!result.truncated });
        listeners.forEach(function (fn) { fn(q.result, q); });
        return q.result;
      }, function (err) {
        if (mine !== run) return q.result;
        q.status = 'failed';
        q.error = err;
        post({ type: 'pramanyx:query', name: name, op: op, args: asked, status: 'failed', ms: Date.now() - started,
               error: err.message });
        if (failures.length) failures.forEach(function (fn) { fn(err, q); });
        else throw err;
      });
    };
    q.where = function (filters) {
      q.args.filters = copy(filters || []);
      return q.run();
    };
    queries[name] = q;
    post({ type: 'pramanyx:query', name: name, op: op, args: q.args, status: 'idle' });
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
          drawn: (el.innerText || '').trim().length > 0 || !!el.querySelector('canvas,svg,img,table,input,select,button')
        };
      });
  }

  window.Pramanyx = {
    version: 1,
    query: function (name, args) { return named(name, 'query', args); },
    metric: function (name, args) { return named(name, 'metric', args); },
    rows: function (name, args) { return named(name, 'rows', args); },
    values: function (path, opts) {
      return call('values', Object.assign({ path: path }, opts || {})).then(withRecords);
    },
    catalog: function () { return call('catalog', {}); },
    link: function (from, to, path) {
      links.push({ from: from, to: [].concat(to || []), path: path || '' });
      return window.Pramanyx;
    },
    select: select,
    queries: function () { return Object.keys(queries).map(function (k) { return queries[k]; }); },
    structure: structure
  };

  function ready() { post({ type: 'pramanyx:ready', structure: structure() }); }
  if (document.readyState === 'complete') setTimeout(ready, 0);
  else window.addEventListener('load', function () { setTimeout(ready, 0); });
  window.addEventListener('message', function (event) {
    var m = event.data;
    if (m && m.type === 'pramanyx:structure?') post({ type: 'pramanyx:structure', structure: structure() });
  });
})();
