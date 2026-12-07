<p align="right">
  <a href="./README.md">English</a> | <strong>简体中文</strong> | <a href="./SKILL.md">SKILL.md</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/readme/zh-CN/hero-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="./assets/readme/zh-CN/hero-light.svg">
    <img src="./assets/readme/zh-CN/hero-light.svg" width="100%" alt="otto-code-review 首屏总览：展示瑞士编辑风主审查单、零依赖前置告警、已回读确认的源码红线缺陷与覆盖率核验">
  </picture>
</p>

**`otto-code-review` 是一个面向 AI 编程 Agent 的风险分级代码审查 Skill。** 它先用零依赖 Python 脚本采齐改动范围、越界、膨胀、换行翻写与项目验证资产，再分流到轻量核对或独立五维深审，并要求主 Agent 逐条回读源码后才报问题。

<p align="center">
  <a href="#解决什么问题">解决什么问题</a> |
  <a href="#工作流程">工作流程</a> |
  <a href="#快速开始">快速开始</a> |
  <a href="#使用示例">使用示例</a> |
  <a href="#能力边界数据与隐私">边界与隐私</a> |
  <a href="#目录结构">目录结构</a>
</p>

## 解决什么问题

直接让 AI 审查代码常卡在两个极端：改两行文案也拖着跑整套重审；跨模块动到状态机或存储时，却只挑几条命名琐事，漏掉静默吞错、全 mock 假测试、越界改文件与大 Diff 漏审。

<table width="100%">
  <tr>
    <td width="50%" valign="top">
      <strong>1. 零依赖前置体检脚本</strong><br>
      <code>scripts/review_helper.py</code>（Python 3.10+ 标准库）自动采集行号区间、删除重命名、<code>--allow</code> 越界、流式全文件膨胀、CRLF 翻写、可信 <code>otto-dev</code> Profile v1 规则与项目验证资产。
    </td>
    <td width="50%" valign="top">
      <strong>2. 按风险分档隔离审阅</strong><br>
      样式与低风险小改走轻量核对；并发、存储、鉴权、对外契约及告警改动进入全新只读子 Agent 或独立模型，避免顺着写码惯性自圆其说。
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>3. 主 Agent 回读，拒绝臆测</strong><br>
      独立子 Agent 或 <code>ocr</code> CLI 抛出的每条线索都须回读源码核实，按 <strong>Reproduced（已确认）</strong> 与 <strong>Uncertain（待确认）</strong> 分组。
    </td>
    <td width="50%" valign="top">
      <strong>4. 覆盖率、行为影响与证据边界</strong><br>
      强制核算 <code>total / reviewed / skipped</code>，单独列出 <strong>Behavior &amp; Impact</strong>，并写清实跑快测结果与未验证层级。
    </td>
  </tr>
</table>

### 审查质量前后对照

| 常见 AI 泛泛审查 | 使用 `otto-code-review` 后 |
| --- | --- |
| *“整体挺清楚的，建议把变量 `tmp` 改名提升可读性。”* | **`Must Fix` `src/store.ts:142`（已确认）** — 空 `catch` 在 `ack()` 前吞掉写盘错误；已回读源码并经局部契约测试复现。 |
| 14 个改动文件里静默只审了 8 个，其余一字未提。 | 输出 **`14 / 14 已审 · 0 跳过`**，同时标出 `src/worker.ts`（`640 行，净增 +88`）膨胀与 `docs/api.md` 整文件换行翻写。 |
| 改 2 行错别字也开重审；动到协议核心却漏跑 `formal/`。 | 错别字自动分流**轻量审查**；动到协议文件自动探测 `formal/*.tla` 与 `verify-*` 并要求双层复验。 |

### 前置脚本输出示例

进入模型评审前，`scripts/review_helper.py` 先产出一份确定性范围与风险摘要：

```text
# 待审改动清单（范围：main..working-tree）
- 共 4 个文件，+142 / -19 行
- 仓库规范文件：`AGENTS.md` (58 行)
- 探测到项目审查/验证资产：OCR 规则 `.opencodereview/rule.json`；TLA+ 模型 `formal/Protocol.tla`；验证 CI `.github/workflows/formal-check.yml`
- [高风险目录] 1 个文件，按独立深审处理：`src/storage/ledger.ts`
- [文件膨胀告警] 1 个代码文件超上限（500 行）：`src/worker.ts` (548 行, 净增 +52)
- [触及形式化/验证资产] 1 个文件，按独立深审并同步核验双层测试：`formal/Protocol.tla`
```

## 工作流程

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/readme/zh-CN/pipeline-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="./assets/readme/zh-CN/pipeline-light.svg">
    <img src="./assets/readme/zh-CN/pipeline-light.svg" width="100%" alt="otto-code-review 三阶段审查闭环：第一阶段用 review_helper.py 做零依赖前置体检，第二阶段按风险走轻审或独立五维深审，第三阶段以白色主卡片突出主 Agent 源码回读核验与验证升级">
  </picture>
</p>

| 档位 | 触发条件 | 执行路径 |
| --- | --- | --- |
| **轻量审查** | 纯样式、排版、文案或低风险小改，且无脚本告警 | `review_helper.py` -> 核对基建复用、多语言配对、行为影响与局部快测 |
| **独立深审** | 核心逻辑、并发/异步、存储、鉴权、对外契约，或命中高风险/膨胀/资产告警 | `review_helper.py` -> 全新只读子 Agent 五维深审 -> 主 Agent 回读核实 -> 衔接实证/形式化检查 |
| **PR / 规则分发增强** | 审 GitHub PR、大跨度分支，或仓库配置了 `.opencodereview/rule.json` | 按 [references/ocr-integration.md](./references/ocr-integration.md) 联动本机 `ocr` CLI 并入统一复核门禁 |
| **审查规则瘦身** | 定期清理 `AGENTS.md`、`REVIEW.md` 或 `.opencodereview/rule.json` | 按「严进常删」提议移除误报、窄规则或已被 linter/单测接管的条目 |

> [!IMPORTANT]
> **默认严格只读。** 除非你明确授权修复（例如“review and fix”），否则绝不修改源码、测试或文档；任何标为 `Must Fix` 的阻塞问题都必须经主 Agent 亲自回读源码确认。

<details>
<summary><strong>五维深度审查细则（展开查看）</strong></summary>

1. **业务闭环、正式产物与测试真假**：核对脱离开发目录后的打包自包含与跨平台兼容（Windows/POSIX 路径、换行、文件锁），拦截全 mock 自证、脆性文案断言、固定长 `sleep` 以及读写用户真实环境的坏测试。
2. **基建复用与防文件膨胀**：排查重复造轮子，结合 `[文件膨胀告警]` 拦截把独立新职责继续塞进超限巨文件的改动。
3. **冗余与高维护算法**：清理死分支、多余类型套娃防御，以及把简单问题绕成晦涩状态机的自研算法。
4. **运行期缺陷与遗漏**：核查空值/越界崩溃、异步取消残留、空 `catch` 静默吞错、请求路径阻塞 I/O、多语言文案漏改一边和删除后残留引用。
5. **安全与兼容**：检查注入/路径穿越/鉴权绕过/敏感信息泄露、存储迁移与回退、未声明的对外接口破坏性变更以及依赖锁文件一致性。

</details>

## 快速开始

**前置条件**：Git 与 Python 3.10+（仅用标准库，无需 `pip install`）。**默认无需任何额外配置或 API Key。** 仅当需要审查 GitHub PR 或解析 `.opencodereview/rule.json` 时，才需要可选安装 `ocr` CLI（`npm i -g @alibaba-group/open-code-review@latest`）。

### 1. 安装 Skill

**方式一：直接让 Agent 安装（推荐）**

```text
请帮我安装这个 Skill：https://github.com/Isaac-ingrid/otto-code-review
```

**方式二：命令行安装**（可选安装方式；仅 `npx` 本身依赖 Node.js，本 Skill 运行不依赖 Node.js）：

```bash
npx skills add Isaac-ingrid/otto-code-review
```

**方式三：手动克隆**到项目 `.agents/skills/` 目录：

```bash
git clone https://github.com/Isaac-ingrid/otto-code-review.git .agents/skills/otto-code-review
```

### 2. 本地验证（安全只读）

在任意 Git 仓库运行采集脚本（macOS/Linux 用 `python3`，Windows 用 `py -3` 或 `python`）：

```bash
python .agents/skills/otto-code-review/scripts/review_helper.py --workspace .
```

**完成判定**：退出码为 `0`，输出识别到的改动范围（`working-tree`、`auto:main...HEAD` 或 `auto:HEAD~1..HEAD`）、改动行号区间及探测到的规范与验证资产。

运行内置回归测试：

```bash
python -m unittest discover -s .agents/skills/otto-code-review/tests -v
```

**完成判定**：全部回归单元测试通过（`OK`），覆盖共享 `otto-dev` Profile v1 夹具、超限可信 Profile 处理、流式全文件行数统计与 `--base` 选项安全校验。

> [!TIP]
> 在目标仓库 `AGENTS.md` 中加入 `## 开发约定（otto-dev）` 小节（展开下方折叠块查看格式），`review_helper.py` 即可自动识别项目专属的高风险目录、禁改目录与形式化触发路径。

## 使用示例

- **对照方案审查工作区**：`请用 otto-code-review 对比 main 审查当前改动。允许范围：src/export/** 与 tests/export/*。保持只读，按 Reproduced / Uncertain 输出结论。`
- **大分支或 PR 联动 `ocr`**：`请用 otto-code-review 的 PR/规则分发模式审查当前分支相对 main 的改动，核对文件覆盖率、调用方行为影响以及是否需要同步跑 formal/。`
- **定期清理审查规范**：`运行 otto-code-review 的规则瘦身模式检查 AGENTS.md 和 REVIEW.md，列出已被 linter/单测覆盖或长期未复发的条目。`

<details>
<summary><strong>可选：在 AGENTS.md 与 .opencodereview/rule.json 中声明风险边界</strong></summary>

在仓库根目录 `AGENTS.md` 或 `CLAUDE.md` 中加入标题包含 `otto-dev`（兼容 `oil-dev` / `dev-profile`）的小节：

```markdown
## 开发约定（otto-dev）

- 快测：`pnpm test --run`
- 高风险：`src/storage/**`, `src/auth/**`
- 禁改：`vendor/`, `generated/`
- 验证触发：`src/protocol/**`
- 文件上限：500
```

按路径通配符配置 `ocr` 规则见 [references/ocr-integration.md](./references/ocr-integration.md)。

</details>

## 能力边界、数据与隐私

- **默认只读**：除非用户明确要求“review and fix”，绝不修改业务源码、测试断言或规范文档。
- **无需额外密钥，默认纯本地运行**：`review_helper.py` 在本地离线执行，除当前编程 Agent 会话本身外不向外部发送代码；仅当你主动启用可选 `ocr` Native 模式（发送到你自配的模型提供商）或 GitHub PR 模式（通过本地 `gh` CLI）时才会发生外部请求。
- **输入与可信 Profile 防护**：在调用 `git diff` 前拒绝 `-` 开头的 `--base` 选项参数并将范围端点解析为 commit OID；读取可信 `otto-dev` Profile 前先检查 Git blob 元数据大小再限量读取，超限或读取失败时标为 `trusted_base_ref_incomplete`，不回退工作区掩盖。
- **平台与宿主兼容**：脚本与全套回归单测已在 Windows（Python 3.10+）实机通过，macOS/Linux 代码层面无平台假设、待实机验证；宿主不支持启动只读子 Agent 时，自动降级为当前会话独立只读复核并在报告中标注未隔离上下文。
- **职责边界与配套技能**：只审已写代码与测试，不审未动工方案；探测到 `formal/*.tla` 与 `verify-*` 缺口时提示升级，从零设计 Sweep Grid、有界 TLA+ 或隔离实证收据请交由 [otto-formal-verify](https://github.com/Isaac-ingrid/otto-formal-verify)。

## 目录结构

```text
otto-code-review/
├── SKILL.md                         # 风险分级主流程、回读核验门禁与结构化输出契约
├── README.md                        # 英文首页
├── README.zh-CN.md                  # 简体中文首页
├── LICENSE                          # MIT 许可证
├── assets/readme/                   # 亮/暗自适应纯 SVG（en 与 zh-CN）
├── references/
│   ├── review-playbook.md           # 五维细则、独立深审提示词模板与严进常删标准
│   └── ocr-integration.md           # 可选 ocr CLI（Delegation / Native / rule.json）指南
├── scripts/
│   └── review_helper.py             # 零依赖 Git Diff、越界、膨胀、换行翻写与验证资产采集脚本
└── tests/
    ├── fixtures/
    │   └── profile-fixtures.json    # 共享 otto-dev Profile v1 行为夹具
    └── test_review_helper.py        # 自动化回归测试
```

## 许可证

本项目采用 [MIT License](./LICENSE) 开源。配套高风险验证方法论：[otto-formal-verify](https://github.com/Isaac-ingrid/otto-formal-verify)。
