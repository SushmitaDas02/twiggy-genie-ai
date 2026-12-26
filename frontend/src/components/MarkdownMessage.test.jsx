import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { MarkdownMessage } from "./MarkdownMessage";

describe("MarkdownMessage", () => {
  it("re-renders incomplete Markdown as streamed content arrives", () => {
    const { rerender } = render(
      <MarkdownMessage content="Current status: **prepar" />,
    );

    expect(screen.getByText("Current status: **prepar")).toBeInTheDocument();

    rerender(
      <MarkdownMessage content="Current status: **preparing**." />,
    );

    expect(screen.getByText("preparing").tagName).toBe("STRONG");
  });

  it("renders conversational markdown, lists, and responsive tables", () => {
    render(
      <MarkdownMessage
        content={[
          "## Order details",
          "",
          "**Biryani Co** is *preparing* your meal.",
          "",
          "- Chettinad Chicken × 1 — ₹277",
          "- Order ID: `order-123`",
          "",
          "| Item | Qty |",
          "| --- | ---: |",
          "| Dosa | 2 |",
        ].join("\n")}
      />,
    );

    expect(screen.getByRole("heading", { name: "Order details" })).toBeInTheDocument();
    expect(screen.getByText("Biryani Co").tagName).toBe("STRONG");
    expect(screen.getByText("preparing").tagName).toBe("EM");
    expect(screen.getByRole("list").children).toHaveLength(2);
    expect(screen.getByText("order-123").tagName).toBe("CODE");
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByText("Dosa")).toBeInTheDocument();
  });

  it("renders fenced code and provides an accessible copy action", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });

    render(
      <MarkdownMessage content={"```python\nprint('hello')\n```"} />,
    );

    expect(screen.getByText("Python")).toBeInTheDocument();
    expect(screen.getByText("print('hello')")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Copy code" }));

    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith("print('hello')");
  });
});
