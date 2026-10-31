import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useInView } from "framer-motion";

// Adapted from https://www.usehallmark.com/themes/cobalt/ for LLM terminology.
// Cobalt's field is a character grid: turbulent input resolves into ordered lanes.
const CELL_W = 8;
const CELL_H = 16;
const MONO = '"JetBrains Mono Variable", ui-monospace, monospace';
const RAMP = [" ", "·", ":", "-", "=", "+", "*", "#", "%", "@"];
const BRAILLE = [" ", "⠁", "⠃", "⠇", "⡇", "⣇", "⣧", "⣷", "⣿", "⣿"];
const SCRAMBLE = "#%*+=?/\\<>{}[]:;";
const GLYPHS = [...RAMP.slice(1), ...BRAILLE.slice(1, 9), "┊", "┼", "┬", "┴"];
const TINT_OF = [0, 0, 0, 1, 1, 2, 3, 4, 4, 5];

const permutation = new Uint8Array(512);
{
  const values = Array.from({ length: 256 }, (_, i) => i);
  let seed = 1042;
  for (let i = 255; i > 0; i--) {
    seed = (seed * 16807) % 2147483647;
    const j = Math.floor((seed / 2147483647) * (i + 1));
    [values[i], values[j]] = [values[j], values[i]];
  }
  for (let i = 0; i < 512; i++) permutation[i] = values[i & 255];
}
const GX = [1, -1, 1, -1, 1, -1, 0, 0];
const GY = [1, 1, -1, -1, 0, 0, 1, -1];

function noise(x: number, y: number) {
  const X = Math.floor(x),
    Y = Math.floor(y);
  const xf = x - X,
    yf = y - Y,
    xi = X & 255,
    yi = Y & 255;
  const u = xf * xf * xf * (xf * (xf * 6 - 15) + 10);
  const v = yf * yf * yf * (yf * (yf * 6 - 15) + 10);
  const aa = permutation[permutation[xi] + yi] & 7;
  const ab = permutation[permutation[xi] + yi + 1] & 7;
  const ba = permutation[permutation[xi + 1] + yi] & 7;
  const bb = permutation[permutation[xi + 1] + yi + 1] & 7;
  const n00 = GX[aa] * xf + GY[aa] * yf;
  const n10 = GX[ba] * (xf - 1) + GY[ba] * yf;
  const n01 = GX[ab] * xf + GY[ab] * (yf - 1);
  const n11 = GX[bb] * (xf - 1) + GY[bb] * (yf - 1);
  const a = n00 + u * (n10 - n00),
    b = n01 + u * (n11 - n01);
  return a + v * (b - a);
}

type Packet = {
  lane: number;
  label: string;
  raw: string;
  length: number;
  labelStart: number;
  x: number;
  speed: number;
  cross: Float32Array;
  fail: boolean;
  state: "run" | "stutter" | "wait" | "deliver";
  since: number;
  stopAt: number;
  tried: number;
  alpha: number;
};

export default function InferenceField({
  terms,
}: {
  terms: readonly string[];
}) {
  const host = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const elapsed = useRef(37);
  const visible = useInView(host, { amount: 0.1 });
  const [reduced, setReduced] = useState(
    () => window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );
  useEffect(() => {
    const query = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = (event: MediaQueryListEvent) => setReduced(event.matches);
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  const [tabVisible, setTabVisible] = useState(!document.hidden);
  const active = visible && tabVisible && !reduced;
  const activeState = useRef(active);
  const playback = useRef<{ start: () => void; stop: () => void } | null>(null);
  useEffect(() => {
    const update = () => setTabVisible(!document.hidden);
    document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, []);

  useLayoutEffect(() => {
    const cv = canvas.current;
    const hero = host.current?.closest<HTMLElement>(".cobalt-hero");
    if (!cv || !hero) return;
    const context = cv.getContext("2d");
    if (!context) return;
    const ctx = context;
    const element = cv;
    const section = hero;
    const css = getComputedStyle(section);
    const token = (name: string, fallback: string) =>
      css.getPropertyValue(`--cobalt-${name}`).trim() || fallback;
    const colors = {
      paper: token("paper", "oklch(98.6% 0.005 250)"),
      ink: token("ink", "oklch(21% 0.028 262)"),
      ink2: token("ink-2", "oklch(36% 0.022 260)"),
      accent: token("accent", "oklch(52% 0.19 258)"),
      deep: token("accent-deep", "oklch(43% 0.2 262)"),
      error: token("accent", "oklch(52% 0.19 258)"),
      g1: token("glyph-1", "oklch(89% 0.025 254)"),
      g2: token("glyph-2", "oklch(81% 0.045 255)"),
      g3: token("glyph-3", "oklch(70% 0.085 256)"),
      g4: token("glyph-4", "oklch(60% 0.13 257)"),
    };
    const tints = [
      colors.g1,
      colors.g2,
      colors.g3,
      colors.g4,
      colors.accent,
      colors.deep,
    ];
    const glyphIndex = (glyph: string) => GLYPHS.indexOf(glyph);
    const rampIndices = RAMP.map((g) => (g === " " ? -1 : glyphIndex(g)));
    const brailleIndices = BRAILLE.map((g) => (g === " " ? -1 : glyphIndex(g)));
    let width = 0,
      height = 0,
      columns = 0,
      rows = 0,
      dpr = 1;
    let wide = true,
      gate = 0,
      bandCount = 0,
      gateTop = 0,
      gateBottom = 0;
    let sheet: HTMLCanvasElement | null = null;
    let calm = new Float32Array(0),
      quiet = new Float32Array(0);
    let centers = new Float32Array(0),
      spreads = new Float32Array(0),
      amplitudes = new Float32Array(0);
    let yLeft: number[] = [],
      yGate: number[] = [],
      laneRows: number[] = [];
    let packets: Packet[] = [],
      spawned = 0,
      last = 0,
      frame = 0,
      resizeFrame = 0;
    let clock = elapsed.current,
      disposed = false;
    const laneNext: number[] = [],
      flash: number[] = [];
    const pointer = {
      x: -10000,
      y: -10000,
      tx: -10000,
      ty: -10000,
      k: 0,
      target: 0,
    };
    const names = terms.length ? terms : ["prefill", "decode", "KV cache"];

    function make(
      lane: number,
      name: string,
      x: number,
      waiting = false,
      fail = false,
    ): Packet {
      const label = ` ${name} `;
      const raw = `{"input":"${name}"}`;
      const cross = new Float32Array(raw.length).fill(NaN);
      for (let i = 0; i < raw.length; i++)
        if (Math.floor(x) + i >= gate) cross[i] = -10;
      spawned++;
      return {
        lane,
        label,
        raw,
        length: raw.length,
        labelStart: raw.indexOf(name) - 1,
        x,
        speed: 8 + ((spawned * 3) % 5),
        cross,
        fail,
        state: waiting ? "wait" : "run",
        since: clock - (waiting ? 1.1 : 0),
        stopAt: 0,
        tried: waiting ? 1 : 0,
        alpha: 1,
      };
    }

    function seed() {
      packets = [];
      spawned = 0;
      const span = columns - gate;
      const plan = [
        { lane: 0, name: 1, x: columns * 0.18 },
        { lane: 0, name: 6, x: gate + span * 0.42 },
        { lane: 1, name: 3, x: gate + span * 0.08 },
        { lane: 2, name: 2, x: gate - 14 },
        { lane: 3, name: 0, x: gate + span * 0.3, waiting: true },
        { lane: 4, name: 4, x: gate - 34 },
        { lane: 4, name: 5, x: gate + span * 0.5 },
        { lane: bandCount - 1, name: 6, x: columns * 0.1 },
      ];
      for (const p of plan)
        if (p.lane < bandCount)
          packets.push(
            make(
              p.lane,
              names[p.name % names.length],
              p.x,
              p.waiting,
              p.waiting,
            ),
          );
      for (let i = 0; i < bandCount; i++) laneNext[i] = clock + 1.2 + i * 1.1;
    }

    function layout() {
      const bounds = section.getBoundingClientRect();
      width = Math.round(bounds.width);
      height = Math.round(bounds.height);
      if (!width || !height) return;
      wide = width >= 900;
      dpr = Math.min(2, window.devicePixelRatio || 1);
      element.width = width * dpr;
      element.height = height * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      columns = Math.ceil(width / CELL_W);
      rows = Math.ceil(height / CELL_H);
      sheet = document.createElement("canvas");
      sheet.width = GLYPHS.length * CELL_W * dpr;
      sheet.height = tints.length * CELL_H * dpr;
      const atlas = sheet.getContext("2d");
      if (!atlas) return;
      atlas.scale(dpr, dpr);
      atlas.font = `400 13.333px ${MONO}`;
      atlas.textAlign = "center";
      atlas.textBaseline = "middle";
      tints.forEach((tint, row) => {
        atlas.fillStyle = tint;
        GLYPHS.forEach((glyph, i) =>
          atlas.fillText(
            glyph,
            i * CELL_W + CELL_W / 2,
            row * CELL_H + CELL_H / 2 + 1,
          ),
        );
      });
      const boxes: {
        left: number;
        right: number;
        top: number;
        bottom: number;
      }[] = [];
      let textBottom = 0;
      section
        .querySelectorAll<HTMLElement>(
          ".launch-intro h1, .launch-intro p, .launch-actions, .launch-footnote",
        )
        .forEach((el) => {
          let rectangles = [el.getBoundingClientRect()];
          if (/^(H1|P)$/.test(el.tagName)) {
            const range = document.createRange();
            range.selectNodeContents(el);
            rectangles = [...range.getClientRects()];
          }
          for (const rect of rectangles) {
            if (!rect.width) continue;
            boxes.push({
              left: rect.left - bounds.left - 20,
              right: rect.right - bounds.left + 28,
              top: rect.top - bounds.top - 12,
              bottom: rect.bottom - bounds.top + 12,
            });
            textBottom = Math.max(textBottom, rect.bottom - bounds.top);
          }
        });
      calm = new Float32Array(columns * rows);
      quiet = new Float32Array(columns * rows);
      for (let y = 0; y < rows; y++)
        for (let x = 0; x < columns; x++) {
          const px = x * CELL_W + CELL_W / 2,
            py = y * CELL_H + CELL_H / 2;
          let mask = 0,
            hardMask = 0;
          for (const box of boxes) {
            const distance = Math.hypot(
              Math.max(box.left - px, 0, px - box.right),
              Math.max(box.top - py, 0, py - box.bottom),
            );
            mask = Math.max(
              mask,
              distance <= 0 ? 1 : Math.max(0, 1 - distance / 64),
            );
            hardMask = Math.max(
              hardMask,
              distance <= 0 ? 1 : Math.max(0, 1 - distance / 20),
            );
          }
          calm[y * columns + x] = mask * mask * (3 - 2 * mask);
          quiet[y * columns + x] = hardMask;
        }
      gate = Math.round((width * 0.5) / CELL_W);
      bandCount = wide ? (height > 760 ? 6 : 5) : 4;
      const top = wide ? height * 0.1 : Math.min(textBottom + 40, height - 200);
      const bottom = wide ? height * 0.9 : height - 24;
      const spacing = (wide ? (height >= 820 ? 5 : 4) : 3) * CELL_H;
      const middle = wide ? height * 0.47 : (top + bottom) / 2;
      yLeft = [];
      yGate = [];
      laneRows = [];
      for (let i = 0; i < bandCount; i++) {
        yLeft.push(top + ((bottom - top) * (i + 0.5)) / bandCount);
        const row = Math.round(
          (middle + (i - (bandCount - 1) / 2) * spacing) / CELL_H - 0.5,
        );
        laneRows.push(row);
        yGate.push(row * CELL_H + CELL_H / 2);
      }
      gateTop = laneRows[0] - 2;
      gateBottom = laneRows[bandCount - 1] + 2;
      centers = new Float32Array(bandCount * columns);
      spreads = new Float32Array(bandCount * columns);
      amplitudes = new Float32Array(bandCount * columns);
      seed();
      draw();
    }

    function bands() {
      for (let lane = 0; lane < bandCount; lane++)
        for (let column = 0; column < columns; column++) {
          const px = column * CELL_W + CELL_W / 2,
            index = lane * columns + column;
          let center: number, spread: number, amplitude: number;
          if (column < gate) {
            let mix = Math.max(
              0,
              Math.min(1, (px - gate * CELL_W * 0.3) / (gate * CELL_W * 0.62)),
            );
            mix = mix * mix * (3 - 2 * mix);
            const wave =
              noise((px - clock * 26) / 260, lane * 3.7 + 0.5) *
              120 *
              (1 - mix);
            center = yLeft[lane] + (yGate[lane] - yLeft[lane]) * mix + wave;
            spread =
              (1 - mix) *
                (26 +
                  20 * (0.5 + noise((px - clock * 40) / 180, lane * 5.1 + 9))) +
              mix * 9;
            amplitude = Math.min(
              1,
              0.5 +
                0.75 * (0.5 + noise((px - clock * 48) / 150, lane * 7.3 + 3)),
            );
            amplitude = amplitude * (1 - mix * 0.25) + mix * 0.25;
          } else {
            center = yGate[lane];
            spread = 7;
            amplitude = 0.4 + 0.12 * Math.sin((px - clock * 70) / 46 + lane);
          }
          if (pointer.k > 0.01) {
            const dy = center - pointer.y,
              distance = Math.hypot(px - pointer.x, dy);
            if (distance < 200) {
              const force = (1 - distance / 200) ** 2 * pointer.k;
              center += (dy >= 0 ? 1 : -1) * force * 46;
              amplitude = Math.min(1, amplitude * (1 + force * 0.7));
            }
          }
          centers[index] = center;
          spreads[index] = spread;
          amplitudes[index] = amplitude;
        }
    }

    function advance(dt: number) {
      for (const packet of packets) {
        if (packet.state === "run") {
          packet.x += packet.speed * dt;
          if (
            packet.fail &&
            !packet.tried &&
            packet.x + packet.labelStart >= gate + (columns - gate) * 0.38
          ) {
            packet.state = "stutter";
            packet.since = clock;
            packet.stopAt = packet.x;
          }
          const tail =
            packet.labelStart +
            packet.label.length +
            (packet.tried ? 4 : 0) +
            2;
          if (
            packet.x + tail >= columns - 2 &&
            !Number.isNaN(packet.cross[packet.labelStart])
          ) {
            packet.state = "deliver";
            packet.since = clock;
            packet.x = columns - 2 - tail;
          }
        } else if (packet.state === "stutter") {
          const duration = clock - packet.since;
          packet.x =
            packet.stopAt +
            (Math.floor(duration * 9) % 2 ? -0.6 : 0.4) *
              (duration < 0.7 ? 1 : 0);
          if (duration > 0.75) {
            packet.state = "wait";
            packet.since = clock;
            packet.x = packet.stopAt;
          }
        } else if (packet.state === "wait") {
          if (clock - packet.since > 2.6) {
            packet.state = "run";
            packet.tried = 1;
            packet.speed += 3;
          }
        } else
          packet.alpha = Math.max(0, 1 - (clock - packet.since - 0.9) / 0.6);
        for (let i = 0; i < packet.length; i++)
          if (
            Number.isNaN(packet.cross[i]) &&
            Math.floor(packet.x) + i >= gate
          ) {
            packet.cross[i] = clock;
            flash[packet.lane] = clock;
          }
      }
      packets = packets.filter((packet) => packet.alpha > 0);
      for (let lane = 0; lane < bandCount; lane++) {
        if (clock < laneNext[lane]) continue;
        if (packets.some((packet) => packet.lane === lane && packet.x < 8)) {
          laneNext[lane] = clock + 0.6;
          continue;
        }
        const failing =
          !packets.some(
            (packet) =>
              packet.fail && packet.state !== "deliver" && packet.x < columns,
          ) && spawned % 3 === 1;
        const name = names[(spawned * 3 + lane) % names.length];
        packets.push(make(lane, name, -name.length - 14, false, failing));
        laneNext[lane] = clock + 3.4 + ((spawned * 1.7 + lane * 0.9) % 4.2);
      }
    }

    function cellText(
      char: string,
      column: number,
      row: number,
      color: string,
      alpha: number,
    ) {
      if (column < 0 || column >= columns || alpha <= 0.01) return;
      ctx.globalAlpha = Math.min(1, alpha * 2.5);
      ctx.fillStyle = colors.paper;
      ctx.fillRect(column * CELL_W, row * CELL_H, CELL_W, CELL_H);
      ctx.globalAlpha = alpha;
      if (char !== " ") {
        ctx.fillStyle = color;
        ctx.fillText(
          char,
          column * CELL_W + 0.5,
          row * CELL_H + CELL_H / 2 + 1,
        );
      }
    }

    function drawPacket(packet: Packet) {
      const start = Math.floor(packet.x);
      const head = Math.max(
        0,
        Math.min(columns - 1, start + packet.length - 1),
      );
      const row =
        packet.state === "run" && !Number.isNaN(packet.cross[packet.length - 1])
          ? laneRows[packet.lane]
          : Math.round(centers[packet.lane * columns + head] / CELL_H - 0.5);
      const enter =
        Math.max(
          0,
          Math.min(1, (start + packet.length) / (packet.length + 4)),
        ) ** 2;
      let mask = 0;
      for (
        let column = Math.max(0, start - 2);
        column < Math.min(columns, start + packet.length + 2);
        column++
      )
        mask = Math.max(mask, quiet[row * columns + column] || 0);
      const alpha = (1 - mask * 0.9) * enter * packet.alpha;
      const first =
        start + (!Number.isNaN(packet.cross[0]) ? packet.labelStart : 0);
      for (let j = 1; j <= 9; j++) {
        const column = first - j,
          typed = column >= gate;
        cellText(
          typed ? (j < 6 ? "─" : "╌") : j < 3 ? "=" : j < 6 ? "-" : "·",
          column,
          row,
          typed ? colors.accent : colors.g4,
          (1 - j / 10) * alpha,
        );
      }
      const failing = packet.state === "stutter" || packet.state === "wait";
      for (let i = 0; i < packet.length; i++) {
        const column = start + i;
        if (column < 0 || column >= columns) continue;
        let char: string,
          color: string,
          weight = 500;
        if (Number.isNaN(packet.cross[i])) {
          char = packet.raw[i];
          color = colors.accent;
          weight = 400;
        } else if (
          i < packet.labelStart ||
          i >= packet.labelStart + packet.label.length
        )
          continue;
        else if (clock - packet.cross[i] < 0.3) {
          char = SCRAMBLE[(Math.floor(clock * 30) + i * 3) % SCRAMBLE.length];
          color = colors.accent;
        } else {
          char = packet.label[i - packet.labelStart];
          color = failing
            ? colors.error
            : packet.tried && packet.state !== "deliver"
              ? colors.accent
              : colors.ink;
        }
        ctx.font = `${weight} 13.333px ${MONO}`;
        cellText(char, column, row, color, alpha);
      }
      ctx.font = `500 13.333px ${MONO}`;
      const end = start + packet.labelStart + packet.label.length;
      if (packet.state === "stutter")
        " 503"
          .split("")
          .forEach((char, i) =>
            cellText(char, end + i, row, colors.error, alpha),
          );
      else if (packet.state === "wait") {
        const gap = Math.round(
          20 * Math.max(0, 1 - (clock - packet.since) / 2.6),
        );
        ctx.globalAlpha = 1;
        ctx.fillStyle = colors.paper;
        ctx.fillRect(
          end * CELL_W,
          (row - 1) * CELL_H,
          (gap + 6) * CELL_W,
          CELL_H * 3,
        );
        " 503"
          .split("")
          .forEach((char, i) =>
            cellText(char, end + i, row, colors.error, alpha),
          );
        for (let i = 0; i < gap; i++)
          cellText("┄", end + 5 + i, row, colors.error, alpha * 0.55);
        cellText("┤", end + 5 + gap, row, colors.error, alpha * 0.9);
      } else if (packet.state === "deliver")
        " ✓"
          .split("")
          .forEach((char, i) =>
            cellText(char, end + i, row, colors.accent, alpha),
          );
      else if (packet.tried)
        " ↻ 2"
          .split("")
          .forEach((char, i) =>
            cellText(char, end + i, row, colors.accent, alpha),
          );
      ctx.globalAlpha = 1;
    }

    function draw() {
      if (!sheet) return;
      ctx.clearRect(0, 0, width, height);
      bands();
      for (let y = 1; y < rows - 1; y++)
        for (let x = 1; x < columns - 1; x++) {
          const py = y * CELL_H,
            cy = py + CELL_H / 2,
            mask = calm[y * columns + x];
          if (x === gate) {
            if (y >= gateTop && y <= gateBottom) {
              const lane = laneRows.indexOf(y);
              const glyph = glyphIndex(
                y === gateTop
                  ? "┬"
                  : y === gateBottom
                    ? "┴"
                    : lane >= 0
                      ? "┼"
                      : "┊",
              );
              const tint =
                lane >= 0 && clock - (flash[lane] || -9) < 0.5 ? 4 : 3;
              ctx.globalAlpha = 1 - mask * 0.93;
              ctx.drawImage(
                sheet,
                glyph * CELL_W * dpr,
                tint * CELL_H * dpr,
                CELL_W * dpr,
                CELL_H * dpr,
                x * CELL_W,
                py,
                CELL_W,
                CELL_H,
              );
            }
            continue;
          }
          let value = 0;
          for (let lane = 0; lane < bandCount; lane++) {
            const index = lane * columns + x,
              distance = cy - centers[index],
              spread = spreads[index];
            if (Math.abs(distance) <= 3 * spread)
              value = Math.max(
                value,
                amplitudes[index] *
                  Math.exp(-(distance * distance) / (2 * spread * spread)),
              );
          }
          value *= 1 - mask * 0.93;
          if (value < 0.09) continue;
          const level = Math.min(
            9,
            1 + Math.floor(((value - 0.09) / 0.91) * 9),
          );
          let tint = TINT_OF[level];
          if (
            pointer.k > 0.01 &&
            (x * CELL_W - pointer.x) ** 2 + (py - pointer.y) ** 2 <
              16000 * pointer.k
          )
            tint = Math.min(5, tint + 1);
          const glyph = x > gate ? brailleIndices[level] : rampIndices[level];
          if (glyph < 0) continue;
          ctx.globalAlpha = (1 - mask * 0.7) * (x < 8 ? (x + 1) / 9 : 1);
          ctx.drawImage(
            sheet,
            glyph * CELL_W * dpr,
            tint * CELL_H * dpr,
            CELL_W * dpr,
            CELL_H * dpr,
            x * CELL_W,
            py,
            CELL_W,
            CELL_H,
          );
        }
      ctx.globalAlpha = 1;
      ctx.font = `500 13.333px ${MONO}`;
      ctx.textBaseline = "middle";
      ctx.textAlign = "left";
      for (const packet of packets) drawPacket(packet);
    }

    function tick(time: number) {
      frame = 0;
      if (disposed || !activeState.current) return;
      const now = time / 1000,
        dt = Math.min(0.1, now - (last || now));
      if (dt >= 1 / 32 || !last) {
        last = now;
        clock += dt;
        elapsed.current = clock;
        pointer.k += (pointer.target - pointer.k) * 0.12;
        pointer.x += (pointer.tx - pointer.x) * 0.18;
        pointer.y += (pointer.ty - pointer.y) * 0.18;
        advance(dt);
        draw();
      }
      frame = requestAnimationFrame(tick);
    }
    function start() {
      if (disposed || !activeState.current || frame) return;
      last = 0;
      frame = requestAnimationFrame(tick);
    }
    function stop() {
      cancelAnimationFrame(frame);
      frame = 0;
      last = 0;
    }
    const move = (event: PointerEvent) => {
      if (!activeState.current) return;
      const bounds = section.getBoundingClientRect();
      pointer.tx = event.clientX - bounds.left;
      pointer.ty = event.clientY - bounds.top;
      pointer.target = 1;
      if (pointer.x < -1000) {
        pointer.x = pointer.tx;
        pointer.y = pointer.ty;
      }
    };
    const leave = () => {
      pointer.target = 0;
    };
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(resizeFrame);
      resizeFrame = requestAnimationFrame(layout);
    });
    observer.observe(section);
    section.addEventListener("pointermove", move, { passive: true });
    section.addEventListener("pointerleave", leave);
    layout();
    // Rebuild the glyph atlas after the bundled mono face is ready, including symbols.
    void document.fonts.load(`400 13.333px ${MONO}`, "┊⣿").then(() => {
      if (!disposed) layout();
    });
    const controller = { start, stop };
    playback.current = controller;
    start();
    return () => {
      disposed = true;
      observer.disconnect();
      stop();
      cancelAnimationFrame(resizeFrame);
      section.removeEventListener("pointermove", move);
      section.removeEventListener("pointerleave", leave);
      if (playback.current === controller) playback.current = null;
    };
  }, [terms]);

  useLayoutEffect(() => {
    activeState.current = active;
    if (active) playback.current?.start();
    else playback.current?.stop();
  }, [active]);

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
    </div>
  );
}
