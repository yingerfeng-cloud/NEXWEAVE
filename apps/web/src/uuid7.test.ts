import { afterEach, describe, expect, it, vi } from "vitest";
import { newUuid7 } from "./uuid7";

afterEach(() => vi.restoreAllMocks());

describe("stable UUIDv7 identifiers", () => {
  it("encodes the millisecond timestamp with the UUIDv7 version and RFC variant", () => {
    const timestamp = Date.UTC(2026, 9, 25, 8, 30, 45, 123);
    vi.spyOn(Date, "now").mockReturnValue(timestamp);
    const id = newUuid7();
    expect(id).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
    );
    expect(Number.parseInt(id.replaceAll("-", "").slice(0, 12), 16)).toBe(
      timestamp,
    );
  });

  it("keeps distinct random IDs when several checks start within one millisecond", () => {
    vi.spyOn(Date, "now").mockReturnValue(1_792_914_645_123);
    expect(new Set(Array.from({ length: 32 }, () => newUuid7())).size).toBe(32);
  });
});
