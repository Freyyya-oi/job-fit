# 运行入口

默认项目工作区为根内 `.data/workspace`，所有资料、岗位文件、构建临时文件留在项目根内。不加载其他项目的 .env，不需要模型 API 密钥或常驻服务。

宿主须能读写文件、执行命令并查看 PDF 页面。录入使用现有 Python 环境和两个业务工具；生成只读查询数据库并直接操作 TeX/PDF，查询方法见[数据库读取](database-reading.md)。不为每次生成调用 workspace status 或初始化工作区。

## 命令与 shell

Windows 宿主默认使用 PowerShell，不使用 bash 语法。文件列举用 `Get-ChildItem -Force`，文本检索用 `Get-ChildItem -Recurse -File | Select-String -Pattern`。多行 Python 查询先写入项目根 `.data/tmp/` 下的临时脚本再执行，避免命令内嵌套引号；必要时经标准输入或临时文件传参。

录入入口：

```text
python <Skill目录>/scripts/jobfit.py call --project-root <用户项目绝对路径> --workspace .data/workspace --input - ingestion review
python <Skill目录>/scripts/jobfit.py call --project-root <用户项目绝对路径> --workspace .data/workspace --input - ingestion commit
python <Skill目录>/scripts/jobfit.py schema <定义名>
```

workspace_id 从 workspace.json 读取；请求为 UTF-8 JSON，可经标准输入发送。检查退出码、ok 和业务状态；Raw 保存不等于候选已确认。具体请求见[录入工具](ingestion-operations.md)，故障及首次 setup 见[运行维护](runtime-maintenance.md)。

不同 JD 分别保存在 `简历成品/<公司-岗位-短标识>/`；已有岗位沿用实际路径。目录内保存 jd.md、当前 TeX 及必要资源、最近成功的 resume.pdf。编译和查看由宿主执行，历史由用户自行管理。
