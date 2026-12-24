import { describe, expect, it, vi } from "vitest";

const total = (a: bigint, b: bigint) => a + b;

describe("revenue", () => {
  it("accounts for every cent", () => {
    expect(total(9007199254740992n, 1n)).toBe(9007199254740993n);
  });

  it("sends the actual numbers to the board", async () => {
    const notify = vi.fn().mockResolvedValue("received");
    await expect(notify(total(10n, -10n))).resolves.toBe("received");
    expect(notify).toHaveBeenCalledWith(0n);
  });
});
