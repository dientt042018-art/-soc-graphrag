import { useTimeline } from '../hooks/useTimeline';
import { Button, Slider, Space } from 'antd';
import { useMemo, useState } from 'react';
import type { EventNode } from '../../../shared/api/explorer.api';
import { eventTypeLabel } from '../../../shared/components/evidence/EventOverview';
import type { useGraphExplorer } from '../hooks/useGraphExplorer';
import { position, stamp, timelineRows } from '../timeline';

type Props = {
  zone: string;
  setZone: (zone: string) => void;
  range?: number[];
  setRange: (range?: number[]) => void;
  model: ReturnType<typeof useGraphExplorer>;
  inspect: (event: EventNode, trigger: HTMLElement) => void;
  focus: (id: string) => void;
};

export function Timeline({ model, inspect, focus, zone, setZone, range, setRange }: Props) {
  const { graph, selectedIds } = model;
  const { known, missing, start, end } = useMemo(() => timelineRows(
    [...graph.nodes.values()].flatMap(n => n.kind === 'event' ? [n.row] : [])), [graph.nodes]);
  const [query, toggle] = useState(false);
  const local = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const lo = range?.[0] ?? start, hi = range?.[1] ?? end;
  const inside = (e: EventNode) => e.props.record_time_ms! >= lo && e.props.record_time_ms! < hi;
  const visible = known.filter(inside);
  function open(e: EventNode, trigger: HTMLElement) {
    model.setSelected({ kind: 'node', id: e.props.record_id });
    inspect(e, trigger);
  }
  function row(e: EventNode) {
    const p = e.props;
    return <div className="tl-row" key={p.record_id}>
      <button aria-pressed={selectedIds.has(p.record_id)} onClick={ev => open(e, ev.currentTarget)}>
        {p.record_time_ms != null && stamp(p.record_time_ms, zone)} · {eventTypeLabel(p.source_event_type)}
        {' · '}{p.time_kind || 'Chưa rõ'} · #{p.record_id.slice(-8)}
      </button>
      <button className="kg-text-button" onClick={() => focus(p.record_id)}>Hiện trong Graph</button>
    </div>;
  }
  return <section className="kg-time">
    <Space wrap>
      <strong>Đã giữ · {known.length + missing.length} Event</strong>
      <Button type={!query ? 'primary' : 'default'} onClick={() => toggle(false)}>Trong đồ thị</Button>
      <Button type={query ? 'primary' : 'default'} onClick={() => toggle(true)}>Theo truy vấn</Button>
      <label>Múi giờ <select value={zone} onChange={e => setZone(e.target.value)}>
        <option>UTC</option>{local !== 'UTC' && <option>{local}</option>}
      </select></label>
    </Space>
    {query ? <QueryTimeline key={zone} model={model} inspect={inspect} focus={focus} zone={zone} setZone={setZone} setRange={setRange} /> : <>
    {!known.length ? <p>Chưa có Event có thời gian.</p> : <>
      <p>{visible.length} / {known.length} có thời gian · [{stamp(lo, zone)}, {stamp(hi, zone)})</p>
      <div className="tl-axis"><span>{stamp(start, zone)}</span><span>{stamp(end - 1, zone)}</span></div>
      {Array.from(new Set(known.map(e => e.props.source_event_type))).map(kind => {
        const lane = known.filter(e => e.props.source_event_type === kind);
        const times = new Map<number, EventNode[]>();
        for (const e of lane) {
          const ms = e.props.record_time_ms!;
          if (!times.has(ms)) times.set(ms, []);
          times.get(ms)!.push(e);
        }
        return <div className="tl-lane" key={kind}>{eventTypeLabel(kind)}
          <div>{[...times].map(([ms, events]) =>
            <button key={ms} title={stamp(ms, zone) + ' · ' + events.length}
              style={{ left: position(ms, start, end) + '%', opacity: inside(events[0]!) ? 1 : 0.25 }}
              aria-pressed={events.some(e => selectedIds.has(e.props.record_id))}
              onClick={ev => events.length > 1 ? setRange([ms, ms + 1]) : open(events[0]!, ev.currentTarget)}>
              {events.length > 1 ? events.length : '●'}
            </button>)}</div>
        </div>;
      })}
      <Slider range min={start} max={end} value={[lo!, hi!]} tooltip={{ formatter: v => stamp(v!, zone) }}
        onChange={v => { if (v[0]! < v[1]!) setRange(v); }} />
      <Button size="small" onClick={() => setRange(undefined)}>Bỏ lọc</Button>
      <p>Trùng thời điểm được sắp theo ID. Thứ tự hiển thị không xác định thứ tự xảy ra.</p>
      {visible.map(row)}
    </>}
    {!!missing.length && <><h4>Thiếu thời gian · {missing.length}</h4>{missing.map(row)}</>}
    </>}
  </section>;
}

function QueryTimeline({ model, inspect, focus, zone }: Props & { zone: string }) {
  const ctx = model.context!;
  const { filters, hist, page, message, ids, choose, change, load } = useTimeline(ctx, zone);
  const peak = Math.max(1, ...hist?.counts ?? []);
  return <fieldset disabled={model.busy} className="tl-query">
    <legend>Khoảng [từ, đến) · {zone} · nhập ISO kèm Z hoặc độ lệch UTC</legend>
    <Space wrap>
      <select aria-label="Loại sự kiện" value={filters.kind} onChange={e => change('kind', e.target.value)}>
        <option value="">Loại Event</option>
        {ctx.event_types.map(t => <option key={t} value={t}>{eventTypeLabel(t)}</option>)}
      </select>
      <select aria-label="Nguồn" value={filters.source} onChange={e => change('source', e.target.value)}>
        <option value="">Mọi nguồn</option>
        {ctx.sources.map(t => <option key={t.source_id} value={t.source_id}>{t.name}</option>)}
      </select>
      <select aria-label="Scope" value={filters.scope} onChange={e => change('scope', e.target.value)}>
        <option value="">Mọi scope</option>
        {ctx.scopes.map(t => <option key={t.token} value={t.token}>{t.label}</option>)}
      </select>
      {(['from', 'to'] as const).map(k => <label key={k}>{k === 'from' ? 'Từ ' : 'Đến '}
        <input size={26} placeholder="YYYY-MM-DDTHH:mm:ssZ" value={filters[k]} onChange={e => change(k, e.target.value)} />
      </label>)}
      <select aria-label="Độ rộng cột" value={filters.width} onChange={e => change('width', e.target.value)}>
        {[1, 5, 60, 360, 1440, 10080].map(m => <option key={m} value={m * 60000}>{m} phút</option>)}
      </select>
      <Button type="primary" onClick={() => load()}>Áp dụng</Button>
    </Space>
    {message && <p role="status">{message}</p>}
    {hist && <>
      <p>{hist.total} Event đã xác minh · {stamp(hist.read_ms, zone)} · Chưa kiểm tra số Event thiếu thời gian.
        Mỗi trang được đọc riêng.</p>
      <div className="tl-bars">{hist.counts.map((count, i) => {
        const left = hist.from_ms + i * hist.selection.bucket_ms;
        const right = Math.min(hist.to_exclusive_ms, left + hist.selection.bucket_ms);
        const title = '[' + stamp(left, zone) + ', ' + stamp(right, zone) + ') · ' + count;
        return <button key={i} title={title} aria-label={title} disabled={!count}
          aria-pressed={page?.selection.bucket === i} style={{ height: 8 + 100 * count / peak }}
          onClick={() => load(i)}>{count || ''}</button>;
      })}</div>
      <div className="tl-axis"><span>{stamp(hist.from_ms, zone)}</span><span>{stamp(hist.to_exclusive_ms, zone)}</span></div>
    </>}
    {page && <>
      <p>[{stamp(page.from_ms, zone)}, {stamp(page.to_exclusive_ms, zone)}) · {page.events.length} trên trang /
        {' '}{page.total} Event lúc {stamp(page.read_ms, zone)}</p>
      <Space>
        <Button disabled={!page.selection.offset} onClick={() => load(page.selection.bucket, page.selection.offset - 10)}>Trang trước</Button>
        <Button disabled={page.next_offset == null} onClick={() => load(page.selection.bucket, page.next_offset!)}>Trang sau</Button>
        <Button type="primary" disabled={!ids.size} onClick={async () => {
          await model.addTimeline(page.events, ids);
          choose(new Set());
        }}>Thêm Event ({ids.size})</Button>
      </Space>
      {page.events.map(e => {
        const id = e.props.record_id;
        const present = model.graph.nodes.has(id);
        return <div key={id} className="tl-row">
          <input type="checkbox" aria-label={'Chọn ' + id} disabled={present} checked={ids.has(id)}
            onChange={() => {
              const next = new Set(ids);
              if (next.has(id)) next.delete(id);
              else next.add(id);
              choose(next);
            }} />
          <Button type="link" onClick={ev => inspect(e, ev.currentTarget)}>
            {stamp(e.props.record_time_ms!, zone)} · {e.props.time_kind} · #{id.slice(-8)}
          </Button>
          {present && <Button onClick={() => focus(id)}>Đã có · Hiện trong Graph</Button>}
        </div>;
      })}
    </>}
  </fieldset>;
}
