# ADR-0042 本地试用中的核查单标识与历史引用兼容

- Status: Accepted for implementation under the user's 2026-10-25 authorization to restore the local trial and fix usability blockers.
- Scope: 11G/TAT试用修复；不进入M10，不作领域验收。

## 事实

真实恢复试用时，GET /api/v1/audit-logs因历史核查单UUIDv4被UUIDv7返回契约拒绝而500。原检查单由前端crypto.randomUUID创建，API路径接受普通UUID，导致与ADR-0013的新稳定对象v7基线不一致。保存列表同时有两张同名v2旧记录，无法辨认。

## 决策（实施前冻结）

1. 新核查单稳定ID由封装的UUIDv7生成器产生，服务端仅对“尚不存在的新核查单”要求v7。已有v4检查单仍可按原ID读取、追加版本和审计；不重编号，不修改历史迁移或数据。
2. 审计resource_id与事件aggregate_id为被引用对象的真实UUID，兼容已存在的v4与v7。审计/事件自身ID、租户、空间、操作者、关联/因果ID保持原UUIDv7约束；权限、审计、幂等、版本和分页不变。不丢弃失败记录、置空引用或改写旧Outbox。
3. 该引用字段从UUIDv7限定扩为通用UUID是兼容读取的加宽，不放宽新稳定对象创建规则。不声称完整事件投递/消费已验证；用历史引用和新v7对象回归契约并记录验证层级。
4. 已保存检查单列表增加记录标识和保存时间，方便用户辨认及重开；不改变检查单状态或人工正文，不替用户填写专业判断。

## 影响与验证

同步OpenAPI/JSON Schema；SDK字符串类型兼容。无新依赖、无数据库迁移，不改Evidence/Release/SourceAnchor或Workflow定义。回归覆盖旧v4引用保留、新稳定ID为v7、身份ID仍严格v7、新v4创建拒绝但旧记录更新不被误拒，以及列表两条同分类记录可辨认。真实隔离环境验证审计200并保留原ID，浏览器验证五类样本与待用户输入状态。
