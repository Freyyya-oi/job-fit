# 首次与非首次生成

生成简历时先判断是否已有可复用的基础模板。基础模板只保存非经历区：身份页眉、教育（含课程、荣誉）和专业技能。实习经历、项目经历、校园经历永远按当前 JD 重新选材和改写。

## 首次与非首次的判定

- 首次：`.data/workspace/base-resume/base-meta.json` 不存在、损坏，或记录与当前模板/档案版本不匹配且无法原地修复。
- 非首次：元数据存在，模板未变化，且档案非经历区版本未变化。

不能用“这次对话里是否生成过”判断；对话断开后必须依靠工作区文件判断。

## 首次生成

1. 按[生成流程](generation.md)完成完整生成，编译成功并检查全部页面后，再保存基础模板。
2. 从当前岗位文件提取非经历区：
   - `header-base.tex`：主文件中的身份页眉块；默认模板为 `% jobfit:begin identity` 到 `% jobfit:end identity` 之间的 `\ResumeHeader{...}` 内容。
   - `content-base.tex`：正文中除经历区以外的结构，经历区保留模板原有的分区命令和分隔，但清空条目，并用 `% jobfit:begin experiences` 与 `% jobfit:end experiences` 包围。默认模板该区域为 `\SectionGap`、`\ResumeSection{实习经历}`、`\ResumeSection{项目经历}`、`\ResumeSection{校园经历}` 及其间原有分隔。自定义模板按实际识别出的经历区保存，不照搬默认模板分区名。
3. 保存 `.data/workspace/base-resume/base-meta.json`，至少记录：
   - `profile_revision`：当前档案修订号。
   - `template_identifier`：模板来源标识，例如 `default` 或用户模板路径。
   - `template_files`：主入口、正文和样式等实际依赖文件的相对路径及其 SHA256。
   - `base_files`：`header-base.tex` 与 `content-base.tex` 的相对路径及其 SHA256。

基础模板只由已确认档案和选定模板生成，不含 Raw、候选或示例内容。

## 有效判定

生成前按以下顺序校验，任一不满足即视为基础模板失效：

1. `base-meta.json` 存在且能解析，包含 `profile_revision`、`template_identifier`、`template_files`、`base_files`。
2. `header-base.tex` 与 `content-base.tex` 存在、非空，且 SHA256 与 `base_files` 记录一致。
3. 当前档案修订号与 `profile_revision` 一致。
4. `template_identifier` 与本次选定模板来源一致，且 `template_files` 中每个文件存在、SHA256 与记录一致。

失效分两级：

- 完全失效：元数据缺失或损坏、基础文件缺失或哈希不符、模板标识或哈希不符，或无法可靠判断。按首次生成处理，用当前模板和档案重建全部基础区域。
- 部分失效：仅档案修订号变化。只读取变化后的非经历区内容，重建 `header-base.tex` 或 `content-base.tex` 的受影响区域；经历变化不使基础模板失效。

## 非首次生成

1. 先按[有效判定](#有效判定)完成校验；只读取 `base-meta.json`、一行档案修订号和文件哈希，不在判断阶段加载档案正文。
2. 完全失效：按首次生成处理，用当前模板和档案重建，不信任旧文件，也不拿某个岗位的旧 TeX 当作权威基础。
3. 部分失效：只重建档案非经历区受影响区域，再继续选材和改写经历。
4. 全部通过：复制基础模板到新岗位目录，在 `% jobfit:begin experiences` 与 `% jobfit:end experiences` 之间写入按当前 JD 重新选材的经历区，再编译和检查。

## 边界

基础模板是生成过程的复用件，不是交付物；每个岗位目录仍保存完整可编辑 TeX 和最近成功 PDF。`.data/workspace/base-resume/` 位于被忽略的数据区，不进入公开提交。
