import type { Turn } from '../hooks/useGraphRAG';
import type { Environment } from '../types/graphragTypes';

export function TurnContext({ turn, environment, labels = [] }: {
  turn: Turn; environment?: Environment; labels?: { token: string; label: string }[];
}) {
  const authority = turn.result?.effective_authority;
  return <details>
    <summary>Ngữ cảnh lượt hỏi · {turn.submission.selected?.length ?? 0} điểm bắt đầu</summary>
    {!!turn.submission.selected?.length && <ul>{turn.submission.selected.map(seed =>
      <li key={seed.id}>{seed.kind === 'event' ? 'Event' : 'Entity'} #{seed.id.slice(-8)}</li>)}</ul>}
    {authority && <>
      <p>Nguồn {authority.sources.map(id => environment?.sources.find(s => s.id === id)?.name ?? id).join(', ')}</p>
      <p>Scope {authority.scopes.map(id => labels.find(s => s.token === id)?.label ?? id).join(', ')}</p>
      <p>Epoch ms {authority.start_ms} → {authority.end_ms}</p>
    </>}
  </details>;
}
