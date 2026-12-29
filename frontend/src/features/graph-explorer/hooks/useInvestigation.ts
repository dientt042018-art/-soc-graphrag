import { useEffect, useEffectEvent, useRef, useState, type RefObject } from 'react';
import { ApiError } from '../../../shared/api/client';
import type { GraphControls, GraphViewport } from '../../../shared/components/graph/graphTypes';
import { addEvidence, emptyGraph, type GraphState } from '../graphState';
import { investigation, type EvidenceBatch, type Metadata, type OpenGraph, type SavedNote, type SavedView } from '../investigation.api';

type Options = {
  graph: GraphState; replace: (graph: GraphState) => void; cancel: () => void;
  view: SavedView; restore: (view: Partial<SavedView>) => void;
  controls: RefObject<GraphControls | null>;
};

export function useInvestigation({ graph, replace, cancel, view, restore, controls }: Options) {
  const [opened, setOpened] = useState<OpenGraph>();
  const [imports, setImports] = useState<{ id: string; nodes: string[] }[]>([]);
  const [workspaceNodes, setWorkspaceNodes] = useState(new Set<string>());
  const [scene, setScene] = useState(0);
  const [title, setTitle] = useState('');
  const [notes, setNotes] = useState<SavedNote[]>([]);
  const [list, setList] = useState<Metadata[]>([]);
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const [viewDirty, setViewDirty] = useState(false);
  const [removed, setRemoved] = useState<string[]>([]);
  const baseline = useRef<GraphState>(emptyGraph());
  const restoring = useRef(false);
  const [initialViewport, setInitialViewport] = useState<Partial<GraphViewport>>();
  const draftId = useRef<string>(undefined);
  const pending = useRef<{ signature: string; id: string }>(undefined);
  const active = useRef<AbortController | null>(null);
  const retainedImports = imports.filter(batch => batch.nodes.some(id => graph.nodes.has(id)));
  const dirty = retainedImports.length > 0 || (opened ? graph !== baseline.current || title !== opened.title ||
    JSON.stringify(notes) !== JSON.stringify(opened.notes) : graph.nodes.size > 0) ||
    (Boolean(opened) && (viewDirty || removed.length > 0));

  useEffect(() => {
    if (!dirty) return;
    function warn(event: BeforeUnloadEvent) {
      event.preventDefault();
      event.returnValue = '';
    }
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  function route(id?: string) {
    const url = new URL(window.location.href);
    if (id) url.searchParams.set('investigation', id);
    else url.searchParams.delete('investigation');
    window.history.replaceState(window.history.state, '', url);
  }

  function error(err: unknown) {
    setStatus(err instanceof ApiError && err.status === 409
      ? 'Xung đột revision. Bản nháp vẫn còn. Hãy mở lại để đọc bản hiện hành.'
      : 'Yêu cầu chưa được xác nhận. Có thể thử lại.');
  }

  async function run<T>(work: (signal: AbortSignal) => Promise<T>) {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setStatus('');
    try {
      return await work(controller.signal);
    } catch (err) {
      if (!controller.signal.aborted) error(err);
    } finally {
      if (active.current === controller) {
        active.current = null;
        setBusy(false);
      }
    }
  }

  function adopt(result: OpenGraph, next = addEvidence(emptyGraph(), result, result.overlays)) {
    setScene(value => value + 1);
    baseline.current = next;
    restoring.current = true;
    setInitialViewport({ positions: result.positions, pan: result.view.pan, zoom: result.view.zoom });
    setOpened(result);
    setImports([]);
    setWorkspaceNodes(new Set(result.workspace_nodes ?? []));
    setTitle(result.title);
    setNotes(result.notes);
    setRemoved([]);
    setViewDirty(false);
    pending.current = undefined;
    draftId.current = undefined;
    restore(result.view);
    replace(next);
    route(result.id);
    setStatus('Đã mở');
  }

  useEffect(() => {

    restoring.current = false;
  }, [graph]);

  function open(id: string) {
    cancel();
    return run(async signal => {
      const result = await investigation<OpenGraph>(`/${id}/resolve`, 'GET', undefined, signal);
      if (!signal.aborted) adopt(result);
    });
  }

  const reopen = useEffectEvent(open);
  useEffect(() => {
    const id = new URLSearchParams(window.location.search).get('investigation');
    if (id && /^[0-9a-f-]{36}$/.test(id)) void reopen(id);
    return () => {
      active.current?.abort();
      active.current = null;
    };
  }, []);

  function create() {
    cancel();
    return run(async signal => {
      const id = pending.current?.signature === 'create' ? pending.current.id : crypto.randomUUID();
      pending.current = { signature: 'create', id };
      const result = await investigation<{ revision: number }>('', 'POST', { id, title: 'Đồ thị mới' }, signal);
      if (!signal.aborted) adopt({ id, revision: result.revision, title: 'Đồ thị mới',
        events: [], entities: [], relationships: [], overlays: [], notes: [], view: {}, positions: {},
        coverage: {}, pending: [], missing_links: 0 });
    });
  }

  function browse(next = 0) {
    return run(async signal => {
      const items = await investigation<Metadata[]>(`?offset=${next}`, 'GET', undefined, signal);
      if (!signal.aborted) { setList(items); setOffset(next); }
    });
  }

  function save() {
    return run(async signal => {
      let document = opened;
      if (!document) {
        const id = draftId.current ??= crypto.randomUUID();
        await investigation('', 'POST', { id, title: 'Đồ thị mới' }, signal);
        document = { id, revision: 1, title: 'Đồ thị mới', events: [], entities: [], relationships: [],
          overlays: [], notes: [], view: {}, positions: {}, pending: [], coverage: {}, missing_links: 0 };
      }
      const documentTitle = title || document.title;
      const viewport = controls.current?.snapshot();
      const nodes = [...graph.nodes].map(([id, node]) => ({ id, kind: node.kind,
        pin: node.kind === 'event' ? node.row.props.projection_fingerprint : undefined,
        position: viewport?.positions[id] }));
      const links = [...graph.edges].filter(([id]) => !baseline.current.edges.has(id))
        .map(([id, e]) => ({ id, source: e.record_id, target: e.entity_id }));
      const overlays = [...graph.overlays].filter(([id]) => !baseline.current.overlays.has(id))
        .map(([id, e]) => ({ id, source: e.seed_record_id, target: e.matched_record_id,
          rule: e.rule, version: e.rule_version }));
      const body = {
        expected_revision: document.revision, title: documentTitle, nodes, links: [...links, ...overlays],
        ...(retainedImports.length ? { imports: retainedImports.map(batch => batch.id) } : {}),
        remove_nodes: [...new Set([...removed, ...[...baseline.current.nodes.keys()].filter(id => !graph.nodes.has(id))])],
        notes: notes.filter(n => !document.notes.some(old => old.id === n.id && old.text === n.text && old.subject === n.subject)),
        remove_notes: document.notes.filter(n => !notes.some(next => next.id === n.id) &&
          (!n.subject || graph.nodes.has(n.subject))).map(n => n.id),
        view: { ...view, pan: viewport?.pan, zoom: viewport?.zoom },
      };
      const signature = JSON.stringify(body);
      const id = pending.current?.signature === signature ? pending.current.id : crypto.randomUUID();
      pending.current = { signature, id };
      const result = await investigation<{ revision: number }>(`/${document.id}`, 'PATCH', { ...body, mutation_id: id }, signal);
      if (signal.aborted) return false;
      const survivingNotes = notes.filter(n => !n.subject || graph.nodes.has(n.subject));
      baseline.current = graph;
      setNotes(survivingNotes);
      setImports([]);
      pending.current = undefined;
      route(document.id);
      setTitle(documentTitle);
      setOpened({ ...document, title: documentTitle, notes: survivingNotes, revision: result.revision,
        pending: document.pending.filter(n => !removed.includes(n.id)) });
      setRemoved([]);
      setViewDirty(false);
      setStatus('Đã lưu');
      return true;
    });
  }

  function destroy() {
    if (!opened) return;
    cancel();
    return run(async signal => {
      await investigation(`/${opened.id}/delete`, 'POST', { expected_revision: opened.revision }, signal);
      if (signal.aborted) return;
      setScene(value => value + 1);
      setInitialViewport(undefined);
      baseline.current = emptyGraph();
      draftId.current = undefined;
      setOpened(undefined);
      setImports([]);
      setWorkspaceNodes(new Set());
      setNotes([]);
      setTitle('');
      setRemoved([]);
      setList(list.filter(item => item.id !== opened.id));
      replace(baseline.current);
      route();
      setStatus('Đã xóa');
    });
  }

  function importBatch(batch: EvidenceBatch) {
    const nodes = [...batch.events.map(e => e.props.record_id), ...batch.entities.map(e => e.props.entity_id)];
    setImports(previous => previous.some(item => item.id === batch.import_id) ?
      previous : [...previous, {id:batch.import_id,nodes}]);
    setWorkspaceNodes(previous => new Set([...previous, ...nodes]));
  }
  return { importBatch, workspaceNodes, scene, initialViewport, opened, title, setTitle, notes, setNotes, list, offset, browse, busy, status, dirty,
    open, create, save, destroy, removed, remove: (id: string) => setRemoved([...removed, id]),
    changed: () => { if (!restoring.current && opened) setViewDirty(true); } };
}
