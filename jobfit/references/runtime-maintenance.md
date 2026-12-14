# 初始化与运行维护

仅首次初始化、依赖故障或已授权维护时读取。正常生成直接使用现有数据库和岗位目录。

## 依赖

录入需要 Python 3.11+、jsonschema；PDF/DOCX 原件解析分别使用 pypdf、python-docx。版本清单由 CLI pyproject.toml 生成包内 scripts/requirements.txt，不维护第二份源清单。生成使用宿主已有的文件、命令和 PDF 查看能力以及 XeLaTeX；不依赖 Pillow，不强制安装 Poppler。若宿主需用 pdftoppm 查看页面，按当前环境处理。

doctor 检查录入模块并报告 XeLaTeX 是否存在；不验证模板字体/宏包或实际版面。缺编译器不妨碍纯文本录入。安装或权限问题按宿主授权机制处理，不因缺依赖改换模板。

## 初始化

仅在新项目运行 `python <Skill目录>/scripts/jobfit.py setup --project-root <项目绝对路径>`。脚本创建并升级其拥有的新工作区至 schema v7，提供确认事实的稳定 SQL 视图。它不登记模板，不建立岗位记录。已有 v2–v6 工作区可继续录入和使用等价只读查询，setup 不自动接管升级。默认模板可直接从 Skill assets/template 复制必要源码与资源到岗位目录，不需要 template inspect/register。

## 升级和恢复

用户授权维护时，先 backup create/inspect，再用 workspace upgrade 按相邻版本逐级升级；v6→v7 仅增加三个只读视图，不改事实和旧生成数据。请求带实际 workspace_id、唯一 request_id、expected_schema_version、target_schema_version 和本次版本的 backup_id。中断先查询回执并恢复原请求，不重新初始化或手工改 schema。

DB_BUSY/IO_ERROR 按具体错误处理；OUTCOME_UNKNOWN 先 request read。来源或备份文件登记中断，可 operation inspect 后按实际允许动作 recover。已删除的模板、简历、编译和交付操作不能用当前包继续执行；保留其文件，必要时使用匹配历史版本处理，不能把旧在途操作当成成功。

不自动迁移旧后端、清库、删除历史或安装系统软件。新工作区正式 backup restore 尚未实现；预留命令不能当成可用恢复功能。
