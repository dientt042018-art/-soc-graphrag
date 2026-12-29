import type { EntityType } from '../../api/explorer.api';

export type GraphKind = 'Event' | EntityType;
export type GraphLayout = 'entity' | 'timeline';
export type GraphCanvasNode = { id: string; label: string; kind: GraphKind; time?: number;
  producer?: string; accent?: string; countLabel?: string };
export type GraphCanvasEdge = { overlay?: boolean; id: string; source: string; target: string; label: string };
export type GraphSelection = { kind: 'node' | 'edge'; id: string };
export type GraphPosition = { x: number; y: number };
export type GraphViewport = { positions: Record<string, GraphPosition>; pan: GraphPosition; zoom: number };
export type GraphControls = { fit: () => void; layout: () => void; zoom: (factor: number) => void; focus: (id: string) => void; snapshot: () => GraphViewport | undefined };
