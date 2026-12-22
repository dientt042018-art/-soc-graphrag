import { useEffect, useEffectEvent, useRef, useState } from 'react';
import { ApiError } from '../../../shared/api/client';
import {
  explore, getExplorerContext, getSubgraph, type CorrelationRule, type EntityNode, type EventNode, type EvidenceBundle,
  type EventFilters, type ExplorerContext, type ExplorerOperation, type VisualizationBundle,
} from '../../../shared/api/explorer.api';
import type { GraphSelection } from '../../../shared/components/graph/graphTypes';
import { addEvidence, emptyGraph, removeNode } from '../graphState';

export type SearchOperation = Extract<ExplorerOperation, { operation: 'FindEvents' | 'FindEntities' | 'ExpandEntity' }>;
export type ExplorerMode = 'overview' | 'search';

export function useGraphExplorer() {
  const [context, setContext] = useState<ExplorerContext | null>(null);
  const [contextError, setContextError] = useState(false);
  const [contextRevision, setContextRevision] = useState(0);
  const [search, setSearch] = useState<{ query: SearchOperation; bundle: EvidenceBundle } | null>(null);
  const [graph, setGraph] = useState(emptyGraph);
  const [view, setView] = useState<ExplorerMode>('overview');
  const [coverage, setCoverage] = useState<Pick<VisualizationBundle, 'complete' | 'total'> | null>(null);
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState<GraphSelection | null>(null);
  const [inspector, setInspector] = useState<EventNode | null>(null);
  const [correlation, setCorrelation] = useState<{ recordId: string; bundle: EvidenceBundle } | null>(null);
  const [busy, setBusy] = useState<ExplorerOperation['operation'] | 'GetSubgraph' | null>(null);
  const [notice, setNotice] = useState('');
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

  async function perform(operation: NonNullable<typeof busy>, run: (signal: AbortSignal) => Promise<void>) {
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    setNotice('');
    setBusy(operation);
    try {
      await run(controller.signal);
    } catch (error) {
      if (!controller.signal.aborted) {
        const message = error instanceof Error ? error.message : '';
        if (error instanceof ApiError && error.status === 413) {
          setNotice('Kết quả vượt giới hạn dung lượng. Hãy thu hẹp bộ lọc.');
        } else {
          setNotice(message.startsWith('Vượt giới hạn') || message.startsWith('Cạnh thiếu') ||
            message.startsWith('Relationship ID') ? message : 'Không thể hoàn tất yêu cầu qua Explorer.');
        }
      }
    } finally {
      if (!controller.signal.aborted) setBusy(null);
    }
  }

  function request(operation: ExplorerOperation, consume: (bundle: EvidenceBundle) => void) {
    if (!context) return;
    return perform(operation.operation, async signal => {
      const bundle = await explore(operation, context, signal);
      if (!signal.aborted) consume(bundle);
    });
  }

  function replace(result: VisualizationBundle) {
    setGraph(addEvidence(emptyGraph(), result));
    setCoverage({ complete: result.complete, total: result.total });
    setRevision(value => value + 1);
    setSelected(null);
    setCorrelation(null);
  }

  function overview(filters: EventFilters = {}) {
    if (!context) return;
    return perform('GetSubgraph', async signal => {
      const result = await getSubgraph({ filters }, context, signal);
      if (!signal.aborted) replace(result);
    });
  }

  const loadOverview = useEffectEvent(() => { void overview(); });
  useEffect(() => { if (context && view === 'overview') loadOverview(); }, [context, view]);

  function find(query: SearchOperation) {
    if (!context) return;
    setSearch(null);
    return perform(query.operation, async signal => {
      const bundle = await explore(query, context, signal);
      if (signal.aborted) return;
      setSearch({ query, bundle });
      if (bundle.status === 'ERROR' || bundle.status === 'UNAVAILABLE') return;
      if (query.operation === 'FindEvents' && query.offset > 0) return;
      const entityIds = query.operation === 'FindEntities' ? bundle.data.entities.map(row => row.props.entity_id) : [];
      if (query.operation === 'FindEntities' && entityIds.length === 0) {
        setGraph(emptyGraph());
        setSelected(null);
        setCoverage(null);
        return;
      }
      const result = await getSubgraph(
        query.operation === 'FindEntities' ? { entity_ids: entityIds } :
        query.operation === 'ExpandEntity' ? { entity_ids: [query.entity_id], filters: query.filters } :
        { filters: query.filters }, context, signal,
      );
      if (signal.aborted) return;
      if (query.operation !== 'ExpandEntity') replace(result);
      else {
        setGraph(addEvidence(graph, result));
        setCoverage(null);
        if (!result.complete) setNotice('Mở rộng chỉ tải một phần. Hãy thu hẹp phạm vi.');
      }
    });
  }

  function addEvent(event: EventNode) {
    if (graph.nodes.has(event.props.record_id)) {
      setSelected({ id: event.props.record_id, kind: 'node' });
      return;
    }
    return request({ operation: 'GetEvent', record_id: event.props.record_id }, bundle => {
      if (bundle.status !== 'FOUND') {
        setNotice(`${bundle.status} · ${bundle.metadata.reason}`);
        return;
      }
      setGraph(addEvidence(graph, bundle.data));
      setCoverage(null);
      setSelected({ id: event.props.record_id, kind: 'node' });
    });
  }

  function addEntity(entity: EntityNode) {
    if (graph.nodes.has(entity.props.entity_id)) {
      setSelected({ id: entity.props.entity_id, kind: 'node' });
      return;
    }
    setNotice('');
    try {
      setGraph(addEvidence(graph, { events: [], entities: [entity], relationships: [] }));
      setCoverage(null);
      setSelected({ id: entity.props.entity_id, kind: 'node' });
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Không thể thêm Entity.');
    }
  }

  function expand(entity: EntityNode) {
    return find({ operation: 'ExpandEntity', entity_id: entity.props.entity_id, filters: {}, limit: 25, offset: 0 });
  }

  function correlate(event: EventNode, rule: CorrelationRule) {
    setCorrelation(null);
    return request({ operation: 'CorrelateEvent', record_id: event.props.record_id, rule }, bundle => {
      setCorrelation({ recordId: event.props.record_id, bundle });
    });
  }

  function clear() {
    active.current?.abort();
    setBusy(null);
    setGraph(emptyGraph());
    setCoverage(null);
    setSearch(null);
    setSelected(null);
    setCorrelation(null);
    setNotice('');
  }

  function remove(id: string) {
    setGraph(removeNode(graph, id));
    setSelected(null);
    if (correlation?.recordId === id) setCorrelation(null);
  }

  function changeView(mode: ExplorerMode) {
    clear();
    setView(mode);
  }

  return { context, contextError, retryContext, search, graph, selected, setSelected, inspector, setInspector,
    correlation, busy, notice, find, addEvent, addEntity, expand, correlate, clear, remove,
    view, changeView, coverage, revision, overview };
}
