import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useInView, useReducedMotion } from "framer-motion";
import { PauseIcon, PlayIcon } from "@phosphor-icons/react";

export default function InferenceField({
  terms,
}: {
  terms: readonly string[];
}) {
  const host = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const elapsed = useRef(0);
  const visible = useInView(host, { amount: 0.1 });
  const reduced = useReducedMotion();
  const [paused, setPaused] = useState(false);
  const [tabVisible, setTabVisible] = useState(!document.hidden);
  const active = visible && tabVisible && !paused && !reduced;
  useEffect(() => {
    const update = () => setTabVisible(!document.hidden);
    document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, []);

  useLayoutEffect(() => {
    const element = canvas.current;
    const hero = host.current?.closest(".cobalt-hero");
    if (!element || !hero) return;
    const context = element.getContext("2d");
    const base = document.createElement("canvas");
    const ink = base.getContext("2d");
    if (!context || !ink) return;
    let width = 0,
      height = 0,
      frame = 0,
      previous = 0;
    let pointer: { x: number; y: number } | null = null;
    let streams: {
      words: { text: string; width: number; offset: number }[];
      length: number;
    }[] = [];
    const ramp = " .:-=+*#%@";
    const font = () =>
      `${width <= 700 ? 12 : 13}px "SFMono-Regular", Consolas, monospace`;
    const wave = (x: number, lane: number) => {
      const mobile = width <= 700;
      const top = mobile ? height - 350 : height * 0.14;
      const span = mobile ? 260 : height * 0.68;
      return (
        top +
        (span * (lane + 0.5)) / 4 +
        Math.sin(x / 170 + lane * 1.8) * (mobile ? 12 : 26)
      );
    };
    const paint = () => {
      context.clearRect(0, 0, width, height);
      context.drawImage(base, 0, 0, width, height);
      context.font = '12px "SFMono-Regular", Consolas, monospace';
      for (let lane = 0; lane < 4; lane++) {
        const x =
          ((elapsed.current / 38 + (lane * width) / 4) % (width + 160)) - 80;
        for (let cell = 0; cell < 14; cell++) {
          const at = Math.round((x + cell * 8) / 8) * 8;
          const y = Math.round(wave(at, lane) / 16) * 16;
          context.fillStyle = `rgba(25,94,211,${0.12 + cell / 35})`;
          context.fillText(cell % 3 === 0 ? "+" : "─", at, y);
        }
      }
      if (pointer) {
        context.fillStyle = "rgba(18,92,222,0.4)";
        for (let dx = -32; dx <= 32; dx += 8)
          for (let dy = -24; dy <= 24; dy += 16) {
            const x = Math.round((pointer.x + dx) / 8) * 8;
            const y = Math.round((pointer.y + dy) / 16) * 16;
            if ([0, 1, 2, 3].some((lane) => Math.abs(y - wave(x, lane)) < 42))
              context.fillText("+", x, y);
          }
      }
      context.font = font();
      streams.forEach((stream, lane) => {
        if (!stream.words.length) return;
        const shift =
          ((elapsed.current / 1000) * (width <= 700 ? 14 : 20) + lane * 97) %
          stream.length;
        for (
          let repeat = -1;
          repeat <= Math.ceil(width / stream.length);
          repeat++
        ) {
          for (const word of stream.words) {
            const x = word.offset + repeat * stream.length - shift;
            if (x > width || x + word.width < 0) continue;
            const y = wave(x + word.width / 2, lane);
            // Clear only the text footprint so names stay part of the field.
            context.clearRect(x - 5, y - 14, word.width + 10, 20);
            context.fillStyle = "#2868b8";
            context.fillText(word.text, x, y);
          }
        }
      });
    };
    const resize = () => {
      const bounds = element.getBoundingClientRect();
      width = Math.max(1, bounds.width);
      height = Math.max(1, bounds.height);
      const scale = Math.min(window.devicePixelRatio || 1, 2);
      element.width = base.width = Math.round(width * scale);
      element.height = base.height = Math.round(height * scale);
      context.setTransform(scale, 0, 0, scale, 0, 0);
      ink.setTransform(scale, 0, 0, scale, 0, 0);
      context.font = font();
      streams = Array.from({ length: 4 }, (_, lane) => {
        let length = 0;
        const words = terms
          .filter((_, index) => index % 4 === lane)
          .map((text) => {
            const word = {
              text,
              width: context.measureText(text).width,
              offset: length,
            };
            length += word.width + (width <= 700 ? 48 : 72);
            return word;
          });
        return { words, length };
      });
      ink.font = '12px "SFMono-Regular", Consolas, monospace';
      for (let x = 0; x < width; x += 8)
        for (let y = 0; y < height; y += 16) {
          const distance = Math.min(
            ...[0, 1, 2, 3].map((lane) => Math.abs(y - wave(x, lane))),
          );
          const noise =
            (Math.sin(x * 0.017 + y * 0.12) +
              Math.cos(x * 0.041 - y * 0.037) +
              2) /
            4;
          if (distance > 44 + noise * 32) continue;
          const strength =
            Math.max(0, 1 - distance / 80) * (0.18 + noise * 0.65);
          ink.fillStyle = `rgba(56,115,215,${strength * 0.48})`;
          ink.fillText(ramp[Math.min(9, Math.floor(strength * 10))], x, y);
        }
      paint();
    };
    const move = (event: Event) => {
      if (!active) return;
      const e = event as PointerEvent,
        bounds = element.getBoundingClientRect();
      pointer = { x: e.clientX - bounds.left, y: e.clientY - bounds.top };
    };
    const leave = () => {
      pointer = null;
    };
    const tick = (time: number) => {
      if (!previous) previous = time;
      if (time - previous >= 1000 / 30) {
        elapsed.current += Math.min(time - previous, 100);
        previous = time;
        paint();
      }
      frame = requestAnimationFrame(tick);
    };
    const observer = new ResizeObserver(resize);
    observer.observe(element);
    hero.addEventListener("pointermove", move, { passive: true });
    hero.addEventListener("pointerleave", leave);
    resize();
    if (active) frame = requestAnimationFrame(tick);
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
      hero.removeEventListener("pointermove", move);
      hero.removeEventListener("pointerleave", leave);
    };
  }, [active, terms]);

  return (
    <div
      ref={host}
      className="inference-field"
      data-motion={reduced ? "reduced" : active ? "running" : "paused"}
    >
      <canvas ref={canvas} aria-hidden="true" />
      <ul className="inference-terms" aria-label="背景流动名词">
        {terms.map((term, index) => (
          <li key={index}>{term}</li>
        ))}
      </ul>
      <button
        type="button"
        className="field-motion-control"
        disabled={!!reduced}
        aria-label={
          reduced
            ? "系统已减少背景动态"
            : paused
              ? "继续背景动效"
              : "暂停背景动效"
        }
        onClick={() => setPaused((value) => !value)}
      >
        {paused || reduced ? (
          <PlayIcon size={14} aria-hidden="true" />
        ) : (
          <PauseIcon size={14} aria-hidden="true" />
        )}
        {reduced ? "静态背景" : paused ? "继续背景" : "暂停背景"}
      </button>
    </div>
  );
}
