import { useEffect, useId, useRef, useState } from "react";

import { messageOf, NexweaveApi } from "./api";

type SourceRow = {
  observation_id: string;
  source_version_id: string;
  filename: string;
  sha256: string;
  row_index: number;
  columns: string[];
  cells: string[];
};

export function ReferenceSourceRow({
  api,
  spaceId,
  runId,
  observationId,
  onClose,
}: {
  api: NexweaveApi;
  spaceId: string;
  runId: string;
  observationId: string;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const [row, setRow] = useState<SourceRow>();
  const [error, setError] = useState("");

  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  useEffect(() => {
    let active = true;
    void api
      .reference<SourceRow>(
        spaceId,
        `/runs/${runId}/observations/${encodeURIComponent(observationId)}/source-row`,
      )
      .then((result) => {
        if (active) setRow(result);
      })
      .catch((cause) => {
        if (active) setError(messageOf(cause));
      });
    return () => {
      active = false;
    };
  }, [api, spaceId, runId, observationId]);

  return (
    <dialog
      ref={dialog}
      className="reference-source-row"
      aria-labelledby={titleId}
      onClose={onClose}
    >
      <h2 id={titleId}>原始 CSV 数据行</h2>
      {error && <p role="alert">无法定位原始行。{error}</p>}
      {!error && !row && <p role="status">正在读取原始行…</p>}
      {row && (
        <>
          <p>
            {row.filename} · 数据行 {row.row_index}（不含表头）
          </p>
          <p>
            来源版本 <code>{row.source_version_id}</code>
          </p>
          <p>
            SHA-256 <code>{row.sha256}</code>
          </p>
          <div
            className="reference-table"
            tabIndex={0}
            aria-label="原始字段与值"
          >
            <table>
              <thead>
                <tr>
                  {row.columns.map((column) => (
                    <th scope="col" key={column}>
                      {column}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                <tr>
                  {row.cells.map((cell, index) => (
                    <td key={row.columns[index]}>{cell}</td>
                  ))}
                </tr>
              </tbody>
            </table>
          </div>
        </>
      )}
      <form method="dialog">
        <button>返回核查</button>
      </form>
    </dialog>
  );
}
