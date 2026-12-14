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

## 读取范围

每次只读取当前阶段需要的范围，不用 `SELECT *` 加载证据、历史版本或重复 JSON。

| 范围 | 返回内容 | 不含 |
| --- | --- | --- |
| `catalog` | 全部当前有效经历的基本信息，以及每条有效事实的 `fact_id` 与 `text` | 背景全文、结果细节、证据、历史版本、档案 |
| `experiences` | 指定经历的背景、details、每条有效事实 `text` 与限制 | 证据、其他经历、档案 |
| `profile` | 指定 section 的当前有效档案条目 | 其他 section、经历、证据 |
| `evidence` | 指定事实或档案条目的证据所指向的原文块 | 当前正文、其他事实 |

当前 schema v7 没有独立 action 字段，`catalog` 暂以 `fact.text` 判断动作和对象；不因此在目录阶段展开背景、结果或证据。新增独立 action 字段后，`catalog` 改读该字段，`text` 留在 `experiences` 详情。

## 稳定查询入口（schema v7）

优先使用以下视图。名字以 `_json` 结尾的非空值用 json.loads 解码。

行动目录：

```sql
SELECT experience_id, revision, type, title, organization, role,
       start_date, end_date, is_current, fact_id, text
FROM jobfit_current_facts
ORDER BY experience_id, fact_id;
```

选中经历详情，按经历编号绑定参数：

```sql
SELECT experience_id, revision, type, title, organization, role,
       start_date, end_date, is_current, background, details_json,
       fact_id, text, limitations_json
FROM jobfit_current_facts
WHERE experience_id = ?
ORDER BY fact_id;
```

档案指定 section，按 section 绑定参数：

```sql
SELECT revision, item_id, section, fields_json
FROM jobfit_current_profile
WHERE section = ?
ORDER BY section, item_id;
```

需要证据时，先读该事实或档案条目的 `evidence_json` 取得引用，再按引用查原文：

```sql
SELECT text, locator_json FROM source_blocks
WHERE source_id = ? AND parse_revision = ? AND block_id = ?;
```

这些视图没有写入触发器，不能用于写事实；连接仍必须使用 mode=ro。旧 v2–v6 库可以使用下文等价查询，不在生成过程中自动升级。若用户授权启用稳定视图，先按[运行维护](runtime-maintenance.md)备份并显式逐级升级；迁移不重写已有事实或生成数据。

## 返回约定

每次查询先写清 scope 和 ids，按完整记录返回。需要分页时按记录条数使用 LIMIT/OFFSET，并说明是否还有后续；不得按句子、字数或语义截断事实。证据默认不加载，需要时按编号读取。当前经历必须来自 head 指向的当前版本，不混取旧 version 的 rejected 或已移除事实。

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

`body_json` 用 json.loads 解码，含 background、limitations、field_evidence、可选 details 和 facts。正文只采用 facts 中 `status='active'` 的事实。概览用于 `catalog`；定向读取在 ORDER BY 前加 `AND v.experience_id = ?`，参数绑定，不能拼接用户文本到 SQL。

当前个人档案：

```sql
SELECT v.revision, v.items_json
FROM profile_head AS h
JOIN profile_versions AS v
  ON v.profile_id = h.profile_id AND v.revision = h.revision
WHERE h.profile_id = 'personal';
```

`items_json` 解码后只采用 `status='active'` 的条目；section 区分基本信息、教育、技能、课程、荣誉等。零行表示尚无确认档案，不表示用户明确没有这些经历。

按已有证据引用核对原文：

```sql
SELECT text, locator_json FROM source_blocks
WHERE source_id = ? AND parse_revision = ? AND block_id = ?;
```

需要历史证据时按明确的 experience_id/revision 或 profile revision 查询对应 version；不要把它误作当前事实。原文块是证据，不能据此自动补入未经确认的新事实。drafts、draft_versions、sources 不能替代确认层；生成不写任何表。

正例：head 指向经历 revision=3，采用其 active facts，并保留团队成果限定。反例：从所有 version 混取旧事实、使用 rejected 候选，或直接 UPDATE 数据库纠正事实。发现缺表、不兼容结构、损坏或事实歧义时停止相应查询并说明；事实维护回到两个录入工具，不自行修库。
