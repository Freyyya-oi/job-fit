# 运行入口

脚本路径相对 Skill 目录；`--project-root` 显式指定已存在的用户求职项目绝对路径，请求文件相对此根目录。默认工作区 `.data/workspace`，所有输入与运行文件留在项目根内；不加载其他项目 `.env`，不需要模型 API 密钥或常驻服务。

宿主须能读写文件、执行命令；预览还须查看 PDF 页面。使用项目既有 Python 环境。首次使用运行 `python <Skill目录>/scripts/jobfit.py --help` 和 `doctor`；新工作区才 setup。录入时宿主从已有工作区的 workspace.json 取得 workspace_id，兼容性由两个录入工具检查，不要求先调用 status。生成或诊断仍可查 status。初始化、缺依赖、不兼容版本或运行故障见[运行分支](runtime-maintenance.md)。

```text
python <Skill目录>/scripts/jobfit.py call --project-root <用户项目绝对路径> --input - workspace status
python <Skill目录>/scripts/jobfit.py schema <定义名>
```

status 请求：`{"api_version":"1","command":"workspace status","data":{}}`。常规请求用 UTF-8 JSON 标准输入，不需另建请求文件；需留存排错时才保存。检查退出码、ok 和业务状态，解析 failed 仍可能已保存 Raw。

按命令查询 schema（含递归引用），不加载整份规范或实现。仅诊断需要时读源码；完整规范位置为 `scripts/jobfit_cli/contracts/v1/contract.schema.json`。写操作使用唯一 request_id，接续保留原回执。

新岗位源码和最近成功的 `resume.pdf` 位于项目根 `简历成品/`，旧岗位沿用登记路径。编译、预览和资源池由业务工具管理，核对状态后展示。
