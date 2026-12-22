import type { StylesheetJson } from 'cytoscape';
import type { GraphKind } from './graphTypes';

export const nodeColors: Record<GraphKind, string> = {
  Event: '#3b82f6', Account: '#a78bfa', IPAddress: '#22d3ee', Device: '#4ade80', Domain: '#fb923c', URL: '#f472b6',
};

export function graphStyles(theme: 'dark' | 'light'): StylesheetJson {
  const dark = theme === 'dark';
  const label = dark ? '#e2e8f0' : '#14233a';
  const background = dark ? '#0a101b' : '#f4f7fb';
  const edge = dark ? '#8295b0' : '#546680';
  return [
    { selector: 'node', style: {
      width: 'data(size)', height: 'data(size)', label: 'data(label)', 'text-valign': 'bottom', 'text-margin-y': 6,
      'text-wrap': 'ellipsis', 'text-max-width': '120px', 'font-size': 11, color: label,
      'text-background-color': background, 'text-background-opacity': 0.9, 'text-background-padding': '2px',
      'border-width': 2, 'border-color': background,
    } },
    ...Object.entries(nodeColors).map(([kind, color]) => ({
      selector: `node[kind = "${kind}"]`, style: { 'background-color': color },
    })),
    { selector: 'node[kind = "Event"]', style: { shape: 'round-rectangle' } },
    { selector: 'node.timeline-node', style: { label: 'data(timelineLabel)', 'text-wrap': 'wrap', 'text-max-width': '136px' } },
    { selector: 'edge', style: {
      width: 1, opacity: 0.62, 'curve-style': 'bezier', 'line-color': edge, 'target-arrow-color': edge, 'target-arrow-shape': 'triangle',
      label: '', 'font-size': 8, color: label, 'text-rotation': 'autorotate',
      'text-background-color': background, 'text-background-opacity': 0.94, 'text-background-padding': '2px',
    } },
    { selector: 'edge.graph-label', style: { label: 'data(label)' } },
    { selector: 'node.graph-no-label', style: { label: '' } },
    { selector: '.graph-dim', style: { opacity: 0.15 } },
    { selector: 'node.graph-active', style: { 'border-color': dark ? '#f8fafc' : '#172554', 'border-width': 3 } },
    { selector: 'edge.graph-active, edge.graph-neighbor', style: {
      width: 1.8, opacity: 1, 'line-color': dark ? '#38bdf8' : '#036994', 'target-arrow-color': dark ? '#38bdf8' : '#036994',
    } },
  ];
}
