# Job-fit · 基于个人经历库的简历生成 Skill

[English](#english)

从你的旧简历或项目记录等工作资料中提取反映个人能力的信息，整理为可复用的经历库。
当你有投递需求时，直接输入目标岗位JD，Job-fit 会拆分岗位JD，从用户已确认过的事实项中检索相关经历，并交付可编辑的 LaTeX 源码和 PDF预览。

## 面向痛点

想让简历更容易通过初筛，简历就需要按岗定制，可是每投一个岗位，简历就得重新改一遍，反反复复，耗时又耗力？

这个skill帮助你从重复的简历制作中脱身，把精力放在更重要的面试准备中去

## 这个SKill能提供什么能力？

- **经历复用**　一次确认，永久复用，无需反复梳理经历。
- **按岗位生成简历**　输入目标岗位 JD，按选定模板交付 LaTeX 源码和 PDF。

| 功能 | 触发方式 | 输出 |
| --- | --- | --- |
| **经历录入** | “这是我的旧简历和实习记录，帮我整理进经历库。” | 一份结构化的待确认事实工作项。确认后保存到本地经历库，后续投递不同岗位时可直接复用。 |
| **简历定制** | “这是我想投的岗位 JD，帮我生成一份简历。” | 从已确认的事实工作项中选材，按岗位要求突出重点，交付**可编辑的 LaTeX 源码和 PDF 简历预览**。可指定模板，未指定时使用默认 LaTeX 模板。 |
## 安装方法

1. 在 [GitHub Releases](https://github.com/Freyyya-oi/job-fit/releases) 下载 `jobfit-<版本>.zip`，解压后将完整的 `jobfit/` 文件夹放入宿主的 Skills 目录。安装入口为 `jobfit/SKILL.md`。

2. 在 Codex、Antigravity 这类支持 Agent Skills 的 AI 编程工具中新建一个求职工作区。首次使用时，在对话框中输入：

  > 请使用 $jobfit 检查依赖，在当前文件夹初始化求职工作区。生成简历时使用随包提供的默认模板。

当前运行环境为 Windows。录入需要 Python 3.11+ 和安装包列出的 Python 依赖；生成由宿主直接读取数据库、编辑文件、调用 XeLaTeX 并查看 PDF，默认模板需要系统微软雅黑。PDF 查看使用宿主能力，不强制依赖 Poppler。不同 JD 各用独立目录，简历历史由用户自行管理。详细命令见[运行环境说明](jobfit/references/runtime.md)。

## 快速上手

**第一步，录入经历。** 向 AI 描述自己做过的工作，也可以附上旧简历、项目记录或其他相关资料。

> 这是我的xx经历，帮我整理进经历库

**第二步，事实确认。** 指出事实项的修正。

> 事实确认无误/xxx处有误，请修改

**第三步，发送目标 JD，生成简历。**确认经历后，把公司、岗位和招聘原文一起发给宿主，等待简历生成。

> 这是目标岗位JD，生成一份简历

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

1. Download `jobfit-<version>.zip` from [GitHub Releases](https://github.com/Freyyya-oi/job-fit/releases). Extract it and place the entire `jobfit/` folder in your host’s skills directory. The entry point is `jobfit/SKILL.md`.
2. Open a workspace for your job search in an AI coding tool that supports Agent Skills, such as Codex or Antigravity. On first use, enter this prompt in the chat:

   > Use `$jobfit` to check dependencies and initialize my job-search workspace in the current folder. Use the bundled default template when generating resumes.

The current runtime environment is Windows. Ingestion requires Python 3.11+ and the listed Python dependencies. For generation, the host reads SQLite, edits files, runs XeLaTeX and views the PDF directly; the default template needs Microsoft YaHei. Poppler is optional when the host can view PDFs. Each JD has its own folder; resume history is managed by the user. [Runtime setup and commands](jobfit/references/runtime.md)

### Quick start

**Step 1. Add your experience.** Describe your work or attach an old resume, project notes, or other relevant records.

> Here’s my experience with [project or role]. Please organize it for my experience library.

**Step 2. Confirm the facts.** Review the draft and point out any corrections.

> The facts are correct. / Please correct [detail].

**Step 3. Share the job description and generate your resume.** After confirming your experience, send the company name, role, and full job posting to your host.

> Here’s the job description for my target role. Please generate a resume.

### Example output

> **Customer validation and requirements prioritization** — Interviewed enterprise customers to map data sources, flows, and downstream uses, then compared their workflows with existing features to identify gaps. Designed a customer validation funnel, built a BI dashboard to track progress at each stage, and reported blockers in weekly meetings. Worked with product and engineering teams to prioritize requests based on the scope of the module, the impact on critical workflows, and available workarounds, then tracked those requests through delivery.
