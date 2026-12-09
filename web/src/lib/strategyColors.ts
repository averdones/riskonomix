/**
 * Strategy identity colors. A strategy keeps its slot from its position among
 * all declared strategy specifications, so filtering or changing the reference
 * never repaints the survivors. Slots follow the validated categorical order;
 * strategies beyond the eighth share a neutral ink instead of a cycled hue.
 */
export const SERIES_SLOTS = 8;

type WithStrategies = {
  strategies: string[];
  strategy_specs?: { id: string }[] | null;
};

export function strategyOrder(settings: WithStrategies): string[] {
  const declared = settings.strategy_specs?.map((s) => s.id) ?? [];
  return [
    ...declared,
    ...settings.strategies.filter((s) => !declared.includes(s)),
  ];
}

export function slotVariable(index: number) {
  return index >= 0 && index < SERIES_SLOTS
    ? `--series-${index + 1}`
    : "--text-3";
}

export function strategyColors(settings: WithStrategies) {
  return Object.fromEntries(
    strategyOrder(settings).map((id, i) => [id, `var(${slotVariable(i)})`]),
  ) as Record<string, string>;
}

/** Concrete colors for renderers (Vega) that cannot read CSS variables. */
export function resolvedStrategyColors(settings: WithStrategies) {
  const style = getComputedStyle(document.documentElement);
  return Object.fromEntries(
    strategyOrder(settings).map((id, i) => [
      id,
      style.getPropertyValue(slotVariable(i)).trim() || "#888888",
    ]),
  ) as Record<string, string>;
}
