// Shared chart styling for Recharts so every chart reads as one system.
import type { ReactNode } from "react";
import { ResponsiveContainer } from "recharts";

// Categorical series slots, validated with the dataviz palette checker on the chart surface #0b1c2e
// (lightness band, chroma, CVD and normal-vision separation, contrast): use in this fixed order.
export const S = ["#1fb0ad", "#9887ef", "#e0782f", "#338ced"];

// Status / UI colours (reserved for states, always paired with a text label).
export const C = {
  cyan: "#4fd8d6",
  ok: "#6fe3a5",
  warn: "#f6c768",
  bad: "#ff8f8f",
  violet: "#b9a3ff",
  sky: "#9db8ff",
  grid: "#18324d",
  axis: "#5f7894",
  text: "#93a9c2",
};

export const axisProps = { stroke: C.axis, tick: { fill: C.text, fontSize: 11 }, tickLine: false, axisLine: { stroke: C.grid } };
export const gridProps = { stroke: C.grid, strokeDasharray: "3 3", vertical: false };
export const tooltipProps = {
  contentStyle: { background: "#0b1c2e", border: "1px solid #22405f", borderRadius: 8, fontSize: 12, color: "#e7f0fb" },
  labelStyle: { color: "#93a9c2" },
  cursor: { stroke: "#2f5275" },
};
export const legendProps = { wrapperStyle: { fontSize: 12, color: C.text } };

export function ChartBox({ height = 240, children }: { height?: number; children: ReactNode }) {
  return (
    <div style={{ width: "100%", height }}>
      <ResponsiveContainer width="100%" height="100%">{children as any}</ResponsiveContainer>
    </div>
  );
}

export function timeTick(iso: string): string {
  const d = new Date(iso);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}:${String(d.getSeconds()).padStart(2, "0")}`;
}
