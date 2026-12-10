/** A run's place among the stages that apply to it, for progress that never goes backwards. */
export type StageCounter = { current: number; total: number };

const DONE = new Set(["completed", "reused"]);

export function stageCounter(
  steps: readonly { state: string }[] | undefined,
): StageCounter | null {
  const applicable = (steps ?? []).filter((s) => s.state !== "not_needed");
  if (applicable.length === 0) return null;
  const running = applicable.findIndex((s) => s.state === "running");
  const done = applicable.filter((s) => DONE.has(s.state)).length;
  const current =
    running >= 0 ? running + 1 : Math.min(done + 1, applicable.length);
  return { current, total: applicable.length };
}
