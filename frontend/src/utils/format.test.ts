import { describe, expect, it } from "vitest";
import {
  formatINR,
  formatINRCompact,
  formatPercent,
  formatQty,
  formatRelativeTime,
  formatSignedINR,
  pnlTone,
} from "./format";

describe("formatINR", () => {
  it("uses Indian digit grouping", () => {
    expect(formatINR("4284320")).toContain("42,84,320");
  });
  it("handles nulls", () => {
    expect(formatINR(null)).toBe("—");
  });
});

describe("formatINRCompact", () => {
  it("abbreviates lakhs", () => {
    expect(formatINRCompact("4284320")).toBe("₹42.84L");
  });
  it("abbreviates crores", () => {
    expect(formatINRCompact("12000000")).toBe("₹1.20Cr");
  });
  it("keeps small values whole", () => {
    expect(formatINRCompact("1425.20")).toBe("₹1,425.20");
  });
});

describe("formatSignedINR", () => {
  it("prefixes gains with +", () => {
    expect(formatSignedINR("624850")).toMatch(/^\+/);
  });
  it("prefixes losses with -", () => {
    expect(formatSignedINR("-1000")).toMatch(/^-/);
  });
});

describe("formatPercent", () => {
  it("formats positive with sign", () => {
    expect(formatPercent("17.08")).toBe("+17.08%");
  });
  it("handles null", () => {
    expect(formatPercent(null)).toBe("—");
  });
});

describe("formatQty", () => {
  it("renders integers without decimals", () => {
    expect(formatQty("250")).toBe("250");
  });
});

describe("pnlTone", () => {
  it("classifies correctly", () => {
    expect(pnlTone("100")).toBe("positive");
    expect(pnlTone("-5")).toBe("negative");
    expect(pnlTone("0")).toBe("neutral");
    expect(pnlTone(null)).toBe("neutral");
  });
});

describe("formatRelativeTime", () => {
  it("renders just now for fresh timestamps", () => {
    expect(formatRelativeTime(new Date().toISOString())).toBe("just now");
  });
  it("treats naive backend timestamps as UTC, not local", () => {
    // Backend emits "2026-09-05T12:23:00" (no suffix); it must not be parsed
    // as local time, which would shift it by the local UTC offset.
    const naive = new Date().toISOString().replace(/Z$/, "");
    expect(formatRelativeTime(naive)).toBe("just now");
  });
  it("renders Never for null", () => {
    expect(formatRelativeTime(null)).toBe("Never");
  });
});
