import type { EventNode } from '../../shared/api/explorer.api';

export function timelineRows(events: EventNode[]) {
  const unique = [...new Map(events.map(e => [e.props.record_id, e])).values()];
  const known = unique.filter(e => Number.isSafeInteger(e.props.record_time_ms))
    .sort((a, b) => a.props.record_time_ms! - b.props.record_time_ms! ||
      a.props.record_id.localeCompare(b.props.record_id));
  const start = known[0]?.props.record_time_ms ?? 0;
  const last = known.at(-1)?.props.record_time_ms ?? start;
  const pad = start === last ? 30000 : 0;
  return { known, missing: unique.filter(e => !Number.isSafeInteger(e.props.record_time_ms)),
    start: start - pad, end: last + pad + 1 };
}

export const position = (ms: number, start: number, end: number) => 100 * (ms - start) / (end - start);

const formats = new Map<string, Intl.DateTimeFormat>();

export function stamp(ms: number, timeZone: string) {
  let format = formats.get(timeZone);
  if (!format) {
    format = new Intl.DateTimeFormat('sv-SE', { timeZone, year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', second: '2-digit', fractionalSecondDigits: 3 });
    formats.set(timeZone, format);
  }
  return format.format(ms);
}
