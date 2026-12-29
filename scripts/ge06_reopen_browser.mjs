import assert from 'node:assert/strict';
import { chromium } from '../data/.int09e-browser/node_modules/playwright-core/index.mjs';

const [id, port = '5201'] = process.argv.slice(2);
assert.match(id, /^[0-9a-f-]{36}$/);
assert.match(port, /^\d{4,5}$/);
const browser = await chromium.launch({
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
});
const origin = 'http://127.0.0.1:' + port;
const base = '/api/explorer/investigations';
const page = await browser.newPage({ viewport: { width: 1680, height: 1050 }, timezoneId: 'Asia/Ho_Chi_Minh' });
const button = name => page.getByRole('button', { name, exact: true });
async function api(path, method = 'GET', data) {
  const start = performance.now();
  const response = await page.request.fetch(origin + path, { method, data });
  assert.equal(response.status(), 200);
  const bytes = await response.body();
  console.log(method, path.replaceAll(id, '<graph>'), Math.round(performance.now() - start),
    data ? Buffer.byteLength(JSON.stringify(data)) : 0, bytes.length);
  return JSON.parse(bytes);
}
try {
  await page.goto(origin + '/graph?investigation=' + id);
  const metadata = await api(base + '/' + id);
  await page.getByText('Revision ' + metadata.revision, { exact: true }).waitFor();
  await page.getByText('Timeline View', {exact:true}).click();
  const timezone = await page.evaluate(() => Intl.DateTimeFormat().resolvedOptions().timeZone);
  assert.notEqual(timezone, 'UTC');
  await page.locator('.kg-time select').first().selectOption(timezone);
  const slider = await page.locator('.kg-time .ant-slider').boundingBox();
  await page.mouse.click(slider.x + slider.width * 0.6, slider.y + slider.height / 2);
  const visible = await page.locator('.tl-row').count();
  assert.ok(visible < 5);
  await button('Lưu đồ thị').click();
  await page.getByText('Revision ' + (metadata.revision + 1), {exact:true}).waitFor();
  await page.reload();
  await page.locator('.kg-time select').first().waitFor();
  assert.equal(await page.locator('.kg-time select').first().inputValue(), timezone);
  assert.equal(await page.locator('.tl-row').count(), visible);
  await page.screenshot({path:'data/ge06-timeline.png'});
  await page.getByText('Graph View', {exact:true}).click();
  await page.waitForFunction(() => document.querySelector('.kg-stage .kg-canvas')?._cyreg.cy.nodes().length === 7);
  const saved = await api(base + '/' + id + '/resolve');
  assert.equal(saved.notes[0].text, 'Bằng chứng đã kiểm tra');
  assert.deepEqual(saved.coverage, { resolved: 7 });
  assert.equal(saved.relationships.length, 8);
  assert.equal(saved.overlays[0].rule, 'EC.03-O');
  const events = saved.events.map(({props}) => ({ record_id: props.record_id, pin: props.projection_fingerprint }));
  const inspected = await api('/api/explorer', 'POST', {
    operation: 'InspectEvidence', record_id: events[0].record_id, raw_ordinal: 0,
  });
  assert.equal(inspected.data.traceability.status, 'VERIFIED');
  assert.equal(inspected.data.traceability.projection_fingerprint, events[0].pin);
  assert.ok(inspected.data.raw.payload);
  const entities = saved.entities.map(({props}) => props.entity_id);
  const exact = await api('/api/explorer', 'POST', { operation: 'ResolveEvidence', records: events, entity_ids: entities });
  assert.equal(exact.complete, true);
  assert.deepEqual(new Set(exact.relationships.map(r => r.props.rel_id)),
    new Set(saved.relationships.map(r => r.props.rel_id)));
  const copy = crypto.randomUUID();
  await api(base, 'POST', {id:copy,title:'GE.06 shared references'});
  const nodes = [
    ...events.map(r => ({ id:r.record_id, kind:'event', pin:r.pin, position:saved.positions[r.record_id] })),
    ...entities.map(entity => ({ id:entity, kind:'entity', position:saved.positions[entity] })),
  ];
  await api(base + '/' + copy, 'PATCH', {
    expected_revision:1, mutation_id:crypto.randomUUID(), nodes, view:saved.view,
    links:saved.relationships.map(e => ({id:e.props.rel_id, source:e.record_id, target:e.entity_id})),
  });
  await api(base);
  await api(base + '/' + copy);
  await api(base + '/' + copy,'PATCH',{expected_revision:2,mutation_id:crypto.randomUUID(),title:'GE.06 copy',nodes});
  const hold = page.route('**/api/explorer', async route => {
    const response = await route.fetch();
    await new Promise(resolve => setTimeout(resolve, 1600));
    await route.fulfill({ response }).catch(() => {});
  }, { times: 1 });
  await hold;
  await button('Tìm kiếm').click();
  await button('Mở bản lưu').click();
  await page.getByRole('button', {name:'GE.06 copy · r3',exact:true}).click();
  const discard = button('Bỏ thay đổi');
  if (await discard.isVisible()) await discard.click();
  await page.waitForURL('**/graph?investigation=' + copy);
  await new Promise(resolve => setTimeout(resolve, 1700));
  assert.equal(await page.locator('.kg-result-list li').count(),0);
  await button('Xóa bản lưu').click();
  await page.getByRole('dialog').getByRole('button', { name:'Xóa', exact:true }).click();
  await page.getByText('Đã xóa', {exact:true}).waitFor();
  const remaining = await api(base + '/' + id + '/resolve');
  assert.deepEqual(remaining.events, saved.events);
  assert.deepEqual(remaining.overlays, saved.overlays);
  console.log('GE.06 restart and delete PASS');
} finally {
  await browser.close();
}
