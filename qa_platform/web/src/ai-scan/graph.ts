/** 图谱数据契约与轻量力导向布局（纯函数，不依赖 Vue / DOM） */

export const GRAPH_W = 1200;
export const GRAPH_H = 760;

export type NodeType = 'menu' | 'view' | 'button' | 'control' | 'table' | 'action';

export interface GraphNode {
  id: string;
  label: string;
  type: NodeType;
  current?: boolean;
  meta?: string;
  status?: string;
  risk?: string;
  detail?: string;
  opensView?: string | null;
  viewKey?: string;
  x: number;
  y: number;
  vx: number;
  vy: number;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  type: 'contains' | 'opens' | 'hover';
}

export function makeNode(
  data: Omit<GraphNode, 'x' | 'y' | 'vx' | 'vy'>,
): GraphNode {
  return { ...data, x: 0, y: 0, vx: 0, vy: 0 };
}

/** 斥力 + 边弹簧 + 向心，固定迭代次数保证布局稳定 */
export function layoutGraph(nodes: GraphNode[], edges: GraphEdge[]): GraphNode[] {
  const count = nodes.length;
  if (count === 0) return nodes;
  const byId = new Map(nodes.map((n) => [n.id, n]));
  nodes.forEach((node, index) => {
    if (node.type === 'menu') {
      node.x = GRAPH_W / 2;
      node.y = GRAPH_H / 2;
    } else if (node.type === 'view') {
      const angle = (2 * Math.PI * index) / Math.max(1, count);
      const dialog = node.id.startsWith('view:action:');
      const radiusX = dialog ? 400 : 250;
      const radiusY = dialog ? 310 : 210;
      node.x = GRAPH_W / 2 + radiusX * Math.cos(angle);
      node.y = GRAPH_H / 2 + radiusY * Math.sin(angle);
    } else {
      const angle = 2 * Math.PI * index * 0.618;
      node.x = GRAPH_W / 2 + 330 * Math.cos(angle);
      node.y = GRAPH_H / 2 + 250 * Math.sin(angle);
    }
  });

  const iterations = 70;
  for (let step = 0; step < iterations; step += 1) {
    const cooling = 1 - step / iterations;
    for (let i = 0; i < count; i += 1) {
      for (let j = i + 1; j < count; j += 1) {
        const a = nodes[i];
        const b = nodes[j];
        let dx = a.x - b.x;
        let dy = a.y - b.y;
        let squared = dx * dx + dy * dy;
        if (squared < 1) {
          dx = (i - j) * 0.1 + 0.1;
          dy = 0.1;
          squared = dx * dx + dy * dy;
        }
        const dist = Math.sqrt(squared);
        const force = 3400 / squared;
        const fx = (dx / dist) * force;
        const fy = (dy / dist) * force;
        a.vx += fx; a.vy += fy;
        b.vx -= fx; b.vy -= fy;
      }
    }
    for (const edge of edges) {
      const a = byId.get(edge.source);
      const b = byId.get(edge.target);
      if (!a || !b) continue;
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const dist = Math.max(1, Math.hypot(dx, dy));
      const target = a.type === 'menu' ? 270 : edge.type === 'opens' ? 210 : 130;
      const force = (dist - target) * 0.02;
      const fx = (dx / dist) * force;
      const fy = (dy / dist) * force;
      a.vx += fx; a.vy += fy;
      b.vx -= fx; b.vy -= fy;
    }
    for (const node of nodes) {
      node.vx += (GRAPH_W / 2 - node.x) * 0.0006;
      node.vy += (GRAPH_H / 2 - node.y) * 0.0006;
      node.vx *= 0.82;
      node.vy *= 0.82;
      node.x += Math.max(-18, Math.min(18, node.vx * cooling));
      node.y += Math.max(-18, Math.min(18, node.vy * cooling));
      node.x = Math.max(30, Math.min(GRAPH_W - 30, node.x));
      node.y = Math.max(30, Math.min(GRAPH_H - 30, node.y));
    }
  }
  return nodes;
}
