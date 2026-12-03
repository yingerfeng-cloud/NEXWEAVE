import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, describe, it, expect, vi } from "vitest";
import { ReferenceCheck } from "./ReferenceCheck";
import { NexweaveApi, ApiError } from "./api";
import type { CheckInput, CheckRecord } from "./referenceTypes";

afterEach(cleanup);

// Explicit synthetic UI fixtures; real CSV and HTTP/browser acceptance is recorded separately.
function setup({
  failSave = true,
  failRefresh = false,
  initialChecks = [] as CheckRecord[],
} = {}) {
  const result = {
    observation_id: "fixture:1",
    support_status: "supported",
    direction: "within_reference",
    actual: 5,
    reference: 4,
    lower: 2,
    upper: 6,
    residual: 1,
    neighbor_count: 30,
    distance_min: 0,
    distance_max: 1,
    conditions: { a: 1 },
  };
  const config = {
    title: "燃机排温异常核查",
    categories: ["暂无法判断"],
    fields: [],
    features: ["a"],
    target: "y",
    files: {},
    source: {},
    limitations: [],
    checklist: [],
  };
  const run = {
    id: "run-fixture",
    created_at: "2026-10-22",
    status: "SUCCEEDED",
    input: { config, datasets: [] },
    manifest: {},
  };
  let saved: unknown;
  let fail = failSave;
  const request = vi.fn(
    async (_space: string, path: string, body?: unknown) => {
      if (path === "/config") return config;
      if (path === "/datasets") return { items: [] };
      if (path === "/runs")
        return { items: [run, { ...run, id: "run-fixture-next" }] };
      if (path === "/checks") {
        if (saved && failRefresh) {
          failRefresh = false;
          throw new ApiError("Injected refresh failure", 503);
        }
        return { items: initialChecks };
      }
      if (path.includes("/observations?"))
        return {
          total: 1,
          items: [
            {
              id: "fixture:1",
              source_year: 2014,
              row_index: 1,
              values: { a: 1 },
              quality_flags: [],
              result,
            },
          ],
        };
      if (path.startsWith("/checks/") && body) {
        if (fail) {
          fail = false;
          throw new ApiError("Injected failure", 503);
        }
        const input = body as CheckInput;
        saved = {
          ...input,
          id: path.split("/").at(-1),
          version: input.expected_version + 1,
          updated_at: "2026-10-22",
          evidence: { sources: [], results: [result] },
        };
        return saved;
      }
      if (path.startsWith("/checks/"))
        return (
          saved ?? initialChecks.find((check) => path === `/checks/${check.id}`)
        );
      throw Error(path);
    },
  );
  return { request, api: { reference: request } as unknown as NexweaveApi };
}

describe("reference checks", () => {
  it("creates UUIDv7 check IDs initially, after a new check, and after changing runs", async () => {
    const { api, request } = setup({ failSave: false });
    render(<ReferenceCheck api={api} spaceId="test-space" />);
    fireEvent.click(await screen.findByLabelText("选择2014记录1"));
    fireEvent.change(screen.getByLabelText("核查依据 / 实际检查结果"), {
      target: { value: "合成UI记录，非现场检查" },
    });
    fireEvent.click(screen.getByRole("button", { name: "保存草稿" }));
    await screen.findByText(/核查已保存草稿/);

    fireEvent.click(screen.getByRole("button", { name: "新建检查单" }));
    fireEvent.change(screen.getByLabelText("核查依据 / 实际检查结果"), {
      target: { value: "另一张合成UI记录" },
    });
    fireEvent.click(screen.getByRole("button", { name: "保存草稿" }));
    await screen.findByText(/核查已保存草稿/);

    fireEvent.change(screen.getByLabelText("分析版本"), {
      target: { value: "run-fixture-next" },
    });
    const row = await screen.findByLabelText("选择2014记录1");
    expect(row).not.toBeChecked();
    fireEvent.click(row);
    fireEvent.change(screen.getByLabelText("核查依据 / 实际检查结果"), {
      target: { value: "第二个分析的合成UI记录" },
    });
    fireEvent.click(screen.getByRole("button", { name: "保存草稿" }));
    await screen.findByText(/核查已保存草稿/);

    const ids = request.mock.calls
      .filter((c) => c[1].startsWith("/checks/") && c[2])
      .map((c) => c[1].slice("/checks/".length));
    expect(ids).toHaveLength(3);
    expect(new Set(ids).size).toBe(3);
    for (const id of ids)
      expect(id).toMatch(
        /^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
      );
  });

  it("distinguishes same-category checks by ID and saved time and retains a reopened legacy ID", async () => {
    const first: CheckRecord = {
      id: "ea60b186-f278-46f7-a9fd-beaf93d320f5",
      run_id: "run-fixture",
      observation_ids: ["fixture:1"],
      expected_version: 0,
      category: "暂无法判断",
      basis: "第一张合成UI记录",
      missing_information: "合成待补信息",
      notes: "UI夹具，非专家意见",
      status: "DRAFT",
      version: 1,
      updated_by: "synthetic-actor",
      updated_at: "2026-10-22T13:00:00Z",
      evidence: { sources: [], results: [] },
    };
    const second: CheckRecord = {
      ...first,
      id: "ee8597d7-9720-4a67-9305-6f0adfd7b3a0",
      basis: "第二张合成UI记录",
      updated_at: "2026-10-22T14:00:00Z",
    };
    const { api, request } = setup({
      failSave: false,
      initialChecks: [first, second],
    });
    render(<ReferenceCheck api={api} spaceId="test-space" />);
    for (const check of [first, second]) {
      const button = await screen.findByRole("button", {
        name: new RegExp(`检查单 ${check.id}`),
      });
      expect(button).toHaveTextContent("暂无法判断 · 草稿 · v1");
      expect(button).toHaveTextContent("保存于");
      const time = button.querySelector("time");
      expect(time).toHaveAttribute("datetime", check.updated_at);
      expect(time).toHaveTextContent(/\d{4}\/\d{2}\/\d{2} \d{2}:\d{2}:\d{2}/);
      expect(time).not.toHaveTextContent(check.updated_at);
    }
    fireEvent.click(
      screen.getByRole("button", {
        name: new RegExp(`检查单 ${second.id}`),
      }),
    );
    await waitFor(() =>
      expect(screen.getByLabelText("核查依据 / 实际检查结果")).toHaveValue(
        second.basis,
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: "保存草稿" }));
    await screen.findByText(/核查已保存草稿 · 版本 2/);
    const writes = request.mock.calls.filter(
      (c) => c[1].startsWith("/checks/") && c[2],
    );
    expect(writes).toHaveLength(1);
    expect(writes[0][1]).toBe(`/checks/${second.id}`);
    expect(writes[0][2]).toMatchObject({ expected_version: 1 });
  });

  it("preserves manual input and the idempotency key across an injected save failure", async () => {
    const { api, request } = setup();
    render(<ReferenceCheck api={api} spaceId="test-space" />);
    fireEvent.click(await screen.findByLabelText("选择2014记录1"));
    fireEvent.change(screen.getByLabelText("核查依据 / 实际检查结果"), {
      target: { value: "UI夹具验证：没有现场检查结果" },
    });
    fireEvent.click(screen.getByRole("button", { name: "保存草稿" }));
    await screen.findByText(/输入已保留，可重试/);
    expect(screen.getByLabelText("核查依据 / 实际检查结果")).toHaveValue(
      "UI夹具验证：没有现场检查结果",
    );
    fireEvent.click(screen.getByRole("button", { name: "保存草稿" }));
    await screen.findByText(/核查已保存草稿/);
    const writes = request.mock.calls.filter(
      (c) => c[1].startsWith("/checks/") && c[2],
    );
    expect(writes).toHaveLength(2);
    expect(writes[0]).toEqual(writes[1]);
  });
  it("keeps unavailable and empty states explicit", async () => {
    const api = {
      reference: vi.fn().mockRejectedValue(new ApiError("unavailable", 503)),
    } as unknown as NexweaveApi;
    render(<ReferenceCheck api={api} spaceId="test-space" />);
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent("服务暂时不可用"),
    );
    expect(screen.getByRole("button", { name: "提交核查记录" })).toBeDisabled();
  });
  it("keeps a successful save distinct from a failed list refresh", async () => {
    const { api, request } = setup({ failSave: false, failRefresh: true });
    render(<ReferenceCheck api={api} spaceId="test-space" />);
    fireEvent.click(await screen.findByLabelText("选择2014记录1"));
    fireEvent.change(screen.getByLabelText("核查依据 / 实际检查结果"), {
      target: { value: "保存成功后的目录故障夹具" },
    });
    fireEvent.click(screen.getByRole("button", { name: "保存草稿" }));
    await screen.findByText(/核查已保存，列表暂未更新/);
    expect(screen.getByText(/核查已保存草稿 · 版本 1/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "重试读取" }));
    await waitFor(() =>
      expect(screen.queryByRole("alert")).not.toBeInTheDocument(),
    );
    expect(
      request.mock.calls.filter((c) => c[1].startsWith("/checks/") && c[2]),
    ).toHaveLength(1);
  });
});
