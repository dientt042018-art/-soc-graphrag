import { useEffect, useRef, useState } from 'react';
import { readTimeline, type ExplorerContext, type TimelineQuery } from '../../../shared/api/explorer.api';
import { stamp } from '../timeline';

type Result = Awaited<ReturnType<typeof readTimeline>>;

export function useTimeline(context: ExplorerContext, zone: string) {
  const [filters, set] = useState({ kind: '', from: '', to: '', source: '', scope: '', width: '86400000' });
  const [hist, setHist] = useState<Extract<Result, { coverage: 'EXACT_HISTOGRAM' }>>();
  const [page, setPage] = useState<Extract<Result, { coverage: 'EVENT_PAGE' }>>();
  const [ids, choose] = useState(new Set<string>());
  const [message, show] = useState('');
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  function reset() {
    active.current?.abort();
    setPage(undefined);
    choose(new Set());
    show('');
  }
  function change(key: keyof typeof filters, value: string) {
    reset();
    setHist(undefined);
    set({ ...filters, [key]: value });
  }
  function parse(value: string) {
    const ms = Date.parse(value);
    if (!/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{3})?(Z|[+-]\d\d:\d\d)$/.test(value) ||
        !Number.isFinite(ms) || !stamp(ms, zone).startsWith(value.slice(0, 19).replace('T', ' '))) {
      throw new Error('Dùng ISO với giây và Z hoặc độ lệch khớp múi giờ đã chọn.');
    }
    return ms;
  }
  async function load(bucket?: number, offset = 0) {
    reset();
    if (bucket == null) setHist(undefined);
    const controller = new AbortController();
    active.current = controller;
    try {
      const query: TimelineQuery = { operation: 'Timeline', timezone: zone, source_event_type: filters.kind,
        from_ms: parse(filters.from), to_exclusive_ms: parse(filters.to), bucket_ms: Number(filters.width),
        source_id: filters.source || undefined, scope: filters.scope || undefined, bucket, offset, limit: 10 };
      const span = query.to_exclusive_ms - query.from_ms;
      if (!filters.kind || span <= 0 || span > query.bucket_ms * 200) {
        throw new Error('Chọn loại Event và khoảng tăng dần, tối đa 200 cột.');
      }
      show('Đang xác minh…');
      const result = await readTimeline(query, context, controller.signal);
      if (controller.signal.aborted) return;
      if (result.coverage === 'EXACT_HISTOGRAM') setHist(result);
      else setPage(result);
      show('');
    } catch (err) {
      if (!controller.signal.aborted) show(err instanceof Error ? err.message : 'Không khả dụng');
    }
  }
  return { filters, hist, page, message, ids, choose, change, load };
}
