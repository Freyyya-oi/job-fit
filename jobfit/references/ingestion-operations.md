# 录入的两个工具

```text
python <Skill目录>/scripts/jobfit.py call --project-root <项目绝对路径> --workspace .data/workspace --input - ingestion review
python <Skill目录>/scripts/jobfit.py call --project-root <项目绝对路径> --workspace .data/workspace --input - ingestion commit
```

UTF-8 JSON 从标准输入传入。工作区身份读取 `<工作区>/workspace.json`；两个请求均带 api_version、workspace_id、唯一 request_id 和 data。输入格式用 `schema ingestion_review_input` / `schema ingestion_commit_input` 查询。检查退出码、ok 和 data.state。

旧 source/draft 命令及 wiki/profile 读写命令的分发、请求/响应契约已删除，两个工具直接调用来源、候选和事务函数。生成通过宿主[只读查询数据库](database-reading.md)，不调用生成专用工具。

## ingestion review：准备、提交或修订审核包

data 可包含 sources 与 drafts；均省略时生成当前只读视图，用于宿主自行读取/搜索已有资料。无待审核变更返回 state=needs_candidate，不要求用户确认空包。

- sources：`[{key, input}]`。input 为 `{kind:"user_statement",text,title}` 或 `{kind:"file",path,title}`，path 相对项目根。原件登记、解析和重试在工具内完成。
- drafts 新建：`{target_kind:"experience"|"profile",changes:[...]}`。changes 在引文解析后分别按 WikiChange / ProfileChange 严格校验；不再复制另一套字段定义。可选 source_ids 指向已有来源，工具也自动收集证据里的 source_id。
- drafts 局部修改：`{draft_id,expected_revision,actions:[...]}`。actions 遵循 DraftAction；不要整份覆盖候选。
- drafts 继续审核：`{draft_id}`。读取当前候选并生成新审核包，无须调用独立读取工具。

现有存储契约中的 contribution / completion_status 仅作兼容元数据，不是用户审核维度。新整理默认 contribution=individual；原文未明确进度时 completion_status=unknown，不追问、不推断已完成。原文明示的协作关系或进度按原意保留在事实正文中；审核展示重点是背景、问题、行动、结果，不输出分类标签。kind 仍按事实内容填写，供工具兼容使用。

证据可用现有 SourceRef/EvidenceLink，或新来源简写：`{source_key:"raw",quote:"原文中的准确连续引文",relation:"supports"}`。工具要求引文唯一命中一个解析块，解析成固定 source_id/parse_revision/block_id；不能唯一定位时从 context_path 读取块后使用完整引用。拒绝指令的 SourceRef 简写省略 relation。

示例（虚构资料；说明工具协议，不可用于真实确认）：

```json
{
  "api_version": "1",
  "command": "ingestion review",
  "workspace_id": "ws_example",
  "request_id": "req_review_example",
  "data": {
    "sources": [{"key":"raw","input":{"kind":"user_statement","text":"校园调研项目：本人访谈8名用户。","title":"用户提供的项目经历"}}],
    "drafts": [{
      "target_kind":"experience",
      "changes":[
        {"change_id":"new_project","operation":"create_experience","client_ref":"project",
         "proposed":{"metadata":{"type":"project","title":"校园调研项目","organization":null,"role":null,"start_date":null,"end_date":null,"is_current":null},
          "background":null,"limitations":[],
          "field_evidence":{"type":[{"source_key":"raw","quote":"校园调研项目","relation":"supports"}],"title":[{"source_key":"raw","quote":"校园调研项目","relation":"supports"}]}}},
        {"change_id":"new_fact","operation":"add_fact","client_ref":"interview","target":{"experience_ref":"project"},
         "proposed":{"text":"本人访谈8名用户","kind":"action","contribution":"individual","completion_status":"completed","limitations":[],
          "evidence":[{"source_key":"raw","quote":"本人访谈8名用户","relation":"supports"}]}}
      ]
    }]
  }
}
```

返回 review_id、review_fingerprint、完整 drafts、display、sources 解析状态和 context_path。requires_user_response=true 时按[录入流程的展示顺序](ingestion.md#2-提交审核)，直接把完整候选输出为最终可见回复，附普通文字形式的确认/修改/暂不保存引导，然后结束当前回复；不要调用宿主交互工具、创建挂起确认或继续 commit。display 是完整字段底稿，宿主可转为业务语言，但不能隐藏拟提交内容；工具返回本身不代表用户已经看到候选。

context_path 是项目根相对路径，内容含当前确认经历、档案、候选、拒绝记录和原文块。只通过宿主文件工具按需读取/搜索，不编辑该视图。它是可重建的读取产物，不是事实的另一个可编辑副本。重放请求可刷新视图；审核包仍绑定当时的候选版本。

## ingestion commit：仅提交真实确认范围

```json
{
  "api_version":"1",
  "command":"ingestion commit",
  "workspace_id":"ws_example",
  "request_id":"req_commit_example",
  "data":{
    "review_id":"req_review_example",
    "review_fingerprint":"sha256:从review返回原样使用",
    "user_response":"用户在展示候选后实际发出的确认原话"
  }
}
```

上例指纹及原话为说明占位。真实输入不能伪造或自行计算。approved 省略表示该包全部 pending 变更；部分确认传 `approved:[{draft_id,change_ids:[...]}]`，必须对应用户指定范围。不可把拒绝、修改或含糊回复当成确认。

commit 内部完成原话保存、审核引用、版本、指纹、来源及依赖校验，并原子提交全部选中 draft。返回 state=committed 和 results：每项含 mutation_id、experience_versions/profile_revision、client_ref_map、remaining_pending_change_ids。结果不会假定用户已经确认其余条目。

无审核包、错误指纹、过期候选、越界或非依赖闭合的选择会失败；不会部分写入 Wiki。来源可能已经保存，不能将其视为事实已提交。空白 user_response 无效；非空文字不是独立的人类认证，宿主仍负责根据真实对话判断授权。

重复原请求由回执返回，不增加版本。瞬态失败原请求重试；内容修改用新 request_id。版本冲突先 review 当前候选，修改后展示新包。context_path=null 表示读取视图未生成，提交 state 仍按实际回执判断；重放原请求重建视图，不重新提交事实。

## 读取限制

工作区至少 schema v2，支持当前 v6；普通录入不升级已有库。PDF/DOCX 解析仍使用现有依赖，20 MiB 来源上限；扫描 PDF 无 OCR，DOCX 文本框/页眉页脚/图像不承诺提取。宿主可直接阅读原件，但未能建立可靠来源引用时先补充可读资料，不冒充已完整覆盖。

历史回执可继续查询，已有原件与事实版本不迁移。旧版本遗留的独立重解析在途操作只允许隔离并保留原件，不再恢复已删除的重解析命令。
