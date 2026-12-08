# 初始化与运行故障

仅首次初始化、依赖故障或已授权维护时读取相应小节。

## 依赖与环境故障

环境：Python 3.11+、jsonschema>=4.23,<5；PDF原件读取需pypdf>=5,<7，DOCX需python-docx>=1.1,<2；预览需Pillow>=11,<13、XeLaTeX、Poppler的pdftoppm/pdftotext/pdfinfo、Microsoft YaHei及模板宏包。微软雅黑由系统提供。doctor仅检测模块/可执行文件存在，实际编译才能验证字体和宏包；未验证的平台不能称支持。

若 `doctor` 返回 `ok=false` 并以状态码 1 退出，读取 `modules` 和 `tools` 中值为 `false` 的项目，按上段列出的依赖判断当前步骤能否执行。若仅缺 XeLaTeX 或 Poppler，纯文本录入照常继续。进入需要该工具的编译或预览步骤时，告知用户缺少哪个工具、哪一步受阻。

Python 依赖清单在 `scripts/requirements.txt`。建议在 `<用户项目根>/.venv` 建立虚拟环境，用同一个解释器安装依赖并执行下面的命令。`.data/workspace/` 仅保存工具管理的数据。

Windows 下若 XeLaTeX 日志报告 MiKTeX 注册表、格式缓存或用户目录访问被拒绝，按运行环境权限问题处理。检查当前用户的 MiKTeX 是否已完成初始化，以及宿主是否允许访问所需运行时。预览还需能独立运行的 `pdftoppm` 和 `pdftotext`。

## 初始化与模板准备

首次运行 `setup` 会初始化工作区。对由此脚本建立的项目，再次运行会检查并准备 `template/bundled-verso-v2`。从返回的 `template_config` 读取清单与策略，用 `template inspect/register` 登记。需要作为默认模板时设置 set_default。已有 v5 工作区使用前先备份并显式升级到 v6。若已兼容的工作区仅返回 `existing=true`，可将 `assets/template` 复制到根内独立模板目录，使用 `assets/template-config.json` 登记。

## 维护与恢复

已有 v5 工作区升级前先 backup create/inspect，按相邻 schema 版本显式升级；仅限已授权维护，不是正常生成步骤。未知版本、损坏库停止诊断，不降级、清库或重建，不将旧后端配置指向新结构。新工作区正式 backup restore 尚未提供，不承诺一键恢复。

DB_BUSY/IO_ERROR 可重试；OUTCOME_UNKNOWN 先 request read。文件登记中断用 operation inspect 取 expected_state_hash，以新 request_id、action=resume 恢复。未知字节保留并报告；rollback/quarantine 为逻辑隔离，不删除。成功操作不重复建版本，中断重放原请求。
