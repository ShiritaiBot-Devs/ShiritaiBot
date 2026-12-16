import {
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
  type PointerEvent,
  type Ref,
} from "react";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import type { ApiClient } from "../../../api/client";
import type { MemoryGraph, MemoryStar } from "../../../api/types";
import {
  drawField,
  initialView,
  type layout,
  type Projected,
} from "./starField";

export interface CameraControls {
  zoom: (factor: number) => void;
  reset: () => void;
  focusStar: (id: string) => void;
}

function Preview({
  star,
  client,
  profile,
  left,
}: {
  star: MemoryStar;
  client: ApiClient;
  profile: string;
  left: boolean;
}) {
  const { t } = useTranslation("memory");
  const [ready, setReady] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setReady(true), 280);
    return () => window.clearTimeout(timer);
  }, []);
  const detail = useQuery({
    queryKey: ["memory-detail", profile, star.id],
    queryFn: () => client.memory(star.id, profile),
    enabled: ready,
    staleTime: 60000,
    retry: false,
  });
  const evidence = detail.data?.evidence?.[0];
  return (
    <div className="star-preview" data-left={left}>
      <small>
        {t(`kinds.${star.type}`)} · {star.id}
      </small>
      <strong>{star.text}</strong>
      {evidence && (
        <blockquote>
          {evidence.quote}
          <small>
            {t("evidenceSource", {
              source: evidence.source,
              recorded: evidence.recorded,
            })}
          </small>
        </blockquote>
      )}
      {detail.data?.summary && <p>{detail.data.summary}</p>}
    </div>
  );
}

export function StarCanvas({
  client,
  profile,
  positions,
  nodes,
  edges,
  effects,
  matches,
  selected,
  onSelect,
  controls,
}: {
  client: ApiClient;
  profile: string;
  positions: ReturnType<typeof layout>;
  nodes: MemoryStar[];
  edges: MemoryGraph["edges"];
  effects: boolean;
  matches: Set<string> | null;
  selected: string;
  onSelect: (id: string) => void;
  controls: Ref<CameraControls>;
}) {
  const { t } = useTranslation("memory");
  const canvas = useRef<HTMLCanvasElement>(null);
  const view = useRef(initialView());
  const projected = useRef<Projected[]>([]);
  const requestDraw = useRef(() => {});
  const pointers = useRef(new Map<number, { left: number; top: number }>());
  const dragged = useRef(false);
  const [hover, setHover] = useState<Projected>();
  const active = hover?.star.id || selected;
  useEffect(() => {
    if (!selected) setHover(undefined);
  }, [selected]);

  function zoom(factor: number) {
    view.current.zoom = Math.min(8, Math.max(0.35, view.current.zoom * factor));
    setHover(undefined);
    requestDraw.current();
  }
  useImperativeHandle(
    controls,
    () => ({
      zoom,
      reset() {
        view.current = initialView();
        setHover(undefined);
        requestDraw.current();
      },
      focusStar(id) {
        const point = positions.get(id);
        if (!point) return;
        Object.assign(view.current, {
          target: point,
          zoom: 2.4,
          left: 0,
          top: 0,
        });
        setHover(undefined);
        requestDraw.current();
      },
    }),
    [positions],
  );

  useEffect(() => {
    const element = canvas.current!;
    let frame = 0;
    function schedule() {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        projected.current = drawField(
          element,
          view.current,
          positions,
          nodes,
          edges,
          matches,
          active,
          effects,
        );
      });
    }
    requestDraw.current = schedule;
    const observer = new ResizeObserver(schedule);
    observer.observe(element);
    schedule();
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [positions, nodes, edges, matches, active, effects]);

  useEffect(() => {
    const element = canvas.current!;
    function wheel(event: WheelEvent) {
      event.preventDefault();
      zoom(Math.exp(-event.deltaY * 0.0015));
    }
    element.addEventListener("wheel", wheel, { passive: false });
    return () => element.removeEventListener("wheel", wheel);
  }, []);

  function pick(event: PointerEvent<HTMLCanvasElement>) {
    const bounds = event.currentTarget.getBoundingClientRect();
    let best: Projected | undefined;
    let distance = event.pointerType === "touch" ? 20 : 10;
    for (const item of projected.current) {
      const delta =
        Math.hypot(
          item.point.x - event.clientX + bounds.left,
          item.point.y - event.clientY + bounds.top,
        ) - item.radius;
      if (delta <= distance) {
        distance = delta;
        best = item;
      }
    }
    return best;
  }
  function move(horizontal: number, vertical: number, pan: boolean) {
    const camera = view.current;
    if (pan) {
      camera.left += horizontal;
      camera.top += vertical;
    } else {
      camera.yaw += horizontal * 0.008;
      camera.pitch -= vertical * 0.008;
    }
    setHover(undefined);
    requestDraw.current();
  }
  function pointerMove(event: PointerEvent<HTMLCanvasElement>) {
    const previous = pointers.current.get(event.pointerId);
    if (!previous) {
      if (event.pointerType !== "touch") setHover(pick(event));
      return;
    }
    const horizontal = event.clientX - previous.left,
      vertical = event.clientY - previous.top;
    const other = [...pointers.current.values()].find(
      (point) => point !== previous,
    );
    if (!dragged.current && !other && Math.hypot(horizontal, vertical) < 4)
      return;
    dragged.current = true;
    if (other) {
      const before = Math.hypot(
        previous.left - other.left,
        previous.top - other.top,
      );
      const after = Math.hypot(
        event.clientX - other.left,
        event.clientY - other.top,
      );
      if (before > 0 && after > 0) zoom(after / before);
      move(horizontal / 2, vertical / 2, true);
    } else move(horizontal, vertical, event.shiftKey || event.buttons !== 1);
    pointers.current.set(event.pointerId, {
      left: event.clientX,
      top: event.clientY,
    });
  }
  return (
    <>
      <canvas
        ref={canvas}
        tabIndex={0}
        aria-label={t("graph.canvas")}
        data-hover={!!hover}
        onContextMenu={(event) => event.preventDefault()}
        onPointerDown={(event) => {
          event.currentTarget.setPointerCapture(event.pointerId);
          pointers.current.set(event.pointerId, {
            left: event.clientX,
            top: event.clientY,
          });
          dragged.current = pointers.current.size > 1;
        }}
        onPointerMove={pointerMove}
        onPointerLeave={(event) => {
          if (event.pointerType !== "touch") setHover(undefined);
        }}
        onLostPointerCapture={(event) =>
          pointers.current.delete(event.pointerId)
        }
        onPointerUp={(event) => {
          pointers.current.delete(event.pointerId);
          if (!dragged.current && event.button === 0) {
            const hit = pick(event);
            if (event.pointerType === "touch") setHover(hit);
            onSelect(hit?.star.id ?? "");
          }
        }}
        onKeyDown={(event) => {
          const horizontal =
            event.key === "ArrowLeft" ? -1 : event.key === "ArrowRight" ? 1 : 0;
          const vertical =
            event.key === "ArrowUp" ? -1 : event.key === "ArrowDown" ? 1 : 0;
          if (horizontal || vertical)
            move(horizontal * 25, vertical * 25, event.shiftKey);
          else if (event.key === "+" || event.key === "=") zoom(1.25);
          else if (event.key === "-") zoom(0.8);
          else if (event.key === "Escape") {
            setHover(undefined);
            onSelect("");
          } else return;
          event.preventDefault();
        }}
      />
      {hover && (
        <Preview
          key={hover.star.id}
          star={hover.star}
          client={client}
          profile={profile}
          left={hover.point.x > (canvas.current?.clientWidth ?? 0) / 2}
        />
      )}
    </>
  );
}
