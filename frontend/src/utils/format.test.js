import { describe, expect, it } from "vitest";

import { formatDate } from "./format";

describe("formatDate", () => {
  it("converts an explicit UTC timestamp to India Standard Time", () => {
    expect(
      formatDate("2026-12-26T10:00:00Z", "Asia/Kolkata"),
    ).toBe("26 Dec 2026, 3:30 pm IST");
  });

  it("handles missing, invalid, and unsupported timezone values", () => {
    expect(formatDate(undefined)).toBe("Date unavailable");
    expect(formatDate("not-a-timestamp")).toBe("Date unavailable");
    expect(
      formatDate("2026-12-26T10:00:00Z", "Invalid/Timezone"),
    ).toBe("Date unavailable");
  });
});
