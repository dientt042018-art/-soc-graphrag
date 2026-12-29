import cytoscape, { type Core, type CoseLayoutOptions, type NodeSingular } from 'cytoscape';
import { useEffect, useEffectEvent, useImperativeHandle, useRef, type Ref } from 'react';
import { graphStyles } from './graphStyles';
import { nodeSize, timelineLabel, timelinePositions } from './graphLayouts';
import type { GraphCanvasEdge, GraphCanvasNode, GraphControls, GraphLayout, GraphSelection, GraphViewport } from './graphTypes';

function fit(graph: Core, padding = 46) {
  if (graph.nodes().length === 0 || graph.width() <= 0 || graph.height() <= 0) return;
  graph.fit(undefined, padding);
  if (graph.zoom() > 1.35) {
    graph.zoom(1.35);
    graph.center();
  }
}

function separate(node: NodeSingular) {
  const origin = node.position();
  const peers = [...node.cy().nodes()].filter(peer => peer.id() !== node.id() && peer.visible());
  let position = origin;
  for (let index = 1; peers.some(peer =>
    Math.abs(position.x - peer.position('x')) < (node.outerWidth() + peer.outerWidth()) / 2 + 12 &&
    Math.abs(position.y - peer.position('y')) < (node.outerHeight() + peer.outerHeight()) / 2 + 12
  ); index++) {
    const radius = 16 * Math.sqrt(index);
    position = { x: origin.x + radius * Math.cos(index * 2.4), y: origin.y + radius * Math.sin(index * 2.4) };
  }
  node.position(position);
}

function groupCount(label: string) {
  const canvas = document.createElement('canvas');
  canvas.width = 220;
  canvas.height = 50;
  const ctx = canvas.getContext('2d');
  if (!ctx) return 'none';
  ctx.fillStyle = '#64748b';
  ctx.font = 'bold 38px system-ui';
  ctx.textAlign = 'center';
  ctx.fillText(label, 110, 39, 215);
  return canvas.toDataURL();
}

function arrange(graph: Core, layout: GraphLayout, nodes: GraphCanvasNode[], edges: GraphCanvasEdge[], initial: boolean, grouped = false, eventPreview = false) {
  if (graph.nodes().length === 0) return;
  if (eventPreview) {
    const ring = nodes.filter(node => node.kind !== 'Event');
    const radius = Math.max(130, ring.length * 140 / (2 * Math.PI));
    const positions = Object.fromEntries(nodes.map(node => {
      const angle = 2 * Math.PI * ring.indexOf(node) / Math.max(1, ring.length) - Math.PI / 2;
      return [node.id, node.kind === 'Event' ? { x: 0, y: 0 }
        : { x: radius * Math.cos(angle), y: radius * Math.sin(angle) }];
    }));
    graph.layout({ name: 'preset', positions, fit: false }).run();
    fit(graph, 16);
    return;
  }
  if (grouped) {
    const auth = (node: GraphCanvasNode) => node.producer === 'OpenSSH' || node.producer === 'Linux Audit';
    const entities = nodes.filter(node => node.kind !== 'Event');
    const rank = new Map(entities.map((node, index) => [node.id, index]));
    const neighbors = new Map<string, number[]>();
    for (const edge of edges) {
      neighbors.set(edge.source, [...(neighbors.get(edge.source) ?? []), rank.get(edge.target) ?? 0]);
    }
    const order = (id: string) => {
      const positions = neighbors.get(id) ?? [];
      return positions.reduce((sum, value) => sum + value, 0) / (positions.length || 1);
    };
    const bands = [nodes.filter(auth), entities, nodes.filter(node => node.kind === 'Event' && !auth(node))];
    const columns = Math.max(2, Math.min(8, Math.floor(graph.width() / 134)));
    const positions: Record<string, { x: number; y: number }> = {};
    let y = 0;
    for (const band of bands) {
      band.sort((a, b) => order(a.id) - order(b.id) || a.id.localeCompare(b.id));
      for (let start = 0; start < band.length; start += columns) {
        const row = band.slice(start, start + columns);
        row.forEach((node, index) => {
          const element = graph.getElementById(node.id);
          const direction = index % 2 === 0 ? -1 : 1;
          const fraction = (axis: string) => {
            let hash = 0;
            for (const char of node.id + axis) hash = (Math.imul(hash, 31) + char.charCodeAt(0)) >>> 0;
            return 0.10 + (hash % 101) / 1000;
          };
          positions[node.id] = {
            x: (index - (row.length - 1) / 2) * 168 + direction * element.width() * fraction('x'),
            y: y + direction * element.height() * fraction('y'),
          };
        });
        y += 144;
      }
    }
    graph.layout({ name: 'preset', positions, fit: false }).run();
    fit(graph);
    return;
  }
  const animate = !globalThis.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (layout === 'timeline') {
    const positions = timelinePositions(nodes, edges);
    graph.layout({
      name: 'preset', positions: Object.fromEntries(positions),
      animate: animate && !initial, animationDuration: 220, fit: false,
      stop: initial ? () => {
        fit(graph);
        if (graph.zoom() < 0.68) {
          const earliest = [...graph.nodes('[kind = "Event"]')].sort((a, b) =>
            a.position('y') - b.position('y') || a.position('x') - b.position('x'))[0];
          if (earliest) {
            const position = earliest.position();
            graph.viewport({
              zoom: 0.68,
              pan: { x: 64 - position.x * 0.68, y: graph.height() * 0.68 - position.y * 0.68 },
            });
          }
        }
      } : undefined,
    }).run();
  } else {
    // Cytoscape supports end-only animation, but its COSE declaration only lists boolean.
    const large = nodes.length >= 450;
    const options = {
      name: 'cose', animate: animate ? 'end' : false, animationDuration: 260, fit: false,
      randomize: true, numIter: large ? 100 : 520, componentSpacing: 95, nodeOverlap: 16,
      initialTemp: large ? 150 : 1000, coolingFactor: large ? 0.96 : 0.99,
      nodeRepulsion: () => 2300, idealEdgeLength: () => 65, gravity: 0.22,
      stop: initial ? () => fit(graph) : undefined,
    } satisfies Omit<CoseLayoutOptions, 'animate'> & { animate: 'end' | false };
    graph.layout(options as CoseLayoutOptions).run();
  }
}

export function GraphCanvas({ nodes, edges, selected, selectedIds, onSelect, mode, controls, layout, labels, revision, grouped = false, motion = false, exploreStyle = false, eventPreview = false, onViewChange, initialViewport }: {
  nodes: GraphCanvasNode[]; edges: GraphCanvasEdge[]; selected: GraphSelection | null;
  initialViewport?: Partial<GraphViewport>;
  onViewChange?: () => void;
  selectedIds?: ReadonlySet<string>; onSelect: (selection: GraphSelection | null, additive?: boolean) => void; mode: 'dark' | 'light'; controls: Ref<GraphControls>;
  layout: GraphLayout; labels: boolean; revision: number; grouped?: boolean; motion?: boolean; exploreStyle?: boolean; eventPreview?: boolean;
}) {
  const container = useRef<HTMLDivElement>(null);
  const instance = useRef<Core | null>(null);
  const restored = useRef<typeof initialViewport>(undefined);
  const applied = useRef<{ layout: GraphLayout; revision: number } | null>(null);
  const select = useEffectEvent(onSelect);
  const labelVisibility = useEffectEvent(() => {
    const graph = instance.current;
    if (!graph) return;
    const near = graph.zoom() >= (layout === 'entity' ? (exploreStyle ? 0.38 : 0.82) : 0.56);
    const edgeZoom = graph.zoom() >= (layout === 'entity' ? 1.02 : 1.18);
    graph.batch(() => {
      graph.nodes().forEach(node => { node.toggleClass('graph-no-label',
        !grouped && !eventPreview && (!labels || (layout === 'entity' && node.data('kind') === 'Event' &&
          !near && !node.hasClass('graph-active') && !node.hasClass('graph-neighbor')))); });
      graph.edges().forEach(edge => { edge.toggleClass('graph-label', eventPreview || (grouped
        ? labels || edge.hasClass('graph-active')
        : labels && (edgeZoom || edge.hasClass('graph-active') || edge.hasClass('graph-neighbor')))); });
    });
  });
  const viewChanged = useEffectEvent(() => onViewChange?.());
  useImperativeHandle(controls, () => ({
    snapshot: () => {
      const graph = instance.current;
      if (!graph) return;
      return { positions: Object.fromEntries(graph.nodes().map(node => [node.id(), node.position()])),
        pan: graph.pan(), zoom: graph.zoom() };
    },
    fit: () => { if (instance.current) fit(instance.current, eventPreview ? 16 : 46); },
    layout: () => { if (instance.current) arrange(instance.current, layout, nodes, edges, true, grouped, eventPreview); },
    focus: id => {
      const graph = instance.current;
      const target = graph?.getElementById(id);
      if (graph && target?.nonempty()) {
        graph.zoom(Math.max(0.8, graph.zoom()));
        graph.center(target);
      }
    },
    zoom: factor => {
      const graph = instance.current;
      if (graph) graph.zoom({
        level: graph.zoom() * factor,
        renderedPosition: { x: graph.width() / 2, y: graph.height() / 2 },
      });
    },
  }), [layout, nodes, edges, grouped, eventPreview]);

  useEffect(() => {
    if (!container.current) return;
    const graph = cytoscape({
      container: container.current, elements: [], minZoom: 0.005, maxZoom: 3.5,
      boxSelectionEnabled: false, autounselectify: true,
    });
    graph.on('dragfree pan zoom layoutstop', () => viewChanged());
    instance.current = graph;
    graph.on('tap', event => {
      if (event.target === graph) select(null);
      else select({ kind: event.target.isNode() ? 'node' : 'edge', id: event.target.id() }, Boolean(event.originalEvent?.ctrlKey || event.originalEvent?.metaKey || event.originalEvent?.shiftKey));
    });
    graph.on('zoom', () => labelVisibility());
    if (grouped) {
      graph.on('mouseover', 'node', event => event.target.addClass('graph-hover'));
      graph.on('mouseout', 'node', event => event.target.removeClass('graph-hover'));
    }
    const observer = new ResizeObserver(() => {
      graph.resize();
      if (grouped || eventPreview) fit(graph, eventPreview ? 16 : 46);
    });
    observer.observe(container.current);
    return () => {
      observer.disconnect();
      graph.destroy();
      instance.current = null;
      applied.current = null;
      restored.current = undefined;
    };
  }, [grouped, eventPreview]);

  useEffect(() => { instance.current?.style(graphStyles(mode, grouped, exploreStyle)).update(); }, [mode, grouped, exploreStyle]);

  useEffect(() => {
    const graph = instance.current;
    if (!graph) return;
    const previous = applied.current;
    applied.current = { layout, revision };
    const needsLayout = !previous || previous.revision !== revision || previous.layout !== layout;
    const desired = new Set([...nodes.map(node => node.id), ...edges.map(edge => edge.id)]);
    const missingNodes = nodes.filter(node => graph.getElementById(node.id).empty());
    const missingEdges = edges.filter(edge => graph.getElementById(edge.id).empty());
    graph.batch(() => {
      graph.elements().filter(element => !desired.has(element.id())).remove();
      graph.add(missingNodes.map(data => ({ group: 'nodes', data: { ...data,
        countImage: grouped && data.countLabel ? groupCount(data.countLabel) : undefined,
        size: nodeSize(data, 0), timelineLabel: timelineLabel(data) } })));
      graph.add(missingEdges.map(data => ({ group: 'edges', data })));
      for (const node of nodes) {
        const item = graph.getElementById(node.id);
        item.data('size', nodeSize(node, item.degree()));
        item.toggleClass('timeline-node', layout === 'timeline');
      }
    });
    if (initialViewport && restored.current !== initialViewport) {
      restored.current = initialViewport;
      graph.stop(true);
      graph.nodes().stop(true);
      graph.batch(() => {
        for (const [id, pos] of Object.entries(initialViewport.positions ?? {})) {
          graph.getElementById(id).position(pos);
        }
        if (initialViewport.zoom != null) graph.zoom(initialViewport.zoom);
        if (initialViewport.pan) graph.pan(initialViewport.pan);
      });
    } else if (needsLayout || ((grouped || layout === 'timeline') && missingNodes.length)) {
      arrange(graph, layout, nodes, edges, needsLayout, grouped, eventPreview);
    } else if (missingNodes.length) {
      const fresh = new Set(missingNodes.map(row => row.id));
      const occupied = nodes.filter(node => !fresh.has(node.id)).map(node => ({ ...graph.getElementById(node.id).position() }));
      missingNodes.forEach((row, i) => {
        const node = graph.getElementById(row.id);
        const peer = node.neighborhood().nodes().filter(item => !fresh.has(item.id()))[0];
        const anchor = peer ? peer.position() : graph.extent();
        const x = 'x' in anchor ? anchor.x : (anchor.x1 + anchor.x2) / 2;
        const y = 'y' in anchor ? anchor.y : (anchor.y1 + anchor.y2) / 2;
        let slot = i;
        let destination: { x: number; y: number };
        do {
          const angle = slot * 2.399963;
          const radius = exploreStyle ? 104 + Math.sqrt(slot) * 48 : 55 + Math.sqrt(slot) * 22;
          destination = { x: x + Math.cos(angle) * radius, y: y + Math.sin(angle) * radius };
          slot++;
        } while (exploreStyle && occupied.some(point =>
          Math.hypot(point.x - destination.x, point.y - destination.y) < 96));
        occupied.push(destination);
        if (globalThis.matchMedia('(prefers-reduced-motion: reduce)').matches) node.position(destination);
        else {
          node.position({ x, y });
          node.animate({ position: destination }, { duration: 220 });
        }
      });
    }
  }, [nodes, edges, layout, revision, grouped, eventPreview, exploreStyle, initialViewport]);

  useEffect(() => {
    const graph = instance.current;
    if (!graph || !grouped) return;
    const points = [...graph.nodes()].map((node, index) => ({
      node, home: { ...node.position() }, angle: index * 2.399963,
      period: 8000 + (index * 1831 % 7001), amplitude: 5 + (index * 7 % 6),
      from: { ...node.position() }, elapsed: 1250, paused: false,
    }));
    let frame = 0;
    let last = 0;
    let time = 0;
    const release = (event: { target: NodeSingular }) => {
      if (!motion) { separate(event.target); return; }
      const point = points.find(item => item.node.id() === event.target.id());
      if (point) {
        separate(point.node);
        point.from = { ...point.node.position() };
        point.elapsed = 0;
      }
    };
    const tick = (now: number) => {
      const delta = last ? Math.min(now - last, 50) : 0;
      last = now;
      time += delta;
      graph.batch(() => {
        for (const point of points) {
          const { node, home, angle, period, amplitude } = point;
          if (node.grabbed() || node.hasClass('graph-active')) {
            point.paused = true;
            continue;
          }
          if (point.paused) {
            point.from = { ...node.position() };
            point.elapsed = 0;
            point.paused = false;
          }
          const { from } = point;
          point.elapsed = Math.min(1250, point.elapsed + delta);
          const blend = 1 - (1 - point.elapsed / 1250) ** 3;
          const phase = time * 2 * Math.PI / period + angle;
          const position = {
            x: from.x + (home.x + Math.sin(phase) * amplitude * Math.cos(angle) - from.x) * blend,
            y: from.y + (home.y + Math.sin(phase) * amplitude * Math.sin(angle) - from.y) * blend,
          };
          const blocked = points.some(({ node: peer }) => peer !== node &&
            Math.abs(position.x - peer.position('x')) < (node.outerWidth() + peer.outerWidth()) / 2 + 4 &&
            Math.abs(position.y - peer.position('y')) < (node.outerHeight() + peer.outerHeight()) / 2 + 4);
          if (!blocked) node.position(position);
        }
      });
      frame = requestAnimationFrame(tick);
    };
    const visibility = () => {
      cancelAnimationFrame(frame);
      last = 0;
      if (motion && !document.hidden) frame = requestAnimationFrame(tick);
    };
    graph.on('free', 'node', release);
    document.addEventListener('visibilitychange', visibility);
    visibility();
    return () => {
      cancelAnimationFrame(frame);
      document.removeEventListener('visibilitychange', visibility);
      graph.off('free', 'node', release);
    };
  }, [grouped, motion, nodes, edges, revision]);

  useEffect(() => {
    const graph = instance.current;
    if (!graph) return;
    graph.batch(() => {
      graph.elements().removeClass('graph-active graph-neighbor graph-dim');
      const element = selectedIds?.size ? graph.nodes().filter(node => selectedIds.has(node.id())) : selected ? graph.getElementById(selected.id) : graph.collection();
      if (element.nonempty()) {
        const nearby = element.nodes().nonempty() ? element.nodes().closedNeighborhood() :
          element.union(element.edges().connectedNodes());
        graph.elements().not(nearby).addClass('graph-dim');
        nearby.not(element).addClass('graph-neighbor');
        element.addClass('graph-active');
      }
    });
    labelVisibility();
  }, [selected, selectedIds, nodes, edges, labels, layout, exploreStyle, eventPreview]);

  return <div ref={container} className="kg-canvas" role="img" aria-label="Đồ thị sự kiện và thực thể" />;
}
