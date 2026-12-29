import { requestJson } from '../../shared/api/client';
import type { EntityNode, EventNode, GraphRelationship } from '../../shared/api/explorer.api';
import type { GraphLayout, GraphPosition } from '../../shared/components/graph/graphTypes';
import type { Overlay } from './graphState';

export type Metadata = { id: string; title: string; revision: number };
export type SavedNote = { id: string; subject: string | null; text: string };
export type SavedView = { timeline: boolean; layout: GraphLayout; labels: boolean; timezone: string;
  window?: number[] | null; pan?: GraphPosition; zoom?: number };
export type OpenGraph = Metadata & { events: EventNode[]; entities: EntityNode[]; relationships: GraphRelationship[];
  overlays: Overlay[]; notes: SavedNote[]; view: Partial<SavedView>; positions: Record<string, GraphPosition>;
  workspace_nodes?: string[];
  coverage: Record<string, number>; pending: { id: string; status: string }[]; missing_links: number };

const base = '/api/explorer/investigations';
export function investigation<T>(suffix = '', method = 'GET', body?: unknown, signal?: AbortSignal) {
  return requestJson<T>(`${base}${suffix}`, { method, body, sameOrigin: true, signal, cache: 'no-store' });
}

export type EvidenceBatch = Pick<OpenGraph, 'events' | 'entities' | 'relationships' | 'overlays'> & { import_id: string };
