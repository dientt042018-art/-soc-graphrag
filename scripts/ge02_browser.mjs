// Local GE.01 snapshot. Run from repo root with the hub IP and scope label as arguments.
import { chromium } from '../data/.int09e-browser/node_modules/playwright-core/index.mjs';
import assert from 'node:assert/strict';

const [ip, scope, port = '5196'] = process.argv.slice(2);
assert.ok(ip && scope && /^\d{4,5}$/.test(port));
const browser = await chromium.launch({
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
});
const page = await browser.newPage({ viewport: { width: 1680, height: 1050 } });
page.setDefaultTimeout(10000);
const button = name => page.getByRole('button', { name });
const rows = page.locator('.kg-result-list li');
const field = page.getByPlaceholder('Khớp chính xác');
const canvas = page.locator('.kg-stage .kg-canvas');
const requests = [];
page.on('request', request => {
  if (request.url().endsWith('/api/explorer')) requests.push(request.postDataJSON());
});

async function search(value) {
  await field.fill(value);
  await button(/^Tìm kiếm$/).click();
}
async function add(count) {
  for (let i = 0; i < count; i++) await rows.nth(i).locator('label').click();
  await button(/Thêm vào đồ thị/).click();
}
async function check(nodes, edges) {
  await page.waitForFunction(([n, e]) => {
    const cy = document.querySelector('.kg-stage .kg-canvas')?._cyreg?.cy;
    return cy?.nodes().length === n && cy.edges().length === e;
  }, [nodes, edges]);
}
async function tap(index, ctrl = false) {
  await button('Fit view').click();
  await page.waitForTimeout(450);
  const point = await canvas.evaluate((el, i) => {
    const pos = el._cyreg.cy.nodes()[i].renderedPosition();
    const bounds = el.getBoundingClientRect();
    return [pos.x + bounds.left, pos.y + bounds.top];
  }, index);
  if (ctrl) await page.keyboard.down('Control');
  await page.mouse.click(...point);
  if (ctrl) await page.keyboard.up('Control');
  await page.waitForTimeout(300);
}

try {
  await page.goto('http://127.0.0.1:' + port + '/graph');
  await page.getByText('Explore', { exact: true }).click();
  await page.getByText('Entity', { exact: true }).first().click();
  if (process.env.GE06_BROWSER === '1') {
    await button('Tạo mới').click();
    await page.getByText('Revision 1', { exact: true }).waitFor();
  }
  await search(ip);
  await rows.filter({ hasText: scope }).locator('label').click();
  await button(/Thêm vào đồ thị/).click();
  await button(/Xem hoạt động/).click();
  await rows.nth(24).waitFor();
  assert.equal(await rows.count(), 25);
  await check(1, 0);
  await add(3);
  await check(4, 3);
  await button(/Trang sau/).click();
  await rows.nth(24).waitFor();
  await check(4, 3);
  await add(2);
  await check(6, 5);
  await button('Fit view').click();
  await page.waitForTimeout(450);
  await page.screenshot({ path: 'data/ge03-page2.png' });
  await search('127.0.0.1');
  await page.locator('.kg-preview-header').waitFor();
  await check(6, 5);
  await page.screenshot({ path: 'data/ge03-search.png' });
  assert.ok(!requests.some(q => q.operation === 'GetSubgraph'));
  const reads = requests.filter(q => q.operation === 'ResolveEvidence');
  assert.deepEqual(reads.map(q => q.records.length), [0, 3, 5]);
  const ids = await canvas.evaluate(el => el._cyreg.cy.nodes().map(n => n.id()));
  assert.deepEqual(new Set(ids), new Set([...reads[2].entity_ids, ...reads[2].records.map(r => r.record_id)]));

  // Hold one real response until a subsequent search completes.
  const held = Promise.withResolvers();
  await page.route('**/api/explorer', async route => {
    const response = await route.fetch();
    await held.promise;
    await route.fulfill({ response }).catch(() => {});
  }, { times: 1 });
  await search(ip);
  await button(/Hủy yêu cầu/).click();
  await search('127.0.0.1');
  await page.locator('.kg-preview-header').waitFor();
  held.resolve();
  await page.waitForTimeout(600);
  assert.equal(await rows.count(), 0);
  await check(6, 5);

  await page.locator('button.kg-text-button').first().click();
  await button(/^Entities$/).click();
  await rows.first().waitFor();
  await check(6, 5);
  await button(/Tương quan/).click();
  await page.locator('.kg-preview-header').waitFor();
  await check(6, 5);
  assert.ok(await rows.first().locator('input').isEnabled());
  await add(1);
  await check(6, 6);
  await button('Fit view').click();
  await page.waitForTimeout(450);
  const overlay = await canvas.evaluate(el => {
    const edge = el._cyreg.cy.edges('[?overlay]').first();
    edge.emit('tap');
    return [edge.data('label'), edge.style('line-style')];
  });
  assert.deepEqual(overlay, ['EC.03-O', 'dashed']);
  await page.getByText(/chưa xác minh cùng phiên đăng nhập/).waitFor();
  assert.ok(await rows.first().locator('input').isDisabled());
  await page.screenshot({ path: 'data/ge03-correlation.png' });
  const switchView = name => page.getByText(name + ' View', { exact: true }).click();
  const positions = () => canvas.evaluate(el => {
    const cy = el._cyreg.cy;
    return [cy.nodes().map(n => [n.id(), n.position()]).sort(([a], [b]) => a.localeCompare(b)),
      cy.zoom(), cy.pan(), cy.edges().map(e => e.id()).sort()];
  });
  const before = await positions();
  const readsBefore = requests.length;
  await switchView('Timeline');
  const listed = page.locator('.tl-row');
  await listed.nth(4).waitFor();
  assert.equal(await listed.count(), 5);
  await page.screenshot({ path: 'data/ge05-canvas.png' });
  const slider = await page.locator('.kg-time .ant-slider').boundingBox();
  await page.mouse.click(slider.x + slider.width * 0.28, slider.y + slider.height / 2);
  await page.waitForFunction(() => document.querySelectorAll('.tl-row').length < 5);
  await button('Bỏ lọc').click();
  assert.equal(await listed.count(), 5);
  await switchView('Graph');
  await page.waitForTimeout(300);
  assert.deepEqual(await positions(), before);
  assert.equal(requests.length, readsBefore);
  await switchView('Timeline');
  await listed.first().locator('button').first().click();
  await page.getByRole('dialog').waitFor();
  await page.keyboard.press('Escape');
  await page.getByRole('dialog').waitFor({ state: 'hidden' });
  await listed.first().getByText('Hiện trong Graph').click();
  await check(6, 6);
  console.log('Canvas Timeline PASS');
  await tap(2);
  await tap(5, true);
  await page.getByText('Đã chọn 2 node').waitFor();
  await button(/Xóa khỏi đồ thị/).click();
  await check(4, 3);
  await tap(1);
  await button(/Tương quan/).click();
  await rows.first().waitFor();
  await add(1);
  await check(5, 5);
  const record = reads[1].records[0].record_id;
  const selectEvent = async () => {
    await page.locator('.kg-search').getByText('Event', { exact: true }).click();
    await button(/^Tìm kiếm$/).click();
    for (let i = 0; i < 12; i++) {
      await rows.first().waitFor();
      const target = rows.filter({ hasText: record.slice(-8) });
      if (await target.count()) {
        await target.locator('label').click();
        await button(/Thêm vào đồ thị/).click();
        return;
      }
      await button(/Trang sau/).click();
    }
    assert.fail('Event not found');
  };
  const selectEntity = async () => {
    await page.locator('.kg-search').getByText('Entity', { exact: true }).click();
    await search(ip);
    await rows.filter({ hasText: scope }).locator('label').click();
    await button(/Thêm vào đồ thị/).click();
  };
  const edgeIds = () => canvas.evaluate(el => el._cyreg.cy.edges().map(e => e.id()));
  let expected;
  for (const reverse of [false, true]) {
    await button(/Làm trống/).click();
    await check(0, 0);
    await (reverse ? selectEntity : selectEvent)();
    await check(1, 0);
    await (reverse ? selectEvent : selectEntity)();
    await check(2, 1);
    expected ??= await edgeIds();
    assert.deepEqual(await edgeIds(), expected);
    assert.deepEqual(new Set(await canvas.evaluate(el => el._cyreg.cy.nodes().map(n => n.id()))),
      new Set([record, reads[0].entity_ids[0]]));
  }
  await button('Fit view').click();
  await page.waitForTimeout(450);
  await page.screenshot({ path: 'data/ge03-independent.png' });
  await page.route('**/api/explorer', async route => {
    const result = await route.fetch();
    await new Promise(resolve => setTimeout(resolve, 900));
    await route.fulfill({ response: result }).catch(() => {});
  }, { times: 1 });
  await rows.locator('label:not(.ant-checkbox-wrapper-disabled)').first().click();
  await button(/Thêm vào đồ thị/).click();
  await button(/Xóa khỏi đồ thị/).click();
  await page.waitForTimeout(1200);
  await check(1, 0);
  console.log('GE.03 PASS');
  await button(/Làm trống/).click();
  await check(0, 0);
  await selectEntity();
  await check(1, 0);
  await page.getByText('Related Entities', { exact: true }).click();
  await button('Xem nhóm').click();
  const group = page.locator('.kg-group').filter({ hasText: '6 Event' });
  await group.waitFor();
  await page.screenshot({ path: 'data/ge04-groups.png' });
  await group.click();
  await rows.nth(4).waitFor();
  await button('Trang sau').click();
  await rows.first().waitFor();
  assert.equal(await rows.count(), 1);
  await button(/Về danh sách nhóm/).click();
  await group.click();
  await rows.nth(4).waitFor();
  await check(1, 0);
  for (const i of [0, 1]) await rows.nth(i).locator('label').click();
  await button(/Thêm bằng chứng/).click();
  await check(4, 4);
  await button('Fit view').click();
  await page.waitForTimeout(450);
  await page.screenshot({ path: 'data/ge04-witness.png' });
  await button('Trang sau').click();
  await rows.first().waitFor();
  await check(4, 4);
  await rows.first().locator('label').click();
  await button(/Thêm bằng chứng/).click();
  await check(5, 6);
  await page.getByText('Activities', { exact: true }).click();
  await check(5, 6);
  console.log('GE.04 PASS');
  await switchView('Timeline');
  await button('Theo truy vấn').click();
  const query = page.locator('.tl-query');
  await query.locator('select').first().selectOption('http_request');
  await query.locator('input').first().fill('2022-01-01T00:00:00Z');
  await query.locator('input').last().fill('2022-02-25T00:00:00Z');
  await query.locator('select').last().selectOption('604800000');
  await button('Áp dụng').click();
  await query.locator('.tl-bars button:enabled').first().click();
  await query.getByText('Trang sau').click();
  await query.locator('.tl-row').nth(9).waitFor();
  await check(5, 6);
  const seed = reads[0].entity_ids[0];
  const oracle = await page.evaluate(async entity_id => {
    const ids = [];
    let offset = 0;
    while (offset != null) {
      const r = await fetch('/api/explorer', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ operation: 'ExpandEntity', entity_id, filters: {source_event_type:'http_request'}, offset, limit:50 }) });
      const result = await r.json();
      ids.push(...result.data.events.map(e => e.props.record_id));
      offset = result.metadata.next_offset;
    }
    return ids;
  }, seed);
  const chosen = [];
  for (let i = 0; i < 10; i++) {
    const option = query.getByRole('checkbox').nth(i);
    const id = (await option.getAttribute('aria-label')).split(' ')[1];
    if (oracle.includes(id)) { await option.check(); chosen.push(id); }
    if (chosen.length === 2) break;
  }
  assert.equal(chosen.length, 2);
  await page.screenshot({path:'data/ge05-query.png'});
  await button(/Thêm Event/).click();
  await check(7, 8);
  assert.ok(chosen.every(id => requests.at(-1).records.some(r => r.record_id === id)));
  await page.route('**/api/explorer', async route => {
    const res = await route.fetch();
    await new Promise(resolve => setTimeout(resolve, 900));
    await route.fulfill({response:res}).catch(() => {});
  }, {times:1});
  await button('Áp dụng').click();
  await query.locator('select').first().selectOption('dns');
  await page.waitForTimeout(1400);
  assert.equal(await query.locator('.tl-bars').count(), 0);
  await switchView('Graph');
  await check(7,8);
  console.log('Query Timeline PASS');
  if (process.env.GE06_BROWSER === '1') {
    await page.locator('.kg-details .kg-text-button').filter({hasText:'SSH Login Success'}).first().click();
    await button(/Tương quan EC.03-O/).click();
    await rows.first().locator('label').click();
    await button(/Thêm vào đồ thị/).click();
    await check(7,9);
    await button('Fit view').click();
    await page.waitForTimeout(450);
    const rendered = await canvas.evaluate(el => {
      const node = el._cyreg.cy.nodes()[0];
      const p = node.renderedPosition(), bounds = el.getBoundingClientRect();
      return [p.x + bounds.left, p.y + bounds.top];
    });
    await page.mouse.move(...rendered);
    await page.mouse.down();
    await page.mouse.move(rendered[0] + 23, rendered[1] + 13, {steps:5});
    await page.mouse.up();
    await button('Zoom in').click();
    await page.getByLabel('Tên đồ thị').fill('GE.06 browser fixture');
    await page.getByText('Ghi chú điều tra', {exact:true}).click();
    await button('Ghi chú đồ thị').click();
    await page.getByLabel('Nội dung ghi chú đồ thị').fill('Bằng chứng đã kiểm tra');
    const savedPositions = await positions();
    await switchView('Timeline');
    await button('Lưu đồ thị').click();
    await page.getByText('Revision 2', {exact:true}).waitFor();
    const url = page.url();
    await page.reload();
    await page.locator('.tl-row').nth(4).waitFor();
    assert.equal(await page.locator('.tl-row').count(), 5);
    await switchView('Graph');
    await check(7,9);
    assert.deepEqual(await positions(), savedPositions);
    await page.getByText('Ghi chú điều tra',{exact:true}).click();
    assert.equal(await page.getByLabel('Nội dung ghi chú đồ thị').inputValue(), 'Bằng chứng đã kiểm tra');
    await page.screenshot({path:'data/ge06-open.png'});
    const tab = await browser.newPage();
    await tab.goto(url);
    await tab.getByLabel('Tên đồ thị').fill('Editor B');
    await page.getByLabel('Tên đồ thị').fill('Editor A');
    await button('Lưu đồ thị').click();
    await page.getByText('Revision 3',{exact:true}).waitFor();
    await tab.getByRole('button',{name:'Lưu đồ thị',exact:true}).click();
    await tab.getByText(/Xung đột revision/).waitFor();
    assert.equal(await tab.getByLabel('Tên đồ thị').inputValue(), 'Editor B');
    await tab.getByRole('button',{name:'Tạo mới',exact:true}).click();
    await tab.getByRole('button',{name:'Ở lại',exact:true}).click();
    assert.equal(await tab.getByLabel('Tên đồ thị').inputValue(), 'Editor B');
    await tab.close();
    console.log('GE.06 PASS', new URL(url).searchParams.get('investigation'));
  }
} finally {
  await browser.close();
}
