// Geometry of the price chart: pure, so it can be tested without rendering SVG.
export interface ChartPoint {
  timestamp: number | string;
  close: number;
}

export const MAX_POINTS = 300;

/** Evenly spaced points, always keeping the first and the last one. */
export function downsample<T>(points: T[], max = MAX_POINTS): T[] {
  if (points.length <= max) return points;
  const step = (points.length - 1) / (max - 1);
  return Array.from({ length: max }, (_, i) => points[Math.round(i * step)]);
}

export function priceRange(points: ChartPoint[]): { min: number; max: number } {
  let min = Infinity;
  let max = -Infinity;
  for (const { close } of points) {
    if (close < min) min = close;
    if (close > max) max = close;
  }
  return { min, max };
}

// Points are spaced by index, not by time (like the web chart): closed-market gaps disappear.
export const xAt = (index: number, count: number, width: number) =>
  count <= 1 ? width / 2 : (index / (count - 1)) * width;

export function yAt(value: number, min: number, max: number, height: number, padding = 8) {
  if (max === min) return height / 2;
  return padding + (1 - (value - min) / (max - min)) * (height - padding * 2);
}

export function linePath(points: ChartPoint[], width: number, height: number): string {
  const { min, max } = priceRange(points);
  return points
    .map((p, i) => {
      const x = xAt(i, points.length, width).toFixed(1);
      const y = yAt(p.close, min, max, height).toFixed(1);
      return `${i === 0 ? 'M' : 'L'}${x},${y}`;
    })
    .join(' ');
}

export function nearestIndex(x: number, width: number, count: number): number {
  if (count <= 1 || width <= 0) return 0;
  return Math.max(0, Math.min(count - 1, Math.round((x / width) * (count - 1))));
}
