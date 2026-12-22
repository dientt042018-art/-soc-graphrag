import cytoscape, { type Core, type CoseLayoutOptions } from 'cytoscape';
import { useEffect, useEffectEvent, useImperativeHandle, useRef, type Ref } from 'react';
import { graphStyles } from './graphStyles';
import { nodeSize, timelineLabel, timelinePositions } from './graphLayouts';
import type { GraphCanvasEdge, GraphCanvasNode, GraphControls, GraphLayout, GraphSelection } from './graphTypes';

function fit(graph: Core) {
  if (graph.nodes().length === 0) return;
  graph.fit(undefined, 46);
  if (graph.zoom() > 1.35) {
    graph.zoom(1.35);
    graph.center();
  }
}

function arrange(graph: Core, layout: GraphLayout, nodes: GraphCanvasNode[], edges: GraphCanvasEdge[], initial: boolean) {
  if (graph.nodes().length === 0) return;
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

export function GraphCanvas({ nodes, edges, selected, onSelect, mode, controls, layout, labels, revision }: {
  nodes: GraphCanvasNode[]; edges: GraphCanvasEdge[]; selected: GraphSelection | null;
  onSelect: (selection: GraphSelection | null) => void; mode: 'dark' | 'light'; controls: Ref<GraphControls>;
  layout: GraphLayout; labels: boolean; revision: number;
}) {
  const container = useRef<HTMLDivElement>(null);
  const instance = useRef<Core | null>(null);
  const applied = useRef<{ layout: GraphLayout; revision: number } | null>(null);
  const select = useEffectEvent(onSelect);
  const labelVisibility = useEffectEvent(() => {
    const graph = instance.current;
    if (!graph) return;
    const near = graph.zoom() >= (layout === 'entity' ? 0.82 : 0.56);
    const edgeZoom = graph.zoom() >= (layout === 'entity' ? 1.02 : 1.18);
    graph.batch(() => {
      graph.nodes().forEach(node => { node.toggleClass('graph-no-label',
        !labels || (layout === 'entity' && node.data('kind') === 'Event' &&
          !near && !node.hasClass('graph-active') && !node.hasClass('graph-neighbor'))); });
      graph.edges().forEach(edge => { edge.toggleClass('graph-label', labels &&
        (edgeZoom || edge.hasClass('graph-active') || edge.hasClass('graph-neighbor'))); });
    });
  });
  useImperativeHandle(controls, () => ({
    fit: () => { if (instance.current) fit(instance.current); },
    layout: () => { if (instance.current) arrange(instance.current, layout, nodes, edges, true); },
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
  }), [layout, nodes, edges]);

  useEffect(() => {
    if (!container.current) return;
    const graph = cytoscape({
      container: container.current, elements: [], minZoom: 0.005, maxZoom: 3.5,
      boxSelectionEnabled: false, autounselectify: true,
    });
    instance.current = graph;
    graph.on('tap', event => {
      if (event.target === graph) select(null);
      else select({ kind: event.target.isNode() ? 'node' : 'edge', id: event.target.id() });
    });
    graph.on('zoom', () => labelVisibility());
    const observer = new ResizeObserver(() => graph.resize());
    observer.observe(container.current);
    return () => {
      observer.disconnect();
      graph.destroy();
      instance.current = null;
      applied.current = null;
    };
  }, []);

  useEffect(() => { instance.current?.style(graphStyles(mode)).update(); }, [mode]);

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
      graph.add(missingNodes.map(data => ({ group: 'nodes', data: { ...data, size: nodeSize(data, 0), timelineLabel: timelineLabel(data) } })));
      graph.add(missingEdges.map(data => ({ group: 'edges', data })));
      for (const node of nodes) {
        const item = graph.getElementById(node.id);
        item.data('size', nodeSize(node, item.degree()));
        item.toggleClass('timeline-node', layout === 'timeline');
      }
    });
    if (needsLayout || (layout === 'timeline' && missingNodes.length)) {
      arrange(graph, layout, nodes, edges, needsLayout);
    } else if (missingNodes.length) {
      const fresh = new Set(missingNodes.map(row => row.id));
      missingNodes.forEach((row, i) => {
        const node = graph.getElementById(row.id);
        const peer = node.neighborhood().nodes().filter(item => !fresh.has(item.id()))[0];
        const anchor = peer ? peer.position() : graph.extent();
        const x = 'x' in anchor ? anchor.x : (anchor.x1 + anchor.x2) / 2;
        const y = 'y' in anchor ? anchor.y : (anchor.y1 + anchor.y2) / 2;
        const angle = i * 2.399963;
        const radius = 55 + Math.sqrt(i) * 22;
        const destination = { x: x + Math.cos(angle) * radius, y: y + Math.sin(angle) * radius };
        if (globalThis.matchMedia('(prefers-reduced-motion: reduce)').matches) node.position(destination);
        else {
          node.position({ x, y });
          node.animate({ position: destination }, { duration: 220 });
        }
      });
    }
  }, [nodes, edges, layout, revision]);

  useEffect(() => {
    const graph = instance.current;
    if (!graph) return;
    graph.batch(() => {
      graph.elements().removeClass('graph-active graph-neighbor graph-dim');
      const element = selected ? graph.getElementById(selected.id) : graph.collection();
      if (element.nonempty()) {
        const nearby = element.nodes().nonempty() ? element.nodes().closedNeighborhood() :
          element.union(element.edges().connectedNodes());
        graph.elements().not(nearby).addClass('graph-dim');
        nearby.not(element).addClass('graph-neighbor');
        element.addClass('graph-active');
      }
    });
    labelVisibility();
  }, [selected, nodes, edges, labels, layout]);

  return <div ref={container} className="kg-canvas" role="img" aria-label="Đồ thị sự kiện và thực thể" />;
}
