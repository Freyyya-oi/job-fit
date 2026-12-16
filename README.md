# Job-fit · 基于个人经历库的简历生成 Skill

[English](#english)

从你的旧简历或项目记录等工作资料中提取反映个人能力的信息，整理为可复用的经历库。
当你有投递需求时，直接输入目标岗位JD，Job-fit 会拆分岗位JD，从用户已确认过的事实项中检索相关经历，并交付可编辑的 LaTeX 源码和 PDF预览。

## 面向痛点

想让简历更容易通过初筛，简历就需要按岗定制，每投一个岗位，简历就得重新改一遍，反反复复，耗时又耗力？

这个skill帮助你从重复的简历制作中脱身，把精力放在更重要的面试准备中去

## 这个SKill能提供什么能力？

- **经历复用**　一次确认，永久复用，无需反复梳理经历。
- **按岗位生成简历**　输入目标岗位 JD，按选定模板交付 LaTeX 源码和 PDF。

| 功能 | 触发方式 | 输出 |
| --- | --- | --- |
| **经历录入** | “这是我的旧简历和实习记录，帮我整理进经历库。” | 一份结构化的待确认事实工作项。确认后保存到本地经历库，后续投递不同岗位时可直接复用。 |
| **简历定制** | “这是我想投的岗位 JD，帮我生成一份简历。” | 从已确认的事实工作项中选材，按岗位要求突出重点，交付**可编辑的 LaTeX 源码和 PDF 简历预览**。可指定模板，未指定时使用默认 LaTeX 模板。 |
## 安装方法

首次使用前，请先准备运行环境，再初始化求职工作区。以下步骤适用于 Windows。

1. **安装 Skill。** 在 [GitHub Releases](https://github.com/Freyyya-oi/job-fit/releases/latest) 下载 `jobfit-<版本>.zip`，解压后将完整的 `jobfit/` 文件夹放入 Codex、Antigravity 等宿主的 Skills 目录。入口为 `jobfit/SKILL.md`；宿主需要支持读写本地文件、执行命令和查看 PDF。

2. **准备 Python。** 安装 [Python 3.11 或更高版本](https://www.python.org/downloads/windows/)，确保宿主可以执行 Python。首次初始化时，让宿主在求职工作区内创建虚拟环境，并按安装包中的 `scripts/requirements.txt` 安装依赖：`jsonschema` 用于录入校验，`pypdf` 和 `python-docx` 用于读取 PDF、Word 原件。

3. **准备 LaTeX 编译器。** 生成 PDF 需要 **XeLaTeX**。已有可用环境可直接使用；否则可下载安装 [MiKTeX（官方 Windows 安装包）](https://miktex.org/download)，其中包含 XeLaTeX。安装后重新打开宿主，运行 `xelatex --version` 确认命令可用。首次编译可能需要联网补装宏包；默认模板还需要系统安装微软雅黑。仅录入文字资料时，可暂不安装 LaTeX。

4. **按需准备轻量编辑器。** 推荐 [TeXworks（官方下载）](https://github.com/TeXworks/texworks/releases)，用于手动编辑 LaTeX 源码并预览 PDF。打开生成目录中的 `resume-zh.tex`，选择 **XeLaTeX** 编译即可。编辑器负责编辑和预览，编译器负责生成 PDF；单独安装编辑器不能替代 XeLaTeX。宿主已支持编辑和 PDF 查看时，可不额外安装编辑器。

## 快速开始

**第一步，初始化环境与工作区（仅首次需要）。** 新建一个专门保存求职资料的文件夹，用宿主打开，然后输入：

> 请使用 $jobfit 初始化当前求职工作区：检查 Python 3.11+，在当前文件夹内创建并使用 Python 虚拟环境，按 Skill 包内 scripts/requirements.txt 安装依赖，执行 doctor 检查，再执行 setup 初始化本地经历库。检查 XeLaTeX 是否可用，并用随包默认模板试编译，确认字体和宏包齐全。缺少系统软件时，请告诉我下载和安装方法。

初始化会在当前文件夹的 `.data/workspace/` 建立本地 SQLite 经历库及资料目录，新库使用 schema v7。Python 依赖检查通过后，还需确认默认模板实际编译成功，才能开始生成 PDF。已有经历库请继续使用原工作区；旧库升级前先备份，再按[运行维护说明](jobfit/references/runtime-maintenance.md)显式升级。

**第二步，录入经历。** 向 AI 描述自己做过的工作，也可以附上旧简历、项目记录等资料：

> 这是我的旧简历和实习记录，请整理成待确认的经历与个人档案。

**第三步，确认事实。** 阅读宿主展示的候选内容，指出修正或明确确认。确认后才会保存到经历库：

> 第 2 条职责改为“协助推进”，其余内容确认无误，请保存。

**第四步，发送目标 JD，生成简历。** 提供公司、岗位和完整招聘原文：

> 这是目标岗位 JD，请根据已确认经历，使用默认模板生成简历，检查全部 PDF 页面，交付可编辑 LaTeX 源码和 PDF。

不同 JD 的产物分别保存在 `简历成品/<公司-岗位-短标识>/`，包含 JD、当前 LaTeX 源码、必要资源和最近成功编译的 `resume.pdf`。需要调整时，直接在对话中提出修改，或用 TeXworks 编辑源码。简历历史由用户自行管理。更多命令见[运行环境说明](jobfit/references/runtime.md)。

## 输出示例

> **客户验证与需求推进**　访谈企业客户，梳理数据来源、流向及下游用途，对照现有功能分析业务场景中的能力缺口。设计客户验证漏斗，搭建 BI 看板跟踪各阶段进展，在周会同步验证阻塞。结合模块定位、关键流程的阻塞程度及替代方案，与产研评估需求优先级并跟进交付。

---

## English

### Job-fit · A resume skill built around your experience

Job-fit turns old resumes, project notes, and other work records into a reusable library of your experience. When you’re ready to apply, paste the job description (JD). Job-fit breaks down the requirements, finds relevant experience among the facts you’ve confirmed, and delivers editable LaTeX source and a PDF preview.

### What problem does it solve?

Tailoring your resume can help it get past the initial screening. But rewriting it for every job takes time and energy. Job-fit handles the repetitive work so you can spend more time preparing for interviews.

### What can the skill do?

- **Reuse your experience.** Confirm the details once and reuse them across applications.
- **Tailor your resume to a role.** Provide the job description and get LaTeX source and a PDF in your chosen template.

| Feature | Example prompt | Output |
| --- | --- | --- |
| **Add experience** | “Here are my old resume and internship notes. Please add them to my experience library.” | A structured draft of what you did, ready for review. Once you confirm it, Job-fit saves it to your local library for future applications. |
| **Tailor a resume** | “Here’s the job description for the role I’m applying for. Please generate a resume.” | **Editable LaTeX source and a PDF preview** highlighting the confirmed experience most relevant to the role. Choose a template or use the default LaTeX template. |

### Installation

Before first use, prepare the runtime environment, then initialize your job-search workspace. These steps target Windows.

1. **Install the skill.** Download `jobfit-<version>.zip` from [GitHub Releases](https://github.com/Freyyya-oi/job-fit/releases/latest). Extract it and place the entire `jobfit/` folder in your host's Skills directory, such as Codex or Antigravity. The entry point is `jobfit/SKILL.md`. The host must support local file access, command execution and PDF viewing.
2. **Prepare Python.** Install [Python 3.11 or later](https://www.python.org/downloads/windows/) and make sure your host can run it. During initialization, ask the host to create a virtual environment inside your workspace and install the skill's `scripts/requirements.txt`: `jsonschema` for ingestion validation, and `pypdf` / `python-docx` for reading PDF and Word source files.
3. **Prepare a LaTeX compiler.** PDF generation requires **XeLaTeX**. Use an existing installation, or install [MiKTeX for Windows](https://miktex.org/download), which includes XeLaTeX. Reopen the host after installation and check `xelatex --version`. The first compilation may require internet access to install missing packages. The default template also requires Microsoft YaHei. You can defer LaTeX setup if you only want to add text materials for now.
4. **Optionally install a lightweight editor.** [TeXworks (official downloads)](https://github.com/TeXworks/texworks/releases) supports source editing and PDF preview. Open the generated `resume-zh.tex` and select **XeLaTeX** to compile it. An editor handles editing and preview; a compiler produces the PDF. Installing an editor alone does not replace XeLaTeX. You can skip the editor if your host already supports editing and PDF viewing.

### Quick start

**Step 1. Initialize the environment and workspace (first use only).** Create a dedicated folder for your job search, open it in the host and enter:

> Use `$jobfit` to initialize this job-search workspace: check Python 3.11+, create and use a virtual environment inside this folder, install dependencies from the skill's scripts/requirements.txt, run doctor, then run setup to initialize the local experience library. Check XeLaTeX and test-compile the bundled default template to verify fonts and packages. If system software is missing, show me how to download and install it.

Initialization creates the local SQLite library and material folders under `.data/workspace/`, using schema v7 for a new database. After the Python dependency check, confirm that the default template actually compiles before generating PDFs. Keep using your existing workspace if you already have a library. Back up an older database before an explicit upgrade as described in [runtime maintenance](jobfit/references/runtime-maintenance.md).

**Step 2. Add your experience.** Describe your work or attach an old resume, project notes or other materials:

> Here are my old resume and internship notes. Please organize them into experience and profile drafts for my review.

**Step 3. Confirm the facts.** Review the displayed drafts and request corrections or explicitly confirm them. Only confirmed content is saved:

> Change my responsibility in item 2 to “assisted with delivery.” The rest is correct; please save it.

**Step 4. Share the JD and generate your resume.** Send the company, role and full job posting:

> Here is the target JD. Use my confirmed experience and the default template to generate a resume, check every PDF page, and deliver editable LaTeX source and the PDF.

Each JD has its own folder under `简历成品/<company-role-short-id>/`, containing the JD, current LaTeX source, required resources and the last successfully compiled `resume.pdf`. Request changes in chat or edit the source with TeXworks. Resume history is managed by the user. See [runtime setup and commands](jobfit/references/runtime.md) for details.

### Example output

> **Customer validation and requirements prioritization** — Interviewed enterprise customers to map data sources, flows, and downstream uses, then compared their workflows with existing features to identify gaps. Designed a customer validation funnel, built a BI dashboard to track progress at each stage, and reported blockers in weekly meetings. Worked with product and engineering teams to prioritize requests based on the scope of the module, the impact on critical workflows, and available workarounds, then tracked those requests through delivery.
