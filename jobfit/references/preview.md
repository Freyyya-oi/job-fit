# 源版本与首次预览

写 TeX 前和验收前读取[模板交付规则](template-delivery.md)。在原模板中填充和局部改写；查看全部 PDF 页面时，同时对照绑定模板的结构、格式和表达方式。content review.notes 记录区域覆盖、表达一致性及变更依据，layout review.notes 记录位置、样式、实际页面差异和视觉核对限制。缺字段、无依据删栏目或改变表达形式时先修复，不能以编译或固定字段检查通过宣称符合模板。

机器字段以 <Skill目录>/scripts/jobfit_cli/contracts/v1/contract.schema.json 为准。没有独立 JSON 正文：辅助 claims 只存引用，正文在 TeX。

- `resume create`绑定generation/template/policy；复制登记版本完整资源，产生sample_pending源修订。原template不改，不复制样例PDF。一个application一个work。
- `work_root` 指向完整可编辑的最新源码目录。`resume read` 默认读取当前工作文件和指纹，`external_changes` 表示有待核对的人工编辑。新写入的源码仅保留当前稿，历史管理交由用户。
- 稳定锚点采用独占行`% jobfit:begin <id>`与`% jobfit:end <id>`；content_hash是两标记之间（不含起始换行、包含结束前换行）的UTF-8字节哈希。锚点不可重名或嵌套。
- 主文件 `resume-zh.tex` 中，把整个 `\ResumeHeader` 及其参数放在 `% jobfit:begin identity` 和 `% jobfit:end identity` 之间。`\input{content-zh.tex}` 可以留在锚点外。正文文件内的可见内容也要有锚点。
- 随包页眉可直接使用 `\faPhone`、`\faEnvelope`、`\faGithub` 和 `\faGlobe`。需要在联系方式和下一行之间留出模板的 4pt 时使用 `\ResumeHeaderBreak`。
- 缺失项写作 `[姓名]`、`[联系电话]`、`[邮箱]` 或 `[待填写字段名]`，例如 `[待填写到岗时间]`。占位符只作可见文字。真实链接采用 `https://` 或 `mailto:`，网址可包含 `~`，其中的 `#`、`%` 和 `&` 分别写作 `\#`、`\%` 和 `\&`。
- 首次编辑同时替换 `resume-style.sty` 的样例 PDF 标题和作者。保留同一行紧邻的 `pdftitle={...},pdfauthor={...}`，只改花括号内的纯文本，例如 `pdftitle={求职简历},pdfauthor={}`。
- 第一次把正文写入 TeX 前，用本轮已选的确认事实逐句核对三处容易返工的表述：技能程度、本人承担的责任、数字的单位与归属。例如档案只有“英语六级”，首稿就写“英语六级”；“能熟练阅读英文技术文档”需要另外的事实支持。证据不足时收紧措辞，已有依据可直接复用。随后的 PDF 内容与版面审阅照常进行。
- `resume patch`带expected_revision、expected_manifest_hash、逐文件hash或锚点hash；同一事务登记新revision与claims。首次替换使用replace_exact，后续优先replace_anchor；claims_patch同时更新证据。identity用于联系占位，structure仅用于栏目等无事实结构，不能藏入未映射事实。
- `resume checkpoint`先保存人工修改，带read观察到的manifest hash；不拒绝保留有语法问题的人工文件，但清空旧claims，重新映射和复核后才能通过。不能以checkpoint绕过构建策略。
- `resume check`验证冻结资源、策略、样例残留、锚点/引用，返回待语义审核；不会证明所有文字真实。EvidenceRef可定位经历fact或metadata/field，以及档案item的field。
- `resume check`同时检查必要字段的可见位置、确认学历/课程/荣誉、实习/项目标题、每条独立锚点及箭头/原始Markdown/证据标记残留。正文只写背景的地方不能冒充标题字段。缺项会阻断 passed/adopted；可见占位属于 needs_fill。
- 默认模板的页眉和教育区还须人工逐槽对照[必要内容契约](content-contract.md#随包默认模板页眉与教育区逐槽保留)及绑定版本模板：检查意向岗位、电话/微信、邮箱/GitHub、`\ResumeHeaderBreak` 后的博客链接、到岗时间/MBTI、照片位、两条四参数教育行，以及分别带原标签的绩点/排名/英语/课程/荣誉。逐槽核对已知值与占位，并在 PDF 检查四列对齐和断行；不能把指标藏进学历格或把日期放入学历状态格。硕士行仅凭用户明确仅本科的依据可删除。任一槽位缺失或错位先修复，不能提交 content/layout passed；`resume check` 当前不保证这些模板槽位全部存在，不能以通过代替此项核对。
- `resume build`固定revision/source hash/policy。受控XeLaTeX使用已审查样式和正文命令白名单，禁shell escape与自动安装；单次45秒。所有项目输出、临时文件在根内；运行时既有宏包/系统字体是信任依赖，不支持任意不可信模板。成功才发布current；失败日志保留，旧build身份不改。
- `resume inspect`必须带当前build/pdf hash，生成全页PNG和文字边界线索；2/3附近2bp为工程误差带，标uncertain；不能把估计当精确占用证明。
- `resume review`分别提交scope=content/layout。passed要求pages_seen覆盖所有页，page_results逐页含page/status/notes，且没有阻断finding。实际查看后才提交；宿主提交 reviewer=host，用户亲自审阅才使用 user。当前不支持用resolutions盖过阻断发现，修复后重新构建检查。
- content passed 还要求 `line_reviews=[{anchor_id,status,notes}]` 恰好覆盖每个 ResumeItem/ResumeSubItem 锚点且都为 passed，notes 说明实际核对的分工、状态、数字口径与因果、单条重点和自然表达。不能只给整页“看起来正常”。此记录证明完成了声明的审阅，不自动证明语义正确。
- `resume status`同时给preview_status与delivery_readiness；源变化、事实新鲜度变化、旧PDF覆盖及未恢复操作不会ready。FactSync、独立trial与最终交付见 modification-delivery.md。

源文件与构建发布复用operation账本。IO_ERROR后先request read，查operation inspect，再以新request_id恢复；并发工具使用工作区OS锁，竞争者DB_BUSY。未知工作字节保留并返回冲突。模板policy update生成新登记版本但复用原不可变资源；不会偷偷改变已有岗位绑定。排版权限不能通过policy扩大。

当前适配模板：resume-zh.tex / content-zh.tex / resume-style.sty及模板许可证。CompactItems改变行距，不能由生成正文新增；固定样式自身布局代码与模型新增代码分别检查。自定义模板需同样受审查的适配器，登记成功不代表可执行。

## 一页稿验收

首次生成、重新选材或用户要求写满一页时，在提交 layout review 前看当前全页 PNG。按模板的正常字号、行距和底边距，判断末条正文到可用正文区底边还能排下什么。`pages[0].coverage_estimate` 可帮助定位留白；照片、装饰线和页脚不能算作正文末行。

若剩余空间容得下有信息增量的一句或一条，回到同一快照，优先补入重点经历中尚未呈现的判断依据、本人行动、交付或验证结果，再考虑其他有独立价值的经历。例如页底还容得下三行，稿里只写了“参与用户访谈”，而确认材料还记录了本人怎样梳理客户场景、怎样根据关键流程的阻塞程度评估需求，就补上这两项，再看新版 PDF。此时直接提交一页通过，或拉大条目间距填掉这三行，都不合格。

重读目标锚点，补写并更新 claims，重新 check、build、inspect 和看图。若溢出一两行，优先精简重复背景，保留新增的有效证据。直到模板正常底边距以上的余量已放不下下一项有价值的内容，再对当前版本提交审阅，在 layout notes 写明页底实际余量。若仍有明显留白但定向扩读后确无可用事实，展示待补预览并指出最值得补充的具体材料。局部改稿遵守用户指定范围。
