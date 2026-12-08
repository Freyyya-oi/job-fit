# 调用与恢复

源码入口为 `python <Skill目录>/scripts/jobfit.py call --project-root <用户项目绝对路径> --workspace <根内工作区> <组> <动作> --input <根内JSON路径>`。运行所需jsonschema由环境提供，不自动安装。正式数据默认`.data/workspace`；虚构测试只能在`.data/stage-tests/<run>/<workspace>`。

首次使用先运行`python <Skill目录>/scripts/jobfit.py call --project-root <用户项目绝对路径> --help`确认入口，随后以`{"api_version":"1","command":"workspace status","data":{}}`请求检查选定工作区。stdout为JSON，同时检查退出码、ok和业务状态；异常不通过读取源码或运行测试来绕过。脚本位置相对Skill安装目录，用户项目根必须显式传入。

每个请求包含`api_version:"1"`、`command`、`workspace_id`、`data`；写入和非快照模式的审计读取还须`request_id`。实际字段以`<Skill目录>/scripts/jobfit_cli/contracts/v1/contract.schema.json`为准，不能照旧文档扁平示例发送。写入请求以 request_id 安全重试；快照查询只读取数据，request_id 可省略，即使提供也不保存回执，不能通过 request read 找回查询结果。

当前 CLI 支持 schema v1–v6；各能力的最低版本为：录入/Wiki维护 v2，模板登记/旧快照读取 v3，TeX/PDF预览与修改 v4，固定交付 v5，新建生成 v6。在当前支持范围内，高版本可执行低版本能力；未知版本先停止诊断，不降级或重建库。

岗位保存或修订后使用 generation start。artifact save/read 用于分页修改方案。

template inspect须提供明确source_files和main_file；可声明environment_requirements。register使用inspection_id、expected_manifest_hash、display_name、policy、set_default、expected_revision=0；后续版本再带template_id及旧revision。模板依赖在`templates/<id>/versions/<revision>`冻结，源目录不移动。schema 4增加policy update和受控编译，见preview.md；旧登记不等于编译通过。

application创建时可省template_binding自动绑定已登记默认；没有默认则保存needs_template。身份逐字段保留basis 和 source_refs；JD依据另带jd_refs（jd_hash/block_id/quote）。用户补充须先保存原话。历史application和artifact读取支持revision。

generation start 指定 application、template 的 ID 和版本、policy_revision、snapshot。默认继承岗位的 task_requirements。capture_current 固定当前事实范围，reuse 复用快照，replace_refs 采用已确认的新版本。

生成选材调用 `wiki search`，请求的 `data` 示例为 `{"context":{"mode":"snapshot","snapshot_id":"snap_example"}}`。每页默认 100 项；如有 `next_cursor`，原样保留上下文和页大小并传入 `cursor` 继续，直到游标为空。每项包含完整 `fact`、`experience_id`、`revision` 和经历限制。补查父经历用同一快照的 `wiki read`（`scope=full`）。经历字段引用 `metadata/<field>`、`body/background` 或 `body/limitations`，档案引用条目字段名。

取消保留已保存artifact。取消后新artifact被拒绝，历史snapshot仍可读。

DB_BUSY/IO_ERROR可重试，OUTCOME_UNKNOWN先request read；文件登记中断用operation inspect取得expected_state_hash，再以新request_id、action=resume恢复。未知字节保留并报告；rollback/quarantine为逻辑隔离，不删除。

新生成需要 schema 6。workspace upgrade只用于已授权的开发工作区结构维护，不属于正常生成步骤，也不代表产品新增自动更新或跨发行版本升级要求。若需要执行既有维护，先backup create/inspect，再按工具支持的相邻schema版本处理；中断重放原请求。未知版本停止，不能降级、清库或把旧后端配置指向新结构。
