# 修改、试编译、事实同步与简历交付

## 局部修改

按[模板交付规则](template-delivery.md)处理授权范围；换模板时重建交付依据。

resume read 读取当前 work、claims、bindings、anchors。外部改动先 checkpoint，再重新读取目标锚点与哈希；checkpoint 会清除 claims，需按实际保留的内容重建映射。resume patch 携带 expected_revision、expected_manifest_hash 和每个锚点 expected_text_hash。SOURCE_CHANGED 或 ANCHOR_NOT_FOUND 时重读，不猜测重建，也不恢复用户删除的段落。

## 分页方案

先 build/inspect 当前版，再 artifact save(type=modification_plan)，绑定 base_revision、base_source_hash、build_id、pdf_hash，保存用户原话 SourceRef。至少列出一页和两页选项；不足以填满两页时明确 unavailable 与原因，不扩写事实或扩大间距凑页。

方案 changes 使用已有稳定 anchor_id；protected_anchor_ids 标记本次必须保留的新增内容。当前实现只允许方案内 replace_anchor，不接受方案选择下的全文件替换；样式间距调整也需先有明确锚点和模板策略许可。

随包样式的三个锚点为 `item_gap`、`SectionGap` 和 `ProjectGap`。从 `resume read` 读取当前样式和锚点哈希，按绑定策略中同名参数的 `editable` 值决定能否修改。保留锚点内其余字节，只改间距数值。一级和二级条目共用 `item_gap` 的数值。旧模板版本可能缺少这些锚点或许可。

独立试编译仍用 resume build，增加：

```json
{"trial":{"plan":{"id":"artifact_id","revision":1},"option_id":"one","edits":[{"op":"replace_anchor","anchor_id":"summary","expected_text_hash":"sha256:...","new_tex":"..."}]}}
```

trial 返回 trial_pdf，current_pdf 为 null；不改变 work、source revision 或 current PDF。用该 build_id/trial_pdf.sha256 执行 inspect，再实际看图。保存方案新 revision，将对应 option.validation 设 checked，并填写 verified_build_id。工具要求页数及版面检查满足目标，且试编译对应同一选项和保护范围。

resume patch 的 plan_selection 指定精确 plan revision 和 option_id；requires_user_choice 时附用户选择原话 user_instruction_ref。checked 选项必须使用与试编译完全相同的 edits。PLAN_STALE 时重读并重做方案，不能套旧选择。应用后再次 build/inspect/content+layout review；trial 不接受正式 review，也不能交付。

## 事实提交与同步

事实纠正统一按[录入流程](ingestion.md)：ingestion review 固定候选 → 根据真实用户授权 ingestion commit → 保留 results 中全部 mutation_id → generation start(snapshot.mode=replace_refs,parent_generation_id=当前generation) → 对新 snapshot 核对受影响事实及正文引用 → resume patch(adopt_generation={generation_id,mutation_ids},claims_patch,edits)。明确局部纠正可使用原指令授权，无须重复询问，不调用旧事实写入口。分页选择、交付采用等仅需登记原话时，可用 ingestion review 的 sources 字段、空 drafts 保存来源，并从 context_path 获取 SourceRef；不创建事实、不额外要求经历审核。

只采用提交回执实际覆盖的版本变化；保留模板、策略和岗位身份。对照旧稿查全正文、总结、技能、标题等相关表达。新 generation、bindings 与 claims 随源修订一起保存，旧源与其他岗位不改写。

resume status.pending_fact_sync 由不可变 mutation 和源历史推导，可覆盖事实提交后、源操作尚未开始的中断。facts_committed_resume_pending 表示事实已提交；source_updated_review_pending 表示源已采用但检查未完成；同版本检查全通过后 complete。complete 仍保留在返回数组作为审计记录，按 status 过滤真正待处理项。它不保证发现没有登记引用的语义关联。

文件失败先 request read/operation inspect/recover，恢复原操作；不重做成功的事实提交。直接编辑 TeX 不自动提交 Wiki 或 profile。

## 交付

delivery export 指定 resume_id/revision/build_id/expected_pdf_hash、formats 与 usage_notes。工具核对入口、所有内容 TeX、环境依赖及占位列表（当前适配器至少声明xelatex、Microsoft YaHei、geometry/fontspec/xeCJK/xcolor/fontawesome5/graphicx/hyperref与所有随包字体；不能因旧登记未声明环境而省略）；notes 的路径相对于源项目。交付 work_root 中的完整源码和当前已核对的 PDF。

adoption_ref 必须来自 user_text，宿主确认原话明确对应当前展示的源版本、build 与 PDF hash；工具把其与精确版本一起登记。采用前 source/check、build/inspect、content/layout review 必须一致且通过。preview 可以保留待修问题，README 会显示检查状态。可选 Markdown 需给实际文件指纹。

交付时给出岗位成品目录链接，并标明主 TeX、正文和 PDF 文件名；旧项目按实际登记位置给链接。用户说“采用这版”即可，宿主从当前预览取得核验字段。每次更新沿用同一组路径，用户可用 Git 自行留档。旧交付回执只用于核对操作，源码变化或 PDF 被替换时重新检查当前结果。

人工改动的意图会影响续改而用户未说明时，简述候选解释并确认；明确填写直接保留。工具的 affected_anchor_ids 仅覆盖已登记引用，事实同步仍需核查全稿语义关联。所有影响 PDF 的修改均重编译并查看全部页面；赞许或构建成功不等于采用。adopted 与 needs_fill 独立，有占位时称“已交付、待填写”。
