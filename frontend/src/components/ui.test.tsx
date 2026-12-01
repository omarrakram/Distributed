import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { HealthBadge, Stat, StatusBadge } from "./ui";

describe("status components", () => {
  it("renders every lifecycle state with its colour class", () => {
    const { container } = render(
      <div>
        <StatusBadge status="RETRY_WAIT" />
        <StatusBadge status="FAILED" />
        <StatusBadge status="COMPLETED" />
      </div>,
    );
    expect(screen.getByText("RETRY WAIT")).toBeInTheDocument();
    expect(screen.getByText("FAILED").className).toContain("text-bad");
    expect(screen.getByText("COMPLETED").className).toContain("text-ok");
    expect(container.querySelectorAll("span")).toHaveLength(3);
  });

  it("falls back to a neutral style for unknown health values", () => {
    render(<HealthBadge health="UNKNOWN" />);
    expect(screen.getByText("UNKNOWN").className).toContain("text-ink-muted");
  });

  it("shows stat label, value and hint", () => {
    render(<Stat label="Throughput" value="1.25/s" hint="last minute" tone="cyan" />);
    expect(screen.getByText("Throughput")).toBeInTheDocument();
    expect(screen.getByText("1.25/s").className).toContain("text-cyan");
    expect(screen.getByText("last minute")).toBeInTheDocument();
  });
});
