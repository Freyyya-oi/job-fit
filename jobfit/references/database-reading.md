# 直接只读查询确认事实

生成不调用 Wiki/Profile 读取工具，不强制导出 JSON 文件。宿主通过已有本地执行能力，用 Python 标准库 sqlite3 打开项目工作区数据库；无需新增依赖或专用查询脚本。读取前从 `.data/workspace/workspace.json` 核对工作区，实际库为同目录 `jobfit.sqlite`。自定义工作区按实际位置替换，不能混用旧后端的 business.sqlite。

## 连接与一致性

```python
import sqlite3
from contextlib import closing
from pathlib import Path

db_path = (Path(project_root) / workspace / "jobfit.sqlite").resolve()
assert db_path.is_relative_to(Path(project_root).resolve())
with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    # 在此执行本次需要的 SELECT，按需输出结果给宿主。
```

`project_root` 为已确定的项目根，`workspace` 默认 `.data/workspace`。`mode=ro` 防止误写或在路径错误时创建空库；`query_only` 再次约束只读。一次关联查询可放在同一短事务中，读完关闭，不跨用户对话持有连接。不要使用 immutable=1 绕过 SQLite 的 WAL 与并发一致性。

## 稳定查询入口（schema v7）

v7 提供三个 SQLite 视图，不复制数据、不生成导出文件；每次查询自动跟随最新确认版本。生成优先读取这些视图，使用参数绑定过滤目标：

```sql
SELECT experience_id, revision, type, title, organization, role
FROM jobfit_current_experiences ORDER BY experience_id;

SELECT * FROM jobfit_current_facts WHERE experience_id = ?;

SELECT * FROM jobfit_current_profile ORDER BY section, item_id;
```

`jobfit_current_experiences` 只包含当前 active 经历；`body_json` 包含完整上下文及事实状态。`jobfit_current_facts` 进一步只包含 active 事实，保留本人分工、完成状态、经历/事实限制及证据。`jobfit_current_profile` 只包含当前 active 档案条目，保留字段及证据。名字以 `_json` 结尾的非空值用 json.loads 解码。

这些视图没有写入触发器，不能用于写事实；连接仍必须使用 mode=ro。旧 v2–v6 库可以使用下文等价查询，不在生成过程中自动升级。若用户授权启用稳定视图，先按[运行维护](runtime-maintenance.md)备份并显式逐级升级至 v7；迁移不重写已有事实或生成数据。

## 旧库等价查询与证据定位

当前经历必须由 head 连接 version，筛选 active；不取最大时间猜当前版本，不读索引代替完整事实：

```sql
SELECT v.experience_id, v.revision, v.type, v.title, v.organization,
       v.role, v.start_date, v.end_date, v.is_current, v.body_json
FROM experience_heads AS h
JOIN experience_versions AS v
  ON v.experience_id = h.experience_id AND v.revision = h.revision
WHERE v.status = 'active'
ORDER BY v.experience_id;
```

`body_json` 用 json.loads 解码，含 background、limitations、field_evidence、可选 details 和 facts。正文只采用 facts 中 `status='active'` 的事实，保留 contribution、completion_status、limitations 和 evidence。先按概览选取经历，再用同一 JOIN 在 ORDER BY 前加 `AND v.experience_id = ?` 定向读取；参数绑定，不能拼接用户文本到 SQL。

当前个人档案：

```sql
SELECT v.revision, v.items_json
FROM profile_head AS h
JOIN profile_versions AS v
  ON v.profile_id = h.profile_id AND v.revision = h.revision
WHERE h.profile_id = 'personal';
```

`items_json` 解码后只采用 `status='active'` 的条目；section 区分基本信息、教育、技能、课程、荣誉等。fields 为值，field_evidence 为来源。零行表示尚无确认档案，不表示用户明确没有这些经历。

按已有证据引用核对原文：

```sql
SELECT text, locator_json FROM source_blocks
WHERE source_id = ? AND parse_revision = ? AND block_id = ?;
```

需要历史证据时按明确的 experience_id/revision 或 profile revision 查询对应 version；不要把它误作当前事实。原文块是证据，不能据此自动补入未经确认的新事实。drafts、draft_versions、sources 不能替代确认层；生成不写任何表。

正例：head 指向经历 revision=3，采用其 active facts，并保留团队成果限定。反例：从所有 version 混取旧事实、使用 rejected 候选，或直接 UPDATE 数据库纠正事实。发现缺表、不兼容结构、损坏或事实歧义时停止相应查询并说明；事实维护回到两个录入工具，不自行修库。
