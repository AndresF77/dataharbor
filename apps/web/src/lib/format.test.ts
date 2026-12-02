import { formatAge, formatMinutes, isLayer } from "./format";

describe("formatMinutes", () => {
  it.each([
    [0, "0 min"],
    [45, "45 min"],
    [60, "1 h"],
    [90, "1 h 30 min"],
    [1440, "1 d"],
    [1560, "1 d 2 h"],
    [525600, "365 d"],
  ])("%i → %s", (minutes, text) => {
    expect(formatMinutes(minutes)).toBe(text);
  });

  it("rejects negative and non-finite values", () => {
    expect(formatMinutes(-1)).toBe("—");
    expect(formatMinutes(Number.NaN)).toBe("—");
  });
});

describe("formatAge", () => {
  it("describes missing, recent and older updates", () => {
    expect(formatAge(null)).toBe("never updated");
    expect(formatAge(59)).toBe("under a minute ago");
    expect(formatAge(60)).toBe("1 min ago");
    expect(formatAge(26 * 3600 + 59)).toBe("1 d 2 h ago");
  });
});

it("isLayer accepts only the three layers", () => {
  expect(isLayer("raw")).toBe(true);
  expect(isLayer("mart")).toBe(true);
  expect(isLayer("RAW")).toBe(false);
  expect(isLayer(null)).toBe(false);
});
