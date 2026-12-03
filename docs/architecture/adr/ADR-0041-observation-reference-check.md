# ADR-0041 观测参考与人工核查

Status: Accepted for implementation under explicit user instruction, 2026-10-22.
依据：11G 任务书 R2（文档修订号，不是平台 R2/M10 授权）。不改已验收 R1 权威，不部署。

1. 增量增加通用 Dataset/Observation/AnalysisRun/ReferenceResult/CheckRecord。复用现有空间、身份、SourceVersion、S3、Connector、审计与幂等；核查记录不是知识审核批准、故障事件或 Release。不创建新的账户、数据库服务或工作流引擎。
2. 数据集仅绑定现有干净、有效的 CSV SourceVersion。原始字节不改写，解析在事务外全量验证，记录整体事务入库；按空间/场景/哈希去重。缺值保留为空并标记，结构损坏整批拒绝。来源年份/哈希/许可由服务端场景白名单核验，客户端不提供可信计算结果或审核状态。
3. 场景声明位于 scenarios/tat-reference-v1/config.json，只有数据、无执行代码。通用数值算法位于 domain/reference.py，不含燃机字段分支。不改变现有 Domain Pack 安装/签名协议，配置由代码交付固定并以内容哈希冻结。
4. 参考运行绑定输入数据集和完整配置快照。2011/12建参考，2013校准后冻结参数，2014/15仅用于评价；选邻与支持判断仅依赖配置的条件字段。所有分位数线性插值。精确 KD 树限制内存，不建 N×N 矩阵，无新依赖。
5. 运行使用既有 Temporal kernel 队列的新版本 Workflow/Activity；Workflow 只传 ID。受理持久化后由 API 投递对账；活动有 heartbeat/有限重试/超时。取消先锁定终态，批次检查取消，结果最终事务不得越过 CANCELLED。重跑创建新运行，固定原配置与数据，旧运行/结果不改写。
6. 0016 仅新增表/索引，不更改历史迁移。Observation ID 可回查数据集与原始行号，观测时间为空。结果保存完整精度；邻居由固定池/配置/排序复算并核对结果，来源记录可逐条访问。核查集合不代表连续时长。
7. 每次读取/下载/核查/重试均重新检查空间和全部依赖 SourceVersion 当前权限、密级、失效与归档状态。后台计算恢复创建者当前身份，并在发布结果前再检查。失效时拒绝整个依赖结果，不返回旧快照正文。
8. 人工记录采用乐观版本控制、幂等写入和追加版本；提交不可原地改写，可另建检查单。输入记录集合、分析版本由服务端验证；人工结果不得由机器生成。数字证据为不可变分析引用，人工作者/时间由服务端生成。
9. 知识仅通过固定 Release 的现有 Query 门禁，并要求已发布主张显式适用范围包含场景 key。未声明范围不猜测适用，未审核/撤回/无权正文不进入输出或核查快照。此版使用确定性模板，不调用 LLM；无引用显示无适用知识，不自动导入资料包或事后案例答案。
10. source.upload / compile.create / compile.control / review.act / knowledge.read / source.download 复用现有动作授权，区分导入、运行、取消、人工写入、读取、导出。事件走既有 Outbox，安全审计不写人工正文。接口全部在 /api/v1/spaces/{space_id}/reference-checks 下。
11. 回滚首选回退代码并保留新增表和核查记录；downgrade 在非空时拒绝，空库验证升降级。不得删库撤回业务数据。

12. 真实年度CSV验收暴露现有parse_and_persist在大量Segment/Anchor事务写入阶段缺少heartbeat。仅补持续心跳及取消时等待事务任务回滚，不改变历史Workflow定义、SourceAnchor语义或安全扫描。该修复是本任务真实导入前置。
