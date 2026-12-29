import { useEffect, useRef, useState } from 'react';
import { ApiError } from '../../../shared/api/client';
import {
  exploreRelated, type RelatedQuery, type RelatedResult, explore, getExplorerContext, resolveEvidence, type EvidenceRefs, type EventNode, type EvidenceBundle,
  type ExplorerContext, type ExplorerOperation,
} from '../../../shared/api/explorer.api';
import type { GraphSelection } from '../../../shared/components/graph/graphTypes';
import { addEvidence, emptyGraph, removeNode, type Overlay } from '../graphState';

export type SearchOperation = Extract<ExplorerOperation, { operation: 'FindEvents' | 'FindEntities' | 'ExpandEntity' }>;
export type PreviewQuery = SearchOperation | Extract<ExplorerOperation, { operation: 'GetEvent' | 'CorrelateEvent' }>;
export type Preview = { query: PreviewQuery; bundle: EvidenceBundle };
export type ExplorerMode = 'overview' | 'search';

export function useGraphExplorer() {
  const [context, setContext] = useState<ExplorerContext | null>(null);
  const [contextError, setContextError] = useState(false);
  const [contextRevision, setContextRevision] = useState(0);
  const [search, setSearch] = useState<{ query: SearchOperation; bundle: EvidenceBundle } | null>(null);
  const [graph, setGraph] = useState(emptyGraph);
  const [view, setView] = useState<ExplorerMode>('overview');
  const [exploration, setExploration] = useState<Preview | null>(null);
  const [groups, setGroups] = useState<Extract<RelatedResult, { coverage: 'EXACT_GROUPS' }> | null>(null);
  const [witness, setWitness] = useState<Extract<RelatedResult, { coverage: 'DISTINCT_EVENT_PAGE' }> | null>(null);
  const [preview, setPreview] = useState<'search' | 'explore'>('search');
  const [selectedIds, setSelectedIds] = useState(new Set<string>());
  const [selected, focus] = useState<GraphSelection | null>(null);
  const [inspector, setInspector] = useState<EventNode | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const restricted = useRef(new Set<string>());
  const revision = useRef(0);
  const active = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    getExplorerContext(controller.signal).then(value => {
      if (!controller.signal.aborted) setContext(value);
    }).catch(() => { if (!controller.signal.aborted) setContextError(true); });
    return () => controller.abort();
  }, [contextRevision]);

  useEffect(() => () => active.current?.abort(), []);

  function retryContext() {
    setContextError(false);
    setContextRevision(value => value + 1);
  }

  function cancel() {
    active.current?.abort();
    active.current = null;
    setBusy(false);
  }

  async function perform(run: (signal: AbortSignal) => Promise<void>) {
    cancel();
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setNotice('');
    try {
      await run(controller.signal);
    } catch (error) {
      if (!controller.signal.aborted) setNotice(error instanceof ApiError && error.status === 413
        ? 'Kết quả quá lớn. Hãy thu hẹp phạm vi.' : error instanceof Error ? error.message : 'Không thể tải bằng chứng.');
    } finally {
      if (active.current === controller) {
        active.current = null;
        setBusy(false);
      }
    }
  }

  function resetRelated() {
    cancel();
    setGroups(null);
    setWitness(null);
    if (exploration?.query.operation === 'ExpandEntity') setExploration(null);
    setNotice('');
  }

  function related(query: RelatedQuery) {
    if (!context) return;
    setPreview('explore');
    setExploration(null);
    setWitness(null);
    if (!query.related_id) setGroups(null);
    return perform(async signal => {
      const result = await exploreRelated(query, context, signal);
      if (signal.aborted) return;
      if (result.coverage === 'EXACT_GROUPS') setGroups(result);
      else setWitness(result);
    });
  }

  function find(query: PreviewQuery) {
    if (!context) return;
    const searching = query.operation === 'FindEvents' || query.operation === 'FindEntities';
    setPreview(searching ? 'search' : 'explore');
    if (searching) setSearch(null);
    else { resetRelated(); setExploration(null); }
    return perform(async signal => {
      const bundle = await explore(query, context, signal);
      if (signal.aborted) return;
      if (searching) setSearch({ query, bundle });
      else setExploration({ query, bundle });
    });
  }

  function setSelected(next: GraphSelection | null, additive = false) {

    const ids = new Set(additive ? selectedIds : []);
    if (next?.kind === 'node') {
      if (ids.has(next.id)) ids.delete(next.id);
      else ids.add(next.id);
    } else ids.clear();
    if ([...ids].at(-1) !== selected?.id) resetRelated();
    setSelectedIds(ids);
    focus(ids.size ? { kind: 'node', id: [...ids].at(-1)! } : next?.kind === 'edge' ? next : null);
  }

  function addWitness(ids: Set<string>) {
    if (!witness || !witness.selection.related_id) return;
    const chosen = new Set(ids);
    chosen.add(witness.selection.related_id);
    return add({ query: witness.selection, bundle: { data: witness } }, chosen);
  }

  function add({ query, bundle }: Preview | { query: RelatedQuery | { operation: 'Timeline' }; bundle: {
    data: Pick<EvidenceBundle['data'], 'events' | 'entities'>;
  } }, ids: Set<string>) {
    if (!context || !ids.size || active.current) return;
    const start = revision.current;
    return perform(async signal => {
      const events = bundle.data.events.filter(row => ids.has(row.props.record_id));
      const entities = bundle.data.entities.filter(row => ids.has(row.props.entity_id));
      if (events.length + entities.length !== ids.size) throw new Error('Lựa chọn không còn hợp lệ.');
      const proposed = addEvidence(graph, { events, entities, relationships: [] });
      const refs: EvidenceRefs = { records: [], entity_ids: [] };
      for (const [id, node] of proposed.nodes) {
        if (restricted.current.has(id)) continue;
        if (node.kind === 'entity') refs.entity_ids.push(id);
        else {
          const pin = node.row.props.projection_fingerprint;
          if (typeof pin !== 'string' || !pin) throw new Error('Thiếu pin Event.');
          refs.records.push({ record_id: id, pin });
        }
      }
      if (events.some(e => restricted.current.has(e.props.record_id)) ||
          entities.some(e => restricted.current.has(e.props.entity_id)) ||
          ('record_id' in query && restricted.current.has(query.record_id)) ||
          (query.operation === 'ExpandEntity' && restricted.current.has(query.entity_id))) {
        throw new Error('Hãy mở bằng chứng này trong lượt Workspace đã cấp quyền.');
      }
      if ('record_id' in query) {
        const seed = bundle.data.events.find(row => row.props.record_id === query.record_id);
        if (!seed || !graph.nodes.has(query.record_id)) throw new Error('Thiếu Event gốc.');
        addEvidence(graph, { events: [seed], entities: [], relationships: [] });
      }
      const overlays: Overlay[] = [];
      if (query.operation === 'CorrelateEvent') {
        const checked = await explore(query, context, signal);
        if (signal.aborted) return;
        if (checked.status !== 'FOUND' || !checked.metadata.complete || checked.metadata.coverage !== 'RULE_RETRIEVED_CANDIDATES_ONLY') {
          throw new Error('Không đủ bằng chứng xác minh tương quan.');
        }
        for (const id of [query.record_id, ...ids]) {
          const event = checked.data.events.find(row => row.props.record_id === id);
          if (!event) throw new Error('Cặp tương quan đã thay đổi.');
          addEvidence(proposed, { events: [event], entities: [], relationships: [] });
          if (id === query.record_id) continue;
          const pair = checked.data.correlations.find(row => row.matched_record_id === id);
          if (!pair) throw new Error('Không xác minh được cặp tương quan.');
          overlays.push({ ...pair, fields: checked.metadata.rule_fields ?? [],
            coverage: checked.metadata.coverage, complete: checked.metadata.complete });
        }
      }
      const resolved = await resolveEvidence(refs, context, signal);
      if (signal.aborted || start !== revision.current) return;
      if (query.operation === 'RelatedEntities') {
        const template = context.templates.find(item => item.id === query.template_id);
        if (!template || !graph.nodes.has(query.seed_id) || !events.length ||
            events.some(({ props }) => ![
              [query.seed_id, template.seed_role], [query.related_id, template.related_role],
            ].every(([id, role]) => resolved.relationships.some(edge => edge.record_id === props.record_id &&
              edge.entity_id === id && edge.type === role)))) throw new Error('Thiếu bằng chứng liên kết.');
      }
      if (query.operation === 'ExpandEntity' && events.some(({ props }) => !resolved.relationships.some(edge =>
        edge.record_id === props.record_id && edge.entity_id === query.entity_id && (!query.role || edge.type === query.role)))) {
        throw new Error('Thiếu liên kết đã xác minh.');
      }
      if (query.operation === 'GetEvent' && entities.some(({ props }) => !resolved.relationships.some(edge =>
        edge.record_id === query.record_id && edge.entity_id === props.entity_id))) {
        throw new Error('Thiếu liên kết Event.');
      }
      const next = addEvidence(proposed, resolved, overlays);
      if (next.edges.size !== resolved.relationships.length + [...graph.edges.values()].filter(edge =>
        restricted.current.has(edge.record_id) || restricted.current.has(edge.entity_id)).length) throw new Error('Tập cạnh thay đổi.');
      revision.current++;
      setGraph(next);
      if (ids.size === 1) setSelected({ kind: 'node', id: [...ids][0]! });
    });
  }

  function clear() {
    resetRelated();
    setExploration(null);
    revision.current++;
    setGraph(emptyGraph());
    setSelected(null);
    setNotice('');
    setPreview('search');
  }

  function remove() {
    resetRelated();
    setExploration(null);
    revision.current++;
    let next = graph;
    for (const id of selectedIds) next = removeNode(next, id);
    setGraph(next);
    setSelected(null);
    setPreview('search');
  }

  function replaceGraph(next: typeof graph) {
    resetRelated();
    revision.current++;
    setGraph(next);
    setSearch(null);
    setExploration(null);
    setInspector(null);
    setSelectedIds(new Set());
    focus(null);
    setPreview('search');
    setView('search');
  }

  function mergeImport(batch: Parameters<typeof addEvidence>[1] & { overlays: Parameters<typeof addEvidence>[2] }) {
    cancel();
    const next = addEvidence(graph, batch, batch.overlays);
    revision.current++;
    setGraph(next);
  }

  return { mergeImport, restricted, replaceGraph, context, contextError, retryContext, search, exploration, preview, setPreview,
    groups, witness, related, addWitness, resetRelated, back: () => { cancel(); setWitness(null); },
    addTimeline: (events: EventNode[], ids: Set<string>) =>
      add({ query: { operation: 'Timeline' }, bundle: { data: { events, entities: [] } } }, ids),
    graph, selected, selectedIds, setSelected, inspector, setInspector, busy, notice, find,
    add, clear, remove, view, changeView: setView, cancel };
}
