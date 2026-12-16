import { Euler, Quaternion, Vector3 } from "three";
import type { MemoryGraph, MemoryStar } from "../../../api/types";

export const colors = { entity: "#ffcc79", fact: "#60eaff", event: "#c1a1ff" };
export const lines = {
  participant: colors.event,
  subject: colors.fact,
  similar: "#87ffd0",
  timeline: "#ffac7d",
};

function spiral(index: number, count: number) {
  const angle = index * 2.399963;
  const radius = Math.sqrt((index + 0.2) / count);
  return new Vector3(
    Math.cos(angle) * radius,
    Math.sin(angle * 7) * 0.28,
    Math.sin(angle) * radius,
  );
}

export function layout(graph: MemoryGraph) {
  const positions = new Map<string, Vector3>();
  const entities = graph.nodes.filter((node) => node.type === "entity");
  entities.forEach((node, index) =>
    positions.set(node.id, spiral(index, entities.length)),
  );
  const centers = new Map<string, Vector3[]>();
  for (const edge of graph.edges) {
    if (edge.type !== "participant" && edge.type !== "subject") continue;
    const parent = positions.get(edge.source);
    if (!parent) continue;
    const group = centers.get(edge.target) ?? [];
    group.push(parent);
    centers.set(edge.target, group);
  }
  graph.nodes.forEach((node, index) => {
    if (positions.has(node.id)) return;
    const offset = spiral(index, graph.nodes.length);
    const parents = centers.get(node.id);
    if (parents) {
      const center = parents
        .reduce((sum, point) => sum.add(point), new Vector3())
        .divideScalar(parents.length);
      offset
        .multiplyScalar(0.22 + 0.46 / Math.sqrt(entities.length))
        .addScaledVector(center, 0.82);
    }
    positions.set(node.id, offset);
  });
  const center = new Vector3();
  for (const point of positions.values()) center.add(point);
  center.divideScalar(positions.size);
  for (const point of positions.values()) point.sub(center);
  return positions;
}

export function initialView() {
  return {
    pitch: -0.7,
    yaw: -0.35,
    zoom: 1,
    left: 0,
    top: 0,
    target: new Vector3(),
  };
}

function glow(color: string) {
  const image = document.createElement("canvas");
  image.width = image.height = 96;
  const context = image.getContext("2d")!;
  const gradient = context.createRadialGradient(48, 48, 0, 48, 48, 48);
  gradient.addColorStop(0, "white");
  gradient.addColorStop(0.1, "white");
  gradient.addColorStop(0.16, color);
  gradient.addColorStop(0.24, color + "80");
  gradient.addColorStop(0.52, color + "26");
  gradient.addColorStop(1, color + "00");
  context.fillStyle = gradient;
  context.fillRect(0, 0, 96, 96);
  return image;
}

const sprites = {
  entity: glow(colors.entity),
  fact: glow(colors.fact),
  event: glow(colors.event),
};

export type Projected = { star: MemoryStar; point: Vector3; radius: number };

export function drawField(
  canvas: HTMLCanvasElement,
  view: ReturnType<typeof initialView>,
  positions: Map<string, Vector3>,
  nodes: MemoryStar[],
  edges: MemoryGraph["edges"],
  matches: Set<string> | null,
  active: string,
  effects: boolean,
) {
  const width = canvas.clientWidth,
    height = canvas.clientHeight;
  const dense = nodes.length > Math.min(650, (width * height) / 320);
  const detail = dense
    ? Math.min(0.72, Math.sqrt((width * height) / nodes.length) / 21)
    : 1;
  const ratio = Math.min(devicePixelRatio, dense ? 1.25 : 2);
  if (
    canvas.width !== Math.round(width * ratio) ||
    canvas.height !== Math.round(height * ratio)
  ) {
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
  }
  const context = canvas.getContext("2d")!;
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.clearRect(0, 0, width, height);
  const rotation = new Quaternion().setFromEuler(
    new Euler(view.pitch, view.yaw, 0),
  );
  const scale = Math.min(width * 0.39, height * 0.49) * view.zoom;
  const points = new Map<string, Projected>();
  for (const star of nodes) {
    const point = positions
      .get(star.id)!
      .clone()
      .sub(view.target)
      .applyQuaternion(rotation);
    const perspective = 4 / (4 - point.z);
    point.x = width / 2 + view.left + point.x * perspective * scale;
    point.y = height / 2 + view.top + point.y * perspective * scale;
    const size =
      (star.type === "entity" ? 5 : 2) +
      Math.min(3, Math.log2(1 + star.weight) * 0.6);
    const radius = Math.max(
      0.85,
      size * perspective * Math.min(1.45, Math.sqrt(view.zoom)) * detail,
    );
    points.set(star.id, { star, point, radius });
  }
  if (effects) {
    context.fillStyle = "#c4e4ff";
    for (let index = 1; index < (dense ? 190 : 720); index++) {
      context.globalAlpha = 0.11 + (index % 7) * 0.055;
      const left =
        Math.abs(Math.sin(index * 348.2) * 1e4 + view.yaw * 12) % width;
      const top =
        Math.abs(Math.sin(index * 77.1) * 1e4 + view.pitch * 12) % height;
      context.fillRect(left, top, 1, 1);
    }
  }
  const neighbors = new Set<string>();
  for (const edge of edges) {
    const start = points.get(edge.source)?.point,
      end = points.get(edge.target)?.point;
    if (!start || !end) continue;
    const connected = edge.source === active || edge.target === active;
    if (connected) {
      neighbors.add(edge.source);
      neighbors.add(edge.target);
    }
    if (
      dense &&
      !connected &&
      (edge.type === "similar" || edge.type === "timeline")
    )
      continue;
    context.globalAlpha = connected
      ? 0.9
      : active || matches
        ? 0.06
        : dense
          ? 0.12
          : 0.32;
    context.strokeStyle = lines[edge.type];
    context.lineWidth = connected ? 1.4 : 0.8;
    context.beginPath();
    context.moveTo(start.x, start.y);
    context.lineTo(end.x, end.y);
    context.stroke();
  }
  const projected = [...points.values()].sort(
    (first, second) => first.point.z - second.point.z,
  );
  const labels: Projected[] = [];
  for (const item of projected) {
    const { star, point, radius } = item;
    if (
      point.x < -50 ||
      point.y < -50 ||
      point.x > width + 50 ||
      point.y > height + 50
    )
      continue;
    const selected = star.id === active;
    const highlighted =
      selected || matches?.has(star.id) || neighbors.has(star.id);
    const bright = star.status === "confirmed" || star.status === "active";
    context.globalAlpha = highlighted
      ? 1
      : matches || active
        ? 0.28
        : Math.min(1, (bright ? 0.78 : 0.55) + star.weight * 0.045);
    if (effects && (!dense || highlighted || star.type === "entity")) {
      const extent = radius * 5.5;
      context.drawImage(
        sprites[star.type],
        point.x - extent,
        point.y - extent,
        extent * 2,
        extent * 2,
      );
    } else {
      context.fillStyle = colors[star.type];
      context.beginPath();
      context.arc(point.x, point.y, radius, 0, Math.PI * 2);
      context.fill();
    }
    if (selected || matches?.has(star.id)) {
      context.strokeStyle = selected ? "white" : colors[star.type];
      context.lineWidth = selected ? 2 : 1;
      context.beginPath();
      context.arc(point.x, point.y, radius + 5, 0, Math.PI * 2);
      context.stroke();
    }
    if (selected) labels.unshift(item);
    else if (
      matches ? highlighted : star.type === "entity" || nodes.length <= 12
    )
      labels.push(item);
  }
  context.globalAlpha = 1;
  context.font = "12px system-ui";
  context.lineWidth = 3;
  context.strokeStyle = "#090e20";
  context.fillStyle = "#edf7ff";
  const occupied: number[][] = [];
  for (const { star, point, radius } of labels) {
    const text =
      star.text.length > 16 ? star.text.slice(0, 15) + "…" : star.text;
    const length = context.measureText(text).width;
    const left =
      point.x + radius + 10 + length < width
        ? point.x + radius + 9
        : point.x - radius - length - 9;
    const top = point.y + 4;
    if (
      left < 0 ||
      top < 42 ||
      top > height - 6 ||
      occupied.some(
        ([start, end, baseline]) =>
          start < left + length + 8 &&
          end > left - 8 &&
          Math.abs(top - baseline) < 18,
      )
    )
      continue;
    context.strokeText(text, left, top);
    context.fillText(text, left, top);
    occupied.push([left, left + length, top]);
    if (occupied.length >= (dense ? 5 : 12)) break;
  }
  return projected;
}
