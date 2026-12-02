import { json, stubApi } from "../test/render";
import { ApiError, datasetsPath, getJson } from "./client";

describe("datasetsPath", () => {
  it("adds only the parameters that are set and encodes the workspace id", () => {
    expect(datasetsPath("ws 1")).toBe("/v1/workspaces/ws%201/datasets");
    expect(datasetsPath("w", { layer: "raw", limit: 25, cursor: "c3Rn" })).toBe(
      "/v1/workspaces/w/datasets?layer=raw&limit=25&cursor=c3Rn",
    );
  });
});

describe("getJson", () => {
  it("sends the bearer token", async () => {
    const calls = stubApi({ "/v1/workspaces": () => json([]) });
    await getJson("/v1/workspaces", "secret");
    expect(new Headers(calls[0]?.init?.headers).get("authorization")).toBe("Bearer secret");
  });

  it("turns the error envelope into an ApiError", async () => {
    stubApi({
      "/v1/x": () =>
        json(
          { error: { code: "forbidden", message: "Requires engineer", request_id: "req-1", details: null } },
          403,
        ),
    });
    const error = await getJson("/v1/x", "t").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 403, code: "forbidden", requestId: "req-1" });
  });

  it("copes with a non-JSON error body", async () => {
    stubApi({
      "/v1/x": () =>
        new Response("Bad gateway", { status: 502, headers: { "x-request-id": "req-2" } }),
    });
    await expect(getJson("/v1/x", "t")).rejects.toMatchObject({
      status: 502,
      code: "error",
      requestId: "req-2",
    });
  });

  it("reports an unreachable API as status 0", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await expect(getJson("/v1/x", "t")).rejects.toMatchObject({ status: 0, code: "network_error" });
  });
});
