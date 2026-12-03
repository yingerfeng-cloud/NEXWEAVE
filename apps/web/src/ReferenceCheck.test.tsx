import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, it, expect, vi } from "vitest";
import { ReferenceCheck } from "./ReferenceCheck";
import { ReferenceSourceRow } from "./ReferenceSourceRow";
import { NexweaveApi, ApiError } from "./api";
import type { CheckInput, CheckRecord } from "./referenceTypes";

const browserMethods = [
  [
    HTMLDialogElement.prototype,
    "showModal",
    function (this: HTMLDialogElement) {
      this.setAttribute("open", "");
    },
  ],
  [HTMLElement.prototype, "scrollIntoView", vi.fn()],
] as const;
const originalMethods = browserMethods.map(([prototype, name]) =>
  Object.getOwnPropertyDescriptor(prototype, name),
);

beforeEach(() => {
  for (const [prototype, name, value] of browserMethods)
    Object.defineProperty(prototype, name, { configurable: true, value });
});
afterEach(() => {
  cleanup();
  browserMethods.forEach(([prototype, name], index) => {
    const original = originalMethods[index];
    if (original) Object.defineProperty(prototype, name, original);
    else Reflect.deleteProperty(prototype, name);
  });
});

// Explicit synthetic UI fixtures; real CSV and HTTP/browser acceptance is recorded separately.
function setup({
  failSave = true,
  failRefresh = false,
  initialChecks = [] as CheckRecord[],
  saveGate = Promise.resolve(),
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
    categories: ["暂无法判断", "工况差异"],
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
  const rows = [1, 2].map((index) => ({
    id: `fixture:${index}`,
    source_year: 2014,
    row_index: index,
    values: { a: 1 },
    quality_flags: [],
    result: { ...result, observation_id: `fixture:${index}` },
  }));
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
        return { total: rows.length, items: rows };
      if (path === "/runs/run-fixture/observations/fixture:2")
        return { observation: rows[1], result: rows[1].result, checklist: [] };
      if (path === "/runs/run-fixture/observations/fixture%3A2/source-row")
        return {
          observation_id: rows[1].id,
          source_version_id: "frozen-source-version",
          filename: "synthetic.csv",
          sha256: "synthetic-csv-hash",
          row_index: 2,
          columns: ["TAT"],
          cells: ["549.350"],
        };
      if (path.startsWith("/checks/") && body) {
        await saveGate;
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
  it("shows a missing original row without showing a different row", async () => {
    const reference = vi
      .fn()
      .mockRejectedValue(
        new ApiError(
          "Original row unavailable",
          404,
          "REFERENCE_SOURCE_ROW_NOT_FOUND",
        ),
      );
    render(
      <ReferenceSourceRow
        api={{ reference } as unknown as NexweaveApi}
        spaceId="test-space"
        runId="fixed-run"
        observationId="dataset:27"
        onClose={vi.fn()}
      />,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "找不到该数据行",
    );
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(reference).toHaveBeenCalledWith(
      "test-space",
      "/runs/fixed-run/observations/dataset%3A27/source-row",
    );
  });

  it("opens the selected original row and retains filters and review selection after closing", async () => {
    const { api, request } = setup();
    render(<ReferenceCheck api={api} spaceId="test-space" />);
    await screen.findByLabelText("选择2014记录1");
    fireEvent.change(screen.getByLabelText("年度"), {
      target: { value: "2014" },
    });
    fireEvent.click(await screen.findByLabelText("选择2014记录1"));
    const checkbox = screen.getByLabelText("选择2014记录2");
    fireEvent.click(checkbox);
    const row = checkbox.closest("tr")!;
    fireEvent.click(within(row).getByRole("button", { name: "查看证据" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "查看此记录的原始行" }),
    );
    const dialog = screen.getByRole("dialog", { name: "原始 CSV 数据行" });
    expect(await within(dialog).findByText("549.350")).toBeVisible();
    expect(request).toHaveBeenCalledWith(
      "test-space",
      "/runs/run-fixture/observations/fixture%3A2/source-row",
    );
    fireEvent(dialog, new Event("close"));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByLabelText("年度")).toHaveValue("2014");
    expect(screen.getByLabelText("选择2014记录1")).toBeChecked();
    expect(checkbox).toBeChecked();
  });

  it("clears all manual fields when the selection or run changes", async () => {
    const { api, request } = setup({ failSave: false });
    render(<ReferenceCheck api={api} spaceId="test-space" />);
    const first = await screen.findByLabelText("选择2014记录1");
    const second = screen.getByLabelText("选择2014记录2");
    const form = {
      category: screen.getByLabelText("人工分类"),
      basis: screen.getByLabelText("核查依据 / 实际检查结果"),
      missing: screen.getByLabelText("待补信息"),
      notes: screen.getByLabelText("备注"),
    };
    function fillDraft() {
      fireEvent.change(form.category, { target: { value: "工况差异" } });
      for (const field of [form.basis, form.missing, form.notes])
        fireEvent.change(field, { target: { value: "上一对象的意见" } });
    }
    function expectEmptyDraft() {
      expect(form.category).toHaveValue("暂无法判断");
      for (const field of [form.basis, form.missing, form.notes])
        expect(field).toHaveValue("");
      expect(screen.getByRole("button", { name: "保存草稿" })).toBeDisabled();
    }
    fireEvent.click(first);
    fillDraft();
    fireEvent.click(second);
    expectEmptyDraft();
    fillDraft();
    fireEvent.click(first);
    expectEmptyDraft();
    fillDraft();
    fireEvent.change(screen.getByLabelText("分析版本"), {
      target: { value: "run-fixture-next" },
    });
    fireEvent.click(await screen.findByLabelText("选择2014记录2"));
    expectEmptyDraft();
    expect(request.mock.calls.filter((call) => call[2])).toHaveLength(0);
  });

  it("does not apply an in-flight save response to a new selection", async () => {
    let finishSave!: () => void;
    const saveGate = new Promise<void>((resolve) => {
      finishSave = resolve;
    });
    const { api, request } = setup({ failSave: false, saveGate });
    render(<ReferenceCheck api={api} spaceId="test-space" />);
    const first = await screen.findByLabelText("选择2014记录1");
    fireEvent.click(first);
    const basis = screen.getByLabelText("核查依据 / 实际检查结果");
    const save = screen.getByRole("button", { name: "保存草稿" });
    fireEvent.change(basis, { target: { value: "记录 A 的意见" } });
    fireEvent.click(save);
    fireEvent.click(first);
    fireEvent.click(screen.getByLabelText("选择2014记录2"));
    fireEvent.change(basis, { target: { value: "记录 B 的意见" } });
    finishSave();
    await waitFor(() => expect(save).toBeEnabled());
    expect(basis).toHaveValue("记录 B 的意见");
    expect(screen.queryByText(/保存时的数值证据/)).not.toBeInTheDocument();
    fireEvent.click(save);
    await screen.findByText(/核查已保存草稿 · 版本 1/);
    const [firstWrite, secondWrite] = request.mock.calls.filter(
      (call) => call[2],
    );
    expect(secondWrite[1]).not.toBe(firstWrite[1]);
    expect(firstWrite[2]).toMatchObject({
      observation_ids: ["fixture:1"],
      basis: "记录 A 的意见",
    });
    expect(secondWrite[2]).toMatchObject({
      observation_ids: ["fixture:2"],
      basis: "记录 B 的意见",
      expected_version: 0,
    });
  });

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
