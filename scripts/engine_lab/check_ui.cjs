// Unit-test the template with recorded inputs. No browser or HTTP server needed.
const { JSDOM } = require('../../web/node_modules/jsdom');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const { join } = require('node:path');
const data = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const template = fs.readFileSync(join(__dirname,'lab.html'),'utf8');
const dom = new JSDOM(template.replace('/*DATA*/null', () => JSON.stringify(data)),
  {runScripts: 'dangerously'});
const doc = dom.window.document;
const get = id => doc.getElementById(id);
const select = (id, value) => {
  get(id).value = value;
  get(id).dispatchEvent(new dom.window.Event('change', {bubbles: true}));
  assert.equal(get('message').hidden, true, get('message').textContent);
};
assert.equal(get('output').hidden, false, get('message').textContent);
assert.equal(doc.querySelectorAll('.trace i').length, 489);
select('floor','15000');
select('filter','DuckDB');
assert.ok(doc.querySelectorAll('.trace i').length < 489);
select('metric','Median');
assert.match(get('output').textContent, /SQL fallback/);
select('metric','Revenue');
select('key','market');
select('width','512');
select('rows','100000');
select('missing','Complete');
for (const tab of doc.querySelectorAll('#tabs button')) {
  tab.click();
  assert.ok(get('detail').textContent.trim().length > 10);
  if (tab.textContent==='Results') assert.equal(get('detail').querySelectorAll('tbody tr').length,4);
}
get('run').click();
assert.equal(get('rows').value, '1000000');
doc.querySelector('[data-view="map"]').click();
assert.equal(get('map').hidden,false);
doc.querySelector('[data-view="bench"]').click();
assert.equal(doc.querySelectorAll('.selectRun').length,5);
doc.querySelectorAll('.selectRun')[4].click();
assert.equal(get('floor').value,'15000');
assert.equal(get('filter').value,'DuckDB');
assert.equal(get('experiment').hidden,false);
assert.equal(get('output').hidden,false);
console.log('Plan selection, trace, fallback, all detail tabs, reset, map and benchmark navigation passed');
