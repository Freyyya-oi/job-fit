---
name: jobfit
description: 整理和维护用户的求职经历与档案，结合具体岗位 JD，按用户选定模板的结构、格式与表达方式生成、审阅并交付事实有据的简历 LaTeX 和 PDF。适用于上传材料、补充事实、按岗生成或修改简历。
---

# Job-fit

通过宿主模型和两个录入工具维护确认事实；生成时宿主直接只读查询 SQLite、按选定模板编辑文件、调用 XeLaTeX 并查看 PDF，交付可编辑 TeX 与对应 PDF。不另调模型 API，不设生成、修改、编译或交付专用业务工具。

经历录入只用 `ingestion review` 提交审核、`ingestion commit` 确认落库。review 返回待审核时，必须把完整候选直接输出为用户可见的回复，附一句后续确认/修改/暂不保存的引导，然后立即结束当前回复；不得弹出交互确认或挂起等待。下一轮收到用户明确确认后，才调用 `ingestion commit`。文件阅读、搜索和整理交给宿主，具体协议见录入参考。

## 按任务加载

先读 [运行入口](references/runtime.md)，确定项目根与工作区。参考文件仅在进入对应步骤时加载；本次上下文已读且未变化的规则不重复读取。规则复用不替代共享源码修改前重读、版本校验或实际 PDF 检查。

| 任务或步骤 | 权威参考 |
| --- | --- |
| 录入、补充或纠正事实 | [录入流程](references/ingestion.md)、[录入工具](references/ingestion-operations.md) |
| 按 JD 首次生成 | [生成流程](references/generation.md)、[只读数据库](references/database-reading.md) |
| 生成取数与上下文控制 | [上下文策略](references/context-policy.md)、[只读数据库](references/database-reading.md) |
| 首次/非首次生成与基础模板复用 | [基础模板复用](references/base-reuse.md) |
| 理解绑定模板 | [模板交付](references/template-delivery.md)；默认模板槽位见[内容契约](references/content-contract.md) |
| 选材、写作与逐条审阅 | [选材与表达](references/selection-writing.md)；遇到表达疑难再读[正反例](references/writing-examples.md) |
| TeX 操作、编译和全页验收 | [预览检查](references/preview.md) |
| 局部修改、分页、事实纠正后更新或交付 | [修改与交付](references/modification-delivery.md) |
| 初始化、依赖故障或维护恢复 | [运行分支](references/runtime-maintenance.md)，只读相应小节 |

## 边界

Raw 经用户确认才进 Wiki；生成文案不自动回流事实。按完整经历保留归属，生成只读当前确认版本，不建立生成快照或数据库业务状态；事实缺失按内容契约处理，不编造。模板要求、写作标准和验收细则分别由上表参考维护。

每岗位只维护当前可编辑源码与最近成功 PDF；编译失败保留源码并标明旧 PDF 身份。个人事实与来源长期保存。没有自动更新服务，不自动迁移旧库、安装系统软件或对外投递；不提供能力缺口分析、项目推荐或面试建议。
