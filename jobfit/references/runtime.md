# 内置工具与用户目录

所有脚本路径相对Skill目录；`--project-root`是用户明确选定、已经存在的求职项目绝对路径。请求文件相对这个根目录，不是相对Skill目录。默认数据库在`.data/workspace`。无API密钥、无常驻服务。

宿主须提供文件读写、命令执行和PDF页面查看能力。仅录入资料时只需文件与命令能力。只使用选定项目的运行配置，不加载其他项目的`.env`或启动独立模型服务。

环境：Python 3.11+、jsonschema>=4.23,<5；PDF原件读取需pypdf>=5,<7，DOCX需python-docx>=1.1,<2；预览需Pillow>=11,<13、XeLaTeX、Poppler的pdftoppm/pdftotext/pdfinfo、Microsoft YaHei及模板宏包。微软雅黑由系统提供。doctor仅检测模块/可执行文件存在，实际编译才能验证字体和宏包；未验证的平台不能称支持。

若 `doctor` 返回 `ok=false` 并以状态码 1 退出，读取 `modules` 和 `tools` 中值为 `false` 的项目，按上段列出的依赖判断当前步骤能否执行。若仅缺 XeLaTeX 或 Poppler，纯文本录入照常继续。进入需要该工具的编译或预览步骤时，告知用户缺少哪个工具、哪一步受阻。

Python 依赖清单在 `scripts/requirements.txt`。建议在 `<用户项目根>/.venv` 建立虚拟环境，用同一个解释器安装依赖并执行下面的命令。`.data/workspace/` 仅保存工具管理的数据。

Windows 下若 XeLaTeX 日志报告 MiKTeX 注册表、格式缓存或用户目录访问被拒绝，按运行环境权限问题处理。检查当前用户的 MiKTeX 是否已完成初始化，以及宿主是否允许访问所需运行时。预览还需能独立运行的 `pdftoppm` 和 `pdftotext`。

```text
python <Skill目录>/scripts/jobfit.py doctor
python <Skill目录>/scripts/jobfit.py schema source_import_input
python <Skill目录>/scripts/jobfit.py setup --project-root <用户项目绝对路径>
python <Skill目录>/scripts/jobfit.py call --project-root <用户项目绝对路径> --input - workspace status
```

常规调用优先将 UTF-8 请求 JSON 经标准输入传给 `--input -`，常规调用无需建立 `.data/requests`。需要留存和排错时可继续使用请求文件。

status请求：`{"api_version":"1","command":"workspace status","data":{}}`。其他命令的输入输出见内置Schema定义；API包络沿用api_version=1，写操作带唯一request_id。JSON输出同时检查ok和退出码；业务解析failed也可能表示原件已保存。

首次运行 `setup` 会初始化工作区。对由此脚本建立的项目，再次运行会检查并准备 `template/bundled-verso-v2`。从返回的 `template_config` 读取清单与策略，用 `template inspect/register` 登记。需要作为默认模板时设置 set_default。已有 v5 工作区使用前先备份并显式升级到 v6。若已兼容的工作区仅返回 `existing=true`，可将 `assets/template` 复制到根内独立模板目录，使用 `assets/template-config.json` 登记。

之后使用call执行49项已有业务命令；`call --help`列出实际可用命令。读取schema时一并返回递归引用定义，便于构造合法请求。若需要整份规范，唯一包内位置是`scripts/jobfit_cli/contracts/v1/contract.schema.json`。

编译与预览文件均由业务工具管理。确认和adoption须有真实用户指令，review须基于实际内容与页面检查。当前工具支持已有操作的中断恢复；新工作区正式backup restore仍未提供，不能承诺已有备份即可一键恢复。

工作区资源池由工具管理。新建简历在项目根目录的 `简历成品/` 下，每份的源码和最近成功的 `resume.pdf` 放在同一目录；旧简历沿用登记路径；检查状态后再向用户展示。
