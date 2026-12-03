import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, messageOf, NexweaveApi } from "./api";
import { ReferenceSourceRow } from "./ReferenceSourceRow";
import { newUuid7 } from "./uuid7";
import type { SourceUploadSession, KnowledgeRelease } from "./types";
import type {
  ReferenceConfig,
  Dataset,
  ReferenceRun,
  Observation,
  Detail,
  CheckInput,
  CheckRecord,
} from "./referenceTypes";
import "./reference.css";

const labels: Record<string, string> = {
  supported: "可计算",
  invalid_input: "数据质量不满足",
  insufficient_reference: "参考样本不足",
  insufficient_calibration: "校准不足",
  out_of_distribution: "分布外",
  insufficient_neighbors: "邻域不足",
  above_reference: "高于参考",
  below_reference: "低于参考",
  within_reference: "参考区间内",
  QUEUED: "排队中",
  RUNNING: "计算中",
  SUCCEEDED: "已完成",
  FAILED: "计算失败",
  CANCELLED: "已取消",
  DRAFT: "草稿",
  SUBMITTED: "已提交",
};
const fmt = (n: number | null | undefined) => (n == null ? "—" : n.toFixed(4));
const formatSavedAt = (value: string) =>
  new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(new Date(value));
const errorText = (e: unknown) =>
  e instanceof ApiError && e.code === "DATASET_INVALID"
    ? e.rawMessage
    : messageOf(e);
const defaultCategory = "暂无法判断";

export function ReferenceCheck({
  api,
  spaceId,
}: {
  api: NexweaveApi;
  spaceId: string;
}) {
  const [config, setConfig] = useState<ReferenceConfig>();
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [runs, setRuns] = useState<ReferenceRun[]>([]);
  const [runId, setRunId] = useState("");
  const [rows, setRows] = useState<Observation[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [filters, setFilters] = useState({
    year: "",
    status: "",
    direction: "",
    field: "",
    minimum: "",
    maximum: "",
  });
  const [selected, setSelected] = useState<string[]>([]);
  const [detail, setDetail] = useState<Detail>();
  const [sourceObservationId, setSourceObservationId] = useState<string>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [importing, setImporting] = useState(false);
  const [importMessage, setImportMessage] = useState("");
  const [checkId, setCheckId] = useState<string>(() => newUuid7());
  const [version, setVersion] = useState(0);
  const [saved, setSaved] = useState<CheckRecord>();
  const [checks, setChecks] = useState<CheckRecord[]>([]);
  const [category, setCategory] = useState(defaultCategory);
  const [basis, setBasis] = useState("");
  const [missing, setMissing] = useState("");
  const [notes, setNotes] = useState("");
  const [releases, setReleases] = useState<KnowledgeRelease[]>([]);
  const [releaseId, setReleaseId] = useState("");
  const [knowledge, setKnowledge] = useState<{
    message: string;
    items: {
      statement: string;
      citation: { source_version_id: string; source_anchor_id: string };
    }[];
  }>();
  const uploadCancel = useRef(false);
  const controller = useRef<AbortController | null>(null);
  const generation = useRef(0);
  const detailRequest = useRef(0);
  const checkContext = useRef(0);
  const saveRequest = useRef<{ body: string; key: string } | undefined>(
    undefined,
  );
  const runRequest = useRef<{ signature: string; key: string } | undefined>(
    undefined,
  );
  const detailPanel = useRef<HTMLElement>(null);
  useEffect(() => {
    if (detail)
      detailPanel.current?.scrollIntoView({
        behavior: "smooth",
        block: "start",
      });
  }, [detail]);
  const run = runs.find((r) => r.id === runId);
  const read = useCallback(
    <T,>(path: string) => api.reference<T>(spaceId, path),
    [api, spaceId],
  );
  const refresh = useCallback(async () => {
    const [c, d, r, ck] = await Promise.all([
      read<ReferenceConfig>("/config"),
      read<{ items: Dataset[] }>("/datasets"),
      read<{ items: ReferenceRun[] }>("/runs"),
      read<{ items: CheckRecord[] }>("/checks"),
    ]);
    setConfig(c);
    setDatasets(d.items);
    setRuns(r.items);
    setChecks(ck.items);
    setRunId(
      (prev) =>
        prev ||
        r.items.find((x) => x.status === "SUCCEEDED")?.id ||
        r.items[0]?.id ||
        "",
    );
  }, [read]);
  useEffect(() => {
    if (!spaceId) return;
    let active = true;
    setLoading(true);
    refresh()
      .catch((e) => active && setError(errorText(e)))
      .finally(() => active && setLoading(false));
    const requestGeneration = generation;
    const detailGeneration = detailRequest;
    return () => {
      active = false;
      requestGeneration.current++;
      detailGeneration.current++;
      uploadCancel.current = true;
      controller.current?.abort();
    };
  }, [refresh, spaceId]);
  useEffect(() => {
    if (!run || !["QUEUED", "RUNNING"].includes(run.status)) return;
    let active = true;
    const id = window.setInterval(() => {
      read<ReferenceRun>(`/runs/${run.id}`)
        .then((r) => {
          if (active)
            setRuns((prev) => prev.map((x) => (x.id === r.id ? r : x)));
        })
        .catch((e) => active && setError(errorText(e)));
    }, 2000);
    return () => {
      active = false;
      clearInterval(id);
    };
  }, [read, run]);
  const loadRows = useCallback(async () => {
    const serial = ++generation.current;
    setRows([]);
    setTotal(0);
    if (!runId || run?.status !== "SUCCEEDED") return;
    setLoading(true);
    const q = new URLSearchParams({ offset: String(offset), limit: "25" });
    Object.entries(filters).forEach(([k, v]) => {
      if (v) q.set(k, v);
    });
    try {
      const data = await read<{ items: Observation[]; total: number }>(
        `/runs/${runId}/observations?${q}`,
      );
      if (serial === generation.current) {
        setRows(data.items);
        setTotal(data.total);
      }
    } catch (e) {
      if (serial === generation.current) setError(errorText(e));
    } finally {
      if (serial === generation.current) setLoading(false);
    }
  }, [read, runId, run?.status, filters, offset]);
  useEffect(() => {
    void loadRows();
  }, [loadRows]);
  function resetCheck(message = "") {
    checkContext.current++;
    saveRequest.current = undefined;
    setSaved(undefined);
    setCheckId(newUuid7());
    setVersion(0);
    setCategory(defaultCategory);
    setBasis("");
    setMissing("");
    setNotes("");
    setNotice(message);
  }
  const switchedTargetNotice =
    saved || basis || missing || notes || category !== defaultCategory
      ? "核查对象已切换。请为当前选中记录填写意见。"
      : "";
  function chooseRun(id: string) {
    detailRequest.current++;
    if (id !== runId) {
      generation.current++;
      setRows([]);
      setTotal(0);
    }
    setRunId(id);
    setSelected([]);
    setDetail(undefined);
    setSourceObservationId(undefined);
    setKnowledge(undefined);
    resetCheck(switchedTargetNotice);
    setOffset(0);
  }
  function selectObservation(id: string, checked: boolean) {
    if (checked && selected.length >= 100) return;
    resetCheck(switchedTargetNotice);
    setSelected(
      checked ? [...selected, id] : selected.filter((item) => item !== id),
    );
  }
  async function importFiles(files: FileList | null) {
    if (!files || !config) return;
    setImporting(true);
    setError("");
    uploadCancel.current = false;
    try {
      for (const file of Array.from(files)) {
        if (uploadCancel.current) break;
        if (!config.files[file.name])
          throw new Error("请选择白名单 gt_2011.csv 至 gt_2015.csv");
        setImportMessage(`${file.name}：核验哈希与原始文件`);
        const hash =
          "sha256:" +
          Array.from(
            new Uint8Array(
              await crypto.subtle.digest("SHA-256", await file.arrayBuffer()),
            ),
          )
            .map((x) => x.toString(16).padStart(2, "0"))
            .join("");
        const existing = datasets.find((d) => d.sha256 === hash.slice(7));
        let sourceId = existing?.source_version_id;
        let session: SourceUploadSession | undefined;
        if (!sourceId) {
          session = await api.createSourceUpload(spaceId, {
            filename: file.name,
            content_type: "text/csv",
            expected_size: file.size,
            expected_checksum: hash,
            display_name: file.name,
            description: config.source.uri + " · " + config.source.license,
            classification: "PUBLIC",
            tags: ["reference-input"],
          });
          controller.current = new AbortController();
          try {
            await api.uploadSourceContent(
              session,
              file,
              controller.current.signal,
            );
            if (uploadCancel.current) {
              await api.abortSourceUpload(session.id);
              break;
            }
            const uploaded = await api.completeSourceUpload(
              session.id,
              hash,
              file.size,
            );
            sourceId = uploaded.source_version_id;
            setImportMessage(
              `${file.name}：原始文件已保留，等待安全扫描与解析`,
            );
            let ready = false;
            for (let n = 0; n < 180; n++) {
              if (uploadCancel.current) break;
              const job = await api.parseJob(uploaded.parse_job_id);
              if (job.status === "SUCCEEDED") {
                ready = true;
                break;
              }
              if (
                [
                  "FAILED",
                  "CANCELLED",
                  "CANCELED",
                  "REJECTED",
                  "PARTIAL_FAILED",
                ].includes(job.status)
              )
                throw new Error("原始文件解析失败，请在资料中心查看后重试");
              await new Promise((resolve) => setTimeout(resolve, 1000));
            }
            if (uploadCancel.current) break;
            if (!ready)
              throw new Error("解析尚未完成，请稍后在资料中心确认后重新导入");
          } catch (e) {
            await api.abortSourceUpload(session.id).catch(() => undefined);
            throw e;
          }
        }
        if (uploadCancel.current) break;
        const d = await api.reference<Dataset>(
          spaceId,
          "/datasets",
          { source_version_id: sourceId },
          crypto.randomUUID(),
        );
        setDatasets((prev) => [...prev.filter((x) => x.id !== d.id), d]);
        setImportMessage(
          `${d.filename}：${d.row_count} 行，已核验；相同文件不会重复登记`,
        );
      }
    } catch (e) {
      if (!uploadCancel.current)
        setError(
          e instanceof ApiError
            ? errorText(e)
            : e instanceof Error
              ? e.message
              : "导入失败",
        );
    } finally {
      setImporting(false);
      controller.current = null;
      if (uploadCancel.current)
        setImportMessage(
          "已取消：未登记后续数据集，原始资料如已上传仍保留于资料中心",
        );
      await refresh().catch((e) => setError(errorText(e)));
    }
  }
  async function startRun(retry = false) {
    setBusy(true);
    setError("");
    const path = retry ? `/runs/${runId}/retry` : "/runs";
    const body = retry ? {} : { dataset_ids: datasets.map((d) => d.id) };
    const signature = JSON.stringify({ path, body });
    if (runRequest.current?.signature !== signature)
      runRequest.current = { signature, key: crypto.randomUUID() };
    try {
      const r = await api.reference<ReferenceRun>(
        spaceId,
        path,
        body,
        runRequest.current.key,
      );
      runRequest.current = undefined;
      setRuns((prev) => [r, ...prev.filter((x) => x.id !== r.id)]);
      chooseRun(r.id);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  async function openDetail(row: Observation) {
    const serial = ++detailRequest.current;
    setDetail(undefined);
    setKnowledge(undefined);
    try {
      const d = await read<Detail>(`/runs/${runId}/observations/${row.id}`);
      if (serial === detailRequest.current) setDetail(d);
    } catch (e) {
      if (serial === detailRequest.current) setError(errorText(e));
    }
  }
  async function save(status: "DRAFT" | "SUBMITTED") {
    const context = checkContext.current;
    const input: CheckInput = {
      run_id: runId,
      observation_ids: selected,
      expected_version: version,
      category,
      basis,
      missing_information: missing,
      notes,
      status,
    };
    const encoded = JSON.stringify(input);
    if (saveRequest.current?.body !== encoded)
      saveRequest.current = { body: encoded, key: crypto.randomUUID() };
    setBusy(true);
    setError("");
    try {
      const r = await api.reference<CheckRecord>(
        spaceId,
        `/checks/${checkId}`,
        input,
        saveRequest.current.key,
        "PUT",
      );
      if (context === checkContext.current) {
        setSaved(r);
        setVersion(r.version);
        setNotice(
          `核查已${status === "DRAFT" ? "保存草稿" : "提交"} · 版本 ${r.version}`,
        );
        saveRequest.current = undefined;
      }
      await refresh().catch((e) => {
        if (context === checkContext.current)
          setError(`核查已保存，列表暂未更新；请重试读取。${errorText(e)}`);
      });
    } catch (e) {
      if (context === checkContext.current)
        setError(`${errorText(e)} 输入已保留，可重试。`);
    } finally {
      setBusy(false);
    }
  }
  async function reopen(id: string, v?: number) {
    const context = ++checkContext.current;
    setBusy(true);
    setError("");
    try {
      const r = await read<CheckRecord>(
        `/checks/${id}${v ? `?version=${v}` : ""}`,
      );
      if (context !== checkContext.current) return;
      chooseRun(r.run_id);
      setCheckId(r.id);
      setVersion(r.version);
      setSaved(r);
      setSelected(r.observation_ids);
      setCategory(r.category);
      setBasis(r.basis);
      setMissing(r.missing_information);
      setNotes(r.notes);
      setNotice(`已重新打开版本 ${r.version}：展示保存时结果，不自动重算`);
    } catch (e) {
      if (context === checkContext.current) setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  const checkFieldsDisabled = !selected.length || saved?.status === "SUBMITTED";
  if (!spaceId) return <p>请先选择知识空间。</p>;
  return (
    <main className="reference-page">
      <header>
        <p className="eyebrow">运行记录 · 参考比较 · 人工核查</p>
        <h1>{config?.title ?? "排温异常核查"}</h1>
        <p>整理偏差线索与来源证据，由人记录核查意见。偏差不等于故障。</p>
      </header>
      {error && (
        <div role="alert" className="reference-alert">
          {error}
          <button
            onClick={() => {
              setError("");
              void refresh()
                .then(loadRows)
                .catch((e) => setError(errorText(e)));
            }}
          >
            重试读取
          </button>
        </div>
      )}
      {notice && <p role="status">{notice}</p>}
      <section className="panel">
        <h2>1 · 导入与参考版本</h2>
        <label>
          年度 CSV（原件保留）
          <input
            aria-label="导入年度CSV"
            type="file"
            accept=".csv"
            multiple
            disabled={importing}
            onChange={(e) => {
              void importFiles(e.target.files);
              e.target.value = "";
            }}
          />
        </label>
        {importing && (
          <button
            onClick={() => {
              uploadCancel.current = true;
              controller.current?.abort();
            }}
          >
            取消导入
          </button>
        )}
        <p role="status">{importMessage}</p>
        {!datasets.length && !loading && (
          <p>尚无已核验数据集。请导入 2011—2015 年度文件。</p>
        )}
        {datasets.map((d) => (
          <details key={d.id}>
            <summary>
              {d.filename} · {d.row_count.toLocaleString()} 行 · 质量标记{" "}
              {Object.values(d.quality_summary).reduce((a, b) => a + b, 0)}
            </summary>
            <p>
              SHA256 <code>{d.sha256}</code>
            </p>
            <p>
              {Object.entries(d.quality_summary)
                .map(([k, n]) => `${k}: ${n}`)
                .join("；") || "无行级质量标记"}
            </p>
            <a href={`/source-versions/${d.source_version_id}/preview`}>
              查看原始来源
            </a>
          </details>
        ))}
        <details>
          <summary>字段映射、单位和数据限制</summary>
          <p>
            {config?.source.license} ·{" "}
            <a href={config?.source.uri}>数据来源与 DOI</a> ·{" "}
            {config?.source.changes}
          </p>
          <p>
            {config?.fields
              .map((f) => `${f.key} = ${f.label} (${f.unit})`)
              .join("；")}
          </p>
          <ul>
            {config?.limitations.map((x) => (
              <li key={x}>{x}</li>
            ))}
          </ul>
        </details>
        <div className="reference-actions">
          <button
            className="primary"
            disabled={busy || datasets.length < 3}
            onClick={() => void startRun()}
          >
            构建新的参考版本
          </button>
          <label>
            分析版本
            <select
              aria-label="分析版本"
              value={runId}
              onChange={(e) => chooseRun(e.target.value)}
            >
              <option value="">选择运行</option>
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.created_at} · {labels[r.status]}
                </option>
              ))}
            </select>
          </label>
        </div>
        {run && (
          <p role="status">
            {labels[run.status]}{" "}
            {run.delivery_error &&
              (run.status === "CANCELLED"
                ? "取消已保存，任务服务恢复后同步停止；不会发布结果"
                : "任务服务不可用，已持久受理；恢复后自动投递，也可取消")}{" "}
            {run.error_code && `错误：${run.error_code}`} <code>{run.id}</code>
          </p>
        )}
        {run && ["QUEUED", "RUNNING"].includes(run.status) && (
          <button
            onClick={() =>
              void api
                .reference<ReferenceRun>(
                  spaceId,
                  `/runs/${runId}/cancel`,
                  {},
                  crypto.randomUUID(),
                )
                .then((r) =>
                  setRuns((prev) => prev.map((x) => (x.id === r.id ? r : x))),
                )
                .catch((e) => setError(errorText(e)))
            }
          >
            取消计算
          </button>
        )}
        {run && ["FAILED", "CANCELLED", "SUCCEEDED"].includes(run.status) && (
          <button disabled={busy} onClick={() => void startRun(true)}>
            使用冻结输入重算（新版本）
          </button>
        )}
        {run?.manifest && (
          <details>
            <summary>冻结参数、来源及各年度评价</summary>
            <pre>{JSON.stringify(run.manifest, null, 2)}</pre>
          </details>
        )}
      </section>
      <section className="panel">
        <h2>2 · 选择核查记录</h2>
        <p>
          2011—2012 参考池；2013 校准；2014—2015 留出。选择多条仅组成核查集合。
        </p>
        <div className="reference-filters">
          {(
            [
              [
                "year",
                "年度",
                {
                  "2011": "2011",
                  "2012": "2012",
                  "2013": "2013",
                  "2014": "2014",
                  "2015": "2015",
                },
              ],
              [
                "status",
                "参考状态",
                Object.fromEntries(
                  [
                    "supported",
                    "invalid_input",
                    "insufficient_reference",
                    "insufficient_calibration",
                    "out_of_distribution",
                    "insufficient_neighbors",
                  ].map((x) => [x, labels[x]]),
                ),
              ],
              [
                "direction",
                "偏差方向",
                Object.fromEntries(
                  [
                    "above_reference",
                    "below_reference",
                    "within_reference",
                  ].map((x) => [x, labels[x]]),
                ),
              ],
              [
                "field",
                "原始字段",
                Object.fromEntries(
                  config?.fields.map((f) => [f.key, `${f.key} ${f.label}`]) ??
                    [],
                ),
              ],
            ] as const
          ).map(([key, label, options]) => (
            <label key={key}>
              {label}
              <select
                aria-label={label}
                value={filters[key]}
                onChange={(e) => {
                  setFilters({ ...filters, [key]: e.target.value });
                  setOffset(0);
                }}
              >
                <option value="">全部</option>
                {Object.entries(options).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
          ))}
          <label>
            最小值
            <input
              type="number"
              value={filters.minimum}
              onChange={(e) => {
                setFilters({ ...filters, minimum: e.target.value });
                setOffset(0);
              }}
            />
          </label>
          <label>
            最大值
            <input
              type="number"
              value={filters.maximum}
              onChange={(e) => {
                setFilters({ ...filters, maximum: e.target.value });
                setOffset(0);
              }}
            />
          </label>
        </div>
        {loading && <p role="status">加载中…</p>}
        {!loading && run?.status === "SUCCEEDED" && !rows.length && (
          <p>无匹配记录，请调整筛选。</p>
        )}
        <div className="reference-table">
          <table>
            <thead>
              <tr>
                <th>选中</th>
                <th>年度 / 记录序号</th>
                <th>TAT 实测 ℃</th>
                <th>参考中位数</th>
                <th>残差</th>
                <th>支持 / 方向</th>
                <th>证据</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={`选择${r.source_year}记录${r.row_index}`}
                      checked={selected.includes(r.id)}
                      disabled={saved?.status === "SUBMITTED"}
                      onChange={(e) =>
                        selectObservation(r.id, e.target.checked)
                      }
                    />
                  </td>
                  <td>
                    {r.source_year} / {r.row_index}
                  </td>
                  <td>{fmt(r.result.actual)}</td>
                  <td>{fmt(r.result.reference)}</td>
                  <td>{fmt(r.result.residual)}</td>
                  <td>
                    {labels[r.result.support_status]}{" "}
                    {labels[r.result.direction ?? ""]}
                  </td>
                  <td>
                    <button onClick={() => void openDetail(r)}>查看证据</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p>
          共 {total} 条 · 已选 {selected.length} 条（最多100）
        </p>
        <button
          disabled={offset === 0}
          onClick={() => setOffset(Math.max(0, offset - 25))}
        >
          上一页
        </button>
        <button
          disabled={offset + 25 >= total}
          onClick={() => setOffset(offset + 25)}
        >
          下一页
        </button>
      </section>
      {detail && (
        <section className="panel" ref={detailPanel}>
          <h2>
            3 · {detail.observation.source_year} 年 / 记录{" "}
            {detail.observation.row_index} 的证据
          </h2>
          <p>模板整理，未调用模型。观测事实与经验参考仅构成待核查线索。</p>
          <div className="reference-metrics">
            {[
              ["实测", detail.result.actual],
              ["参考中位数", detail.result.reference],
              ["下界", detail.result.lower],
              ["上界", detail.result.upper],
              ["残差", detail.result.residual],
            ].map(([k, v]) => (
              <div key={k}>
                <span>{k}</span>
                <strong>{fmt(v as number | null)}</strong>
              </div>
            ))}
          </div>
          <p>
            {labels[detail.result.support_status]} ·{" "}
            {labels[detail.result.direction ?? ""]} · 邻域{" "}
            {detail.result.neighbor_count} 条；距离{" "}
            {fmt(detail.result.distance_min)}—{fmt(detail.result.distance_max)}
          </p>
          <p>
            条件：
            {Object.entries(detail.result.conditions)
              .map(([k, v]) => `${k}=${v}`)
              .join("；")}
          </p>
          <p>
            原始字段：
            {Object.entries(detail.observation.values)
              .map(([k, v]) => `${k}=${v ?? "缺失"}`)
              .join("；")}
          </p>
          <p>
            质量：
            {detail.observation.quality_flags.join("；") ||
              "未发现已声明的行级质量问题"}
            。TAT、CDP、AFDP、GTEP、TIT、CO、NOX 不参与选邻。
          </p>
          <details>
            <summary>展开参考邻域及来源行</summary>
            <table>
              <thead>
                <tr>
                  <th>年度 / 行号</th>
                  <th>距离</th>
                  <th>参考 TAT</th>
                  <th>来源</th>
                </tr>
              </thead>
              <tbody>
                {detail.result.neighbors?.map((n) => (
                  <tr key={n.observation_id}>
                    <td>
                      {n.source_year} / {n.row_index}
                    </td>
                    <td>{fmt(n.distance)}</td>
                    <td>{n.values.TAT}</td>
                    <td>
                      <button
                        onClick={() => setSourceObservationId(n.observation_id)}
                      >
                        查看原始行
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
          <p>
            <button
              onClick={() => setSourceObservationId(detail.observation.id)}
            >
              查看此记录的原始行
            </button>{" "}
            · 数据行 {detail.observation.row_index}（不含表头）
          </p>
          <h3>已审核知识</h3>
          <p>
            {knowledge?.message ??
              "未完成知识检索。数值参考不代表已有文献支持。"}
          </p>
          <button
            onClick={() =>
              void api
                .releases(spaceId)
                .then((r) => {
                  setReleases(r.items);
                  if (!r.items.length)
                    setKnowledge({
                      message: "当前空间无可用发布知识；没有适用知识依据",
                      items: [],
                    });
                })
                .catch((e) =>
                  setKnowledge({
                    message: `未完成知识检索：${errorText(e)}`,
                    items: [],
                  }),
                )
            }
          >
            加载发布版本
          </button>
          <select
            aria-label="知识发布版本"
            value={releaseId}
            onChange={(e) => {
              setReleaseId(e.target.value);
              setKnowledge(undefined);
            }}
          >
            <option value="">选择固定 Release</option>
            {releases.map((r) => (
              <option key={r.id} value={r.id}>
                {r.version}
              </option>
            ))}
          </select>
          <button
            disabled={!releaseId}
            onClick={() => {
              const serial = detailRequest.current;
              void api
                .reference<{
                  message: string;
                  items: NonNullable<typeof knowledge>["items"];
                }>(spaceId, `/runs/${runId}/knowledge`, {
                  release_id: releaseId,
                  question: "工况条件化排温参考与测量质量核查",
                })
                .then((k) => {
                  if (serial === detailRequest.current) setKnowledge(k);
                })
                .catch((e) => {
                  if (serial === detailRequest.current)
                    setKnowledge({
                      message: `未完成知识检索：${errorText(e)}`,
                      items: [],
                    });
                });
            }}
          >
            检索适用知识
          </button>
          {knowledge?.items.map((i) => (
            <p key={i.citation.source_anchor_id}>
              {i.statement}{" "}
              <a
                href={`/source-versions/${i.citation.source_version_id}/preview?anchor_id=${i.citation.source_anchor_id}`}
              >
                原文定位
              </a>
            </p>
          ))}
          <h3>证据不足与待补信息</h3>
          <ul>
            {detail.checklist.map((x) => (
              <li key={x}>{x}</li>
            ))}
          </ul>
          <p>
            缺少现场机型、控制策略、仪表点质、故障和检修标签；不能确认根因。
          </p>
        </section>
      )}
      <section className="panel">
        <h2>4 · 人工核查与保存</h2>
        <p>
          本表单对应当前分析版本的 {selected.length} 条选中记录。
          人工意见不形成知识审核批准或故障标签。
        </p>
        <div className="reference-form">
          <label>
            人工分类
            <select
              value={category}
              disabled={checkFieldsDisabled}
              onChange={(e) => setCategory(e.target.value)}
            >
              {config?.categories.map((x) => (
                <option key={x}>{x}</option>
              ))}
            </select>
          </label>
          <label>
            核查依据 / 实际检查结果
            <textarea
              value={basis}
              disabled={checkFieldsDisabled}
              onChange={(e) => setBasis(e.target.value)}
            />
          </label>
          <label>
            待补信息
            <textarea
              value={missing}
              disabled={checkFieldsDisabled}
              onChange={(e) => setMissing(e.target.value)}
            />
          </label>
          <label>
            备注
            <textarea
              value={notes}
              disabled={checkFieldsDisabled}
              onChange={(e) => setNotes(e.target.value)}
            />
          </label>
        </div>
        <div className="reference-actions">
          <button
            disabled={
              busy ||
              !selected.length ||
              !basis.trim() ||
              saved?.status === "SUBMITTED"
            }
            onClick={() => void save("DRAFT")}
          >
            保存草稿
          </button>
          <button
            className="primary"
            disabled={
              busy ||
              !selected.length ||
              !basis.trim() ||
              saved?.status === "SUBMITTED"
            }
            onClick={() => void save("SUBMITTED")}
          >
            提交核查记录
          </button>
          <button onClick={() => resetCheck("新检查单：请填写人工依据")}>
            新建检查单
          </button>
        </div>
        {saved && (
          <div>
            <p>
              检查单 {saved.id} · 版本 {saved.version} · {labels[saved.status]}{" "}
              · 保存于{" "}
              <time dateTime={saved.updated_at}>
                {formatSavedAt(saved.updated_at)}
              </time>
            </p>
            <details open>
              <summary>保存时的数值证据</summary>
              {saved.evidence.results.map((r) => (
                <p key={r.observation_id}>
                  {
                    saved.evidence.sources.find((s) =>
                      r.observation_id.startsWith(s.id + ":"),
                    )?.source_year
                  }
                  年 / 记录 {r.observation_id.split(":").at(-1)} · 实测{" "}
                  {fmt(r.actual)} · 参考 {fmt(r.reference)} · 区间 [
                  {fmt(r.lower)}, {fmt(r.upper)}] · 残差 {fmt(r.residual)}
                  <button
                    onClick={() => setSourceObservationId(r.observation_id)}
                  >
                    查看原始行
                  </button>
                </p>
              ))}
            </details>
            <details>
              <summary>保存时的来源版本与文件校验值</summary>
              {saved.evidence.sources.map((s) => (
                <p key={s.id}>
                  <a href={`/source-versions/${s.source_version_id}/preview`}>
                    {s.filename}
                  </a>
                  {" · "}来源版本 {s.source_version_id}
                  <br />
                  SHA-256：{s.sha256}
                </p>
              ))}
            </details>
            {Array.from({ length: saved.version }, (_, i) => (
              <button
                key={i}
                disabled={busy}
                onClick={() => void reopen(saved.id, i + 1)}
              >
                查看版本 {i + 1}
              </button>
            ))}
          </div>
        )}
        <h3>已保存检查单</h3>
        {checks.length ? (
          checks.map((c) => (
            <button
              key={c.id}
              disabled={busy}
              onClick={() => void reopen(c.id)}
            >
              {c.category} · {labels[c.status]} · v{c.version} · 检查单 {c.id} ·{" "}
              保存于{" "}
              <time dateTime={c.updated_at}>{formatSavedAt(c.updated_at)}</time>{" "}
              · 重新打开
            </button>
          ))
        ) : (
          <p>暂无检查单。</p>
        )}
      </section>
      {sourceObservationId && (
        <ReferenceSourceRow
          api={api}
          spaceId={spaceId}
          runId={runId}
          observationId={sourceObservationId}
          onClose={() => setSourceObservationId(undefined)}
        />
      )}
    </main>
  );
}
