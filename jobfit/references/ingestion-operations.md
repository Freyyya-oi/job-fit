# 工具与案例入口

源码入口在 Job-fit 根内 `<Skill目录>/scripts/jobfit.py call --project-root <用户项目绝对路径>`；权威输入输出是 `<Skill目录>/scripts/jobfit_cli/contracts/v1/contract.schema.json` 的 `<group>_<action>_input/output`。不要复制旧文档的扁平 JSON 示例。

```json
{
  "api_version": "1",
  "command": "source import",
  "workspace_id": "ws_实际工作区ID",
  "request_id": "req_本次操作唯一ID",
  "data": {"kind": "user_statement", "text": "用户实际原话", "title": "用户补充"}
}
```

以上中文 ID 是说明占位，实际 ID 须使用工具返回的 ASCII 标识。写请求和 current/revision 模式下的 wiki read、profile read 等审计读取需要 request_id。具体必需字段以 schema 为准；stdout 是单个 JSON，同时检查退出码、ok 和 data 内状态。

| 操作 | 用途 |
| --- | --- |
| source import/read/search/reparse | Raw 保存、固定块读取、字面搜索、显式重新解析 |
| draft create/read/patch/confirm | 候选审核与原子确认；同 Draft 只一种 target_kind |
| wiki overview/search/read/history | 经历概览、工作事项检索、按需扩读和版本历史 |
| wiki update | 有实际用户指令的局部修改、归档或恢复 |
| profile read/update | 个人档案确认版本及字段局部更新 |
| request read、operation inspect/recover | 回执查询及来源/备份恢复 |

维护读取 `context.mode=current`；历史完整读取用 `context={"mode":"revision","revision":1}`。schema v3–v6 支持 `context={"mode":"snapshot","snapshot_id":"工具返回的ID"}`：生成取证使用该 generation 的固定快照，维护仍读取 current；快照不存在时不能回退 current。快照内按游标分页读取，查询过程不写入经历库，不要求 request_id，也不保存查询回执。生成选材按[生成工具](generation-operations.md)读取全部事项。current 游标绑定库变更序号，snapshot 游标绑定分页参数和快照；CURSOR_STALE 后在同一读取上下文从第一页重新查。

字段来源 `field_evidence` 使用元数据字段名（例如 title、role、background），档案使用 fields 内的字段名（例如 institution、degree）。SourceRef 固定 source_id/parse_revision/block_id，可加 quote/range；EvidenceLink 还必须带 relation=supports/superseded/conflicts。证据引用合法不代表能支持句意，必须对照原文。

最小调用顺序：workspace status取得身份 → source import保存实际文件/原话 → source read读取返回source_id的原文 → draft create保存带来源的候选 → 展示内容 → 用户确认后draft read取得当前指纹 → draft confirm → wiki/profile读回。没有实际确认时停在候选，不能用示例确认代替用户授权。

兼容性：录入维护最低schema v2，固定快照读取最低v3，当前支持至v6。已有兼容工作区直接使用。不兼容时保留资料并报告具体状态；workspace upgrade是既有维护工具，不是正常录入步骤，也不表示Skill提供自动更新或跨发行版本升级服务。

解析依赖：jsonschema 必需；PDF 需 pypdf，DOCX 需 python-docx/lxml。依赖缺失会保存原件并返回 failed，不自动安装软件。来源上限20 MiB，文本UTF-8；PDF最多1000页（可显式降低）。DOCX正文段落和表格可定位，文本框/页眉页脚/图像不提取，返回partial。扫描PDF无OCR。
