import type { StylesheetJson } from 'cytoscape';
import type { GraphKind } from './graphTypes';

export const producers: Record<string, [string, string, string?]> = {
  alert: ['Suricata', '#A78BFA', 'Alert'],
  dns: ['Suricata', '#A78BFA'],
  flow: ['Suricata', '#A78BFA', 'Flow'],
  ssh_login_accepted: ['OpenSSH', '#60A5FA', 'SSH Login'],
  user_auth: ['Linux Audit', '#F472B6', 'User Auth'],
  user_acct: ['Linux Audit', '#F472B6'],
  user_start: ['Linux Audit', '#F472B6', 'Session Start'],
  http_request: ['Apache Access', '#EAB308'],
};

export const nodeColors: Record<GraphKind, string> = {
  Event: '#3b82f6', Account: '#a78bfa', IPAddress: '#22d3ee', Device: '#4ade80', Domain: '#fb923c', URL: '#f472b6',
};

export function graphStyles(theme: 'dark' | 'light', grouped = false, exploreStyle = false): StylesheetJson {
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
    ...(exploreStyle ? [
      { selector: 'node', style: { shape: 'round-rectangle', width: 100, height: 42,
        'background-color': dark ? '#172337' : '#e9f9f3', 'border-color': 'data(accent)',
        'text-valign': 'center', 'text-margin-y': 0, 'text-max-width': '92px',
        'text-background-opacity': 0 } },
      { selector: 'node[kind = "Event"]', style: { shape: 'ellipse', width: 66, height: 66,
        'background-color': dark ? '#1b233a' : '#eef2ff', 'text-max-width': '58px' } },
      { selector: 'edge', style: { opacity: 0.85, width: 1.5 } },
    ] satisfies StylesheetJson : []),
    ...(grouped ? [
      { selector: 'node', style: {
        width: 116, height: 62, shape: 'round-rectangle', 'text-valign': 'center',
        'text-margin-y': -12, 'text-wrap': 'wrap', 'text-max-width': '100px', 'font-size': 13,
        'background-color': dark ? '#172337' : '#e9f9f3',
        'border-color': 'data(accent)', 'text-background-opacity': 0,
        'background-image': 'data(countImage)', 'background-width': 102,
        'background-height': 23, 'background-position-y': '78%',
      } },
      { selector: 'node[kind = "Event"]', style: {
        width: 104, height: 104, shape: 'ellipse', 'text-max-width': '86px',
        'border-color': 'data(accent)', 'background-color': dark ? '#1b233a' : '#f2edff',
      } },
    ] satisfies StylesheetJson : []),
    { selector: 'node.timeline-node', style: { label: 'data(timelineLabel)', 'text-wrap': 'wrap', 'text-max-width': '136px' } },
    { selector: 'edge', style: {
      width: 1, opacity: 0.62, 'curve-style': 'bezier', 'line-color': edge, 'target-arrow-color': edge, 'target-arrow-shape': 'triangle',
      label: '', 'font-size': 8, color: label, 'text-rotation': 'autorotate',
      'text-background-color': background, 'text-background-opacity': 0.94, 'text-background-padding': '2px',
    } },
    { selector: 'edge.graph-label', style: { label: 'data(label)' } },
    ...(grouped ? [
      { selector: 'edge', style: { width: 2, opacity: 0.86, 'control-point-step-size': 45, 'font-size': 11 } },
    ] satisfies StylesheetJson : []),
    { selector: 'node.graph-no-label', style: { label: '' } },
    { selector: '.graph-dim', style: { opacity: 0.15 } },
    { selector: 'node.graph-hover', style: { 'border-width': 3, opacity: 1 } },
    { selector: 'node.graph-active', style: { 'border-color': dark ? '#f8fafc' : '#172554', 'border-width': 3 } },
    { selector: 'edge[?overlay]', style: {
      'line-style': 'dashed', 'target-arrow-shape': 'vee', label: 'data(label)', width: 2,
    } },
    { selector: 'edge.graph-active, edge.graph-neighbor', style: {
      width: 1.8, opacity: 1, 'line-color': dark ? '#38bdf8' : '#036994', 'target-arrow-color': dark ? '#38bdf8' : '#036994',
    } },
  ];
}
