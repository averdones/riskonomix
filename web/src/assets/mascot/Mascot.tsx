/**
 * The run-progress cat: original pixel art, animated frame by frame.
 * It shows what a run is doing and never appears next to results.
 */
import { useEffect, useMemo, useState } from "react";
import "./mascot.css";
import * as S from "./sprites";

export const POSES = [
  "xray",
  "typing",
  "coins",
  "done",
  "oops",
  "asleep",
] as const;
export type Pose = (typeof POSES)[number];

const STEP_POSES: [RegExp, Pose][] = [
  [
    /^(inputs$|clinical_calibration$|mammography_|model:|validation:|cutoffs$|scores$)/,
    "xray",
  ],
  [/^(population_|clinical$)/, "typing"],
  [
    /^(valuation|reanalysis$|sensitivity$|diagnostics$|presentation$|finalization$)/,
    "coins",
  ],
];

/** The pose for a run's status and the stage it is working on. */
export function poseFor(
  status: string,
  steps: { id: string; state: string }[] = [],
): Pose | null {
  if (status === "completed") return "done";
  if (status === "failed" || status === "interrupted") return "oops";
  if (status === "cancelled" || status === "cancelling") return "asleep";
  if (status !== "running" && status !== "queued") return null;
  const running = steps.find((step) => step.state === "running");
  if (!running) return status === "queued" ? "xray" : "typing";
  for (const [pattern, pose] of STEP_POSES) {
    if (pattern.test(running.id)) return pose;
  }
  return "typing";
}

type Layer = { sprite: string[]; x: number; y: number };
type EyeKind = "open" | "left" | "closed" | "happy" | "worried";
type Frame = {
  props?: Layer[];
  front?: Layer[];
  eyes?: EyeKind;
  mouth?: "smile" | "sad";
  tail?: "up" | "swish" | "down";
  hop?: number;
  raisedPaw?: boolean;
  curled?: boolean;
  twitch?: boolean;
};

const at = (sprite: string[], x: number, y: number): Layer => ({
  sprite,
  x,
  y,
});

/** Frames per pose and frames per second. Frames only use sprites.ts. */
const ANIMATIONS: Record<
  Pose,
  { fps: number; loops?: number; frames: Frame[] }
> = {
  xray: {
    fps: 2.5,
    frames: (
      ["blurry", "blurry", "dim", "sharp", "sharp", "sharp"] as const
    ).map((focus, i) => ({
      eyes: focus === "sharp" ? "open" : "left",
      tail: i % 2 ? "swish" : "up",
      raisedPaw: true,
      props: [
        at(S.LIGHT_BOX[focus], 0, 8),
        at(S.LAMP[focus === "sharp" ? "on" : "off"], 11, 5),
      ],
      front: [
        at(S.KNOB[Math.min(i, 3)], 9, 19),
        at(S.PAW, 13, i < 3 ? 19 : 20),
      ],
    })),
  },
  typing: {
    fps: 6,
    frames: [0, 1, 2, 3].map((i) => ({
      eyes: "open",
      tail: i < 2 ? "up" : "swish",
      props: [at(S.MONITOR[i], 1, 14)],
      front: [
        at(S.KEYBOARD, 19, 25),
        at(S.TYPING_PAW, 22, i % 2 ? 23 : 24),
        at(S.TYPING_PAW, 29, i % 2 ? 24 : 23),
      ],
    })),
  },
  coins: {
    fps: 5,
    frames: [
      [S.COIN, 14],
      [S.COIN_EDGE, 9],
      [S.COIN, 5],
      [S.COIN_EDGE, 10],
    ].map(([coin, y], i) => ({
      eyes: "left",
      tail: i < 2 ? "up" : "swish",
      raisedPaw: true,
      props: [
        at(S.COIN_STACK, 3, 20),
        at(coin as string[], coin === S.COIN ? 5 : 7, y as number),
      ],
      front: [at(S.PAW, 11, i === 0 ? 18 : 20)],
    })),
  },
  done: {
    fps: 4,
    loops: 3,
    frames: [0, 1, 2, 3].map((i) => ({
      eyes: "happy",
      tail: i % 2 ? "swish" : "up",
      hop: i === 1 ? -2 : i === 2 ? -1 : 0,
      props: [
        at(i % 2 ? S.TWINKLE : S.STAR, i % 2 ? 9 : 8, i % 2 ? 6 : 5),
        at(i % 2 ? S.STAR : S.TWINKLE, i % 2 ? 35 : 36, i % 2 ? 1 : 2),
        at(i % 2 ? S.STAR : S.TWINKLE, i % 2 ? 2 : 3, i % 2 ? 14 : 15),
        at(i % 2 ? S.TWINKLE : S.STAR, i % 2 ? 11 : 10, i % 2 ? 22 : 21),
      ],
    })),
  },
  oops: {
    fps: 2,
    frames: [0, 1].map((i) => ({
      eyes: "worried",
      mouth: "sad",
      tail: "down",
      front: [at(S.DROP, 36, 7 + i)],
    })),
  },
  asleep: {
    fps: 1.5,
    frames: [0, 1, 2, 3, 4, 5].map((i) => ({
      curled: true,
      twitch: i === 4,
      props: [
        ...(i >= 1 && i <= 3 ? [at(S.Z, 32, 11 - i)] : []),
        ...(i >= 3 && i <= 4 ? [at(S.Z, 35, 5 - i)] : []),
      ],
    })),
  },
};

function stamp(grid: string[][], { sprite, x, y }: Layer) {
  sprite.forEach((row, dy) => {
    [...row].forEach((pixel, dx) => {
      const gx = x + dx;
      const gy = y + dy;
      if (
        pixel === "_" &&
        gy >= 0 &&
        gy < S.HEIGHT &&
        gx >= 0 &&
        gx < S.WIDTH
      ) {
        grid[gy][gx] = ".";
      } else if (
        pixel !== "." &&
        gy >= 0 &&
        gy < S.HEIGHT &&
        gx >= 0 &&
        gx < S.WIDTH
      ) {
        grid[gy][gx] = pixel;
      }
    });
  });
}

/** The pixels of one frame, one string per row. */
export function composeFrame(frame: Frame, blink = false): string[] {
  const grid = Array.from({ length: S.HEIGHT }, () =>
    Array<string>(S.WIDTH).fill("."),
  );
  const cx = S.CAT_X;
  const cy = S.CAT_Y + (frame.hop ?? 0);
  const cat = (sprite: string[], x: number, y: number) =>
    stamp(grid, at(sprite, cx + x, cy + y));
  for (const layer of frame.props ?? []) stamp(grid, layer);
  if (frame.curled) {
    const curled = (sprite: string[], x: number, y: number) =>
      stamp(grid, at(sprite, S.CURLED_X + x, S.CURLED_Y + y));
    curled(S.CURLED, 0, 0);
    curled(S.CURLED_MIRROR.sprite, S.CURLED_MIRROR.x, S.CURLED_MIRROR.y);
    if (frame.twitch) {
      curled(S.EAR_TWITCH.sprite, S.EAR_TWITCH.x, S.EAR_TWITCH.y);
    }
    for (const layer of frame.front ?? []) stamp(grid, layer);
    return grid.map((row) => row.join(""));
  }
  cat(S.CAT, 0, 0);
  cat(S.TAIL[frame.tail ?? "up"], S.TAIL.x, S.TAIL.y);
  cat(S.BAND.sprite, S.BAND.x, S.BAND.y);
  cat(S.MIRROR.sprite, S.MIRROR.x, S.MIRROR.y);
  const eyes = frame.eyes ?? "open";
  cat(S.EYES[blink && eyes !== "happy" ? "closed" : eyes], S.EYES.x, S.EYES.y);
  cat(S.MOUTH[frame.mouth ?? "smile"], S.MOUTH.x, S.MOUTH.y);
  if (frame.raisedPaw) cat(S.HIDE_FOOT.sprite, S.HIDE_FOOT.x, S.HIDE_FOOT.y);
  for (const layer of frame.front ?? []) stamp(grid, layer);
  return grid.map((row) => row.join(""));
}

/** Horizontal runs of one colour, so each frame is a few dozen rectangles. */
function runs(rows: string[]) {
  const rects: { x: number; y: number; w: number; fill: string }[] = [];
  // Each colour can be retuned per theme through --px-<letter> (mascot.css).
  rows.forEach((row, y) => {
    let x = 0;
    while (x < row.length) {
      const pixel = row[x];
      let w = 1;
      while (row[x + w] === pixel) w += 1;
      if (pixel !== ".") {
        rects.push({
          x,
          y,
          w,
          fill: `var(--px-${pixel}, ${S.PALETTE[pixel]})`,
        });
      }
      x += w;
    }
  });
  return rects;
}

function useReducedMotion() {
  const query = "(prefers-reduced-motion: reduce)";
  const [reduced, setReduced] = useState(
    () => typeof matchMedia === "function" && matchMedia(query).matches,
  );
  useEffect(() => {
    if (typeof matchMedia !== "function") return;
    const media = matchMedia(query);
    const update = () => setReduced(media.matches);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  return reduced;
}

export function Mascot({ pose, scale = 3 }: { pose: Pose; scale?: number }) {
  const animation = ANIMATIONS[pose];
  const reduced = useReducedMotion();
  const [tick, setTick] = useState(0);
  const [blink, setBlink] = useState(false);
  const limit = animation.loops
    ? animation.loops * animation.frames.length
    : Infinity;

  useEffect(() => setTick(0), [pose]);
  // Reduced motion keeps the frame changes, at half speed, without hops or blinks.
  const fps = reduced ? animation.fps / 2 : animation.fps;
  useEffect(() => {
    if (tick >= limit) return;
    const timer = setTimeout(() => setTick((t) => t + 1), 1000 / fps);
    return () => clearTimeout(timer);
  }, [tick, limit, fps]);
  useEffect(() => {
    if (reduced) return;
    let timer: ReturnType<typeof setTimeout>;
    const schedule = () => {
      timer = setTimeout(
        () => {
          setBlink(true);
          timer = setTimeout(() => {
            setBlink(false);
            schedule();
          }, 160);
        },
        2500 + Math.random() * 3000,
      );
    };
    schedule();
    return () => clearTimeout(timer);
  }, [reduced]);

  const index = tick >= limit ? 0 : tick % animation.frames.length;
  const rects = useMemo(() => {
    const frame = animation.frames[index];
    return runs(composeFrame(reduced ? { ...frame, hop: 0 } : frame, blink));
  }, [animation, index, blink, reduced]);
  return (
    <svg
      className="mascot"
      data-pose={pose}
      width={S.WIDTH * scale}
      height={S.HEIGHT * scale}
      viewBox={`0 0 ${S.WIDTH} ${S.HEIGHT}`}
      shapeRendering="crispEdges"
      aria-hidden
      focusable="false"
    >
      {rects.map((r) => (
        <rect
          key={`${r.x}-${r.y}`}
          x={r.x}
          y={r.y}
          width={r.w}
          height={1}
          fill={r.fill}
        />
      ))}
    </svg>
  );
}

/** For tests: every frame of every pose. */
export const ALL_FRAMES = POSES.flatMap((pose) =>
  ANIMATIONS[pose].frames.map((frame, index) => ({ pose, index, frame })),
);
