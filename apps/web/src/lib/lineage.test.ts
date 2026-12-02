import { distanceLabel, groupByDistance, parseDepth } from "./lineage";

describe("parseDepth", () => {
  it.each([
    [null, 3],
    ["1", 1],
    ["10", 10],
    ["4", 3],
    ["11", 3],
    ["0", 3],
    ["abc", 3],
    ["", 3],
  ])("%s → %i", (raw, depth) => {
    expect(parseDepth(raw)).toBe(depth);
  });
});

it("groups related datasets by distance, nearest first and names sorted", () => {
  const groups = groupByDistance([
    { dataset_id: "c", name: "raw_payments", layer: "raw", distance: 2 },
    { dataset_id: "b", name: "stg_orders", layer: "staging", distance: 1 },
    { dataset_id: "a", name: "raw_orders", layer: "raw", distance: 2 },
  ]);
  expect(groups.map((g) => [g.distance, g.items.map((i) => i.name)])).toEqual([
    [1, ["stg_orders"]],
    [2, ["raw_orders", "raw_payments"]],
  ]);
  expect(groupByDistance([])).toEqual([]);
});

it("labels distances", () => {
  expect(distanceLabel(1)).toBe("Direct");
  expect(distanceLabel(3)).toBe("3 steps away");
});
