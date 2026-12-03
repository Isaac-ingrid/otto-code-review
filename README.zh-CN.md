<p align="right">
  <a href="./README.md">English</a> | <strong>简体中文</strong> | <a href="./SKILL.md">SKILL.md</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/readme/zh-CN/hero-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="./assets/readme/zh-CN/hero-light.svg">
    <img src="./assets/readme/zh-CN/hero-light.svg" width="100%" alt="otto-code-review 首屏总览：展示 review_helper.py 范围与膨胀告警、风险分档以及主 Agent 回读核验后的结论面板">
  </picture>
</p>

**`otto-code-review` 是一个面向 AI 编程 Agent 的风险分级代码审查 Skill。** 它先用零依赖 Python 脚本采齐真实 Git 改动、方案越界、文件膨胀、换行符整文件翻写和项目验证资产，再按风险分流到轻量核对或独立只读五维深审，并要求主 Agent 逐条回读源码后才输出结论。

<p align="center">
  <a href="#解决什么问题">解决什么问题</a> |
  <a href="#工作流程">工作流程</a> |
  <a href="#快速开始">快速开始</a> |
  <a href="#使用示例">使用示例</a> |
  <a href="#能力边界数据与隐私">边界与隐私</a> |
  <a href="#目录结构">目录结构</a>
</p>

## 解决什么问题

直接让 AI 审查代码常出现两种极端：改两行文案也拖着跑全套重审；真正跨模块改状态机或存储时，却只挑几条命名琐事，漏掉静默吞错、全 mock 假测试、越界改文件和漏审文件。

`otto-code-review` 把机械采集与语义判断拆开处理：

- **按风险自动分档**：样式、文案和低风险小改走轻量核对；并发取消、存储迁移、鉴权、对外契约以及命中高风险告警的改动，进入全新只读子 Agent（或独立模型）做五维深审，避免顺着写代码时的惯性自圆其说。
- **零依赖前置体检脚本**：`scripts/review_helper.py` 仅用 Python 3.10+ 标准库，自动输出精确改动行号、删除/重命名路径、`--allow` 方案越界、大文件净增膨胀、Windows CRLF 整文件翻写，以及项目内已有的 `verify-*` 技能、`formal/*.tla` 与 `.opencodereview/rule.json`。
- **逐条回读，拒绝猜测**：独立子 Agent 或 `ocr` CLI 抛出的每条问题，必须经主 Agent 回读源码核实，再分为 **Reproduced（已确认）** 与 **Uncertain（待确认）** 两组输出。
- **强制覆盖率与行为影响**：大改动逐项核对 `total / reviewed / skipped` 及跳过原因，并单独在 **Behavior & Impact** 中交代对既有调用方、CLI/API 或用户流程的前后变化。
- **诚实写明证据边界**：报告固定列出本次实际运行的局部快测命令与结果，并明确标注尚未验证的层级，不拿无关绿灯单测代替真实闭环。

### 前置脚本输出示例

在任意 Git 仓库执行 `scripts/review_helper.py`，进入审查前即可拿到结构化范围与告警：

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
    <img src="./assets/readme/zh-CN/pipeline-light.svg" width="100%" alt="otto-code-review 四阶段流水线：范围采集、风险分档路由、主 Agent 源码回读核验、实证与形式化升级报告">
  </picture>
</p>

### 审查档位

| 档位 | 触发条件 | 执行路径 |
| --- | --- | --- |
| **轻量审查** | 纯样式、排版、文案或低风险小改，且无高风险/膨胀/协议告警 | `review_helper.py` -> 核对基建复用、多语言配对、行为影响与局部快测 |
| **独立深审** | 核心逻辑、并发/异步、存储、安全、对外契约，或命中脚本告警 | `review_helper.py` -> 全新只读子 Agent 五维深审 -> 主 Agent 回读核实 -> 衔接实证/形式化检查 |
| **PR / 规则分发增强** | 审 GitHub PR、超大跨度分支，或仓库配置了 `.opencodereview/rule.json` | 按 [references/ocr-integration.md](./references/ocr-integration.md) 联动本机 `ocr` CLI 并入统一复核流程 |
| **审查规则瘦身** | 定期清理 `AGENTS.md`、`REVIEW.md` 或 `.opencodereview/rule.json` | 按「严进常删」标准提议删掉误报、窄规则或已被脚本接管的条目 |

### 五维审查重点

1. **业务闭环、正式产物与测试真假**：检查脱离开发目录后的打包自包含与跨平台兼容（Windows/POSIX 路径、换行、文件锁），拦截全 mock 自证、脆性文案断言、固定长 `sleep` 以及读写用户真实环境的坏测试。
2. **基建复用与防文件膨胀**：排查重复造轮子，结合 `[文件膨胀告警]` 拦截把独立新职责继续塞进超限巨文件的改动。
3. **冗余与高维护算法**：清理死分支、多余类型套娃防御，以及把简单问题绕成晦涩状态机的自研算法。
4. **运行期缺陷与遗漏**：核查空值/越界崩溃、异步取消残留、空 `catch` 静默吞错、请求路径阻塞 I/O、多语言文案漏改一边和删除后残留引用。
5. **安全与兼容**：检查注入/路径穿越/鉴权绕过/敏感信息泄露、存储迁移与回退、未声明的对外接口破坏性变更以及依赖锁文件一致性。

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

**方式三：手动克隆**到项目的 `.agents/skills/` 目录：

```bash
git clone https://github.com/Isaac-ingrid/otto-code-review.git .agents/skills/otto-code-review
```

### 2. 本地验证采集脚本

在任意 Git 仓库运行一条只读命令（macOS/Linux 用 `python3`，Windows 用 `py -3` 或 `python`）：

```bash
python .agents/skills/otto-code-review/scripts/review_helper.py --workspace .
```

**完成判定**：退出码为 `0`，输出识别到的改动范围（`working-tree`、`auto:main...HEAD` 或 `auto:HEAD~1..HEAD`）、各文件改动行号区间，以及探测到的仓库规范与验证资产。

运行内置回归测试：

```bash
python -m unittest discover -s .agents/skills/otto-code-review/tests -v
```

**完成判定**：7 项单元测试全部通过（`OK`）。

## 使用示例

### 对照已确认方案审查当前改动

```text
请用 otto-code-review 对比 main 审查当前工作区改动。
本次方案允许修改的范围是 src/export/** 和 tests/export/*。
默认只读不改代码，按 Reproduced / Uncertain 输出结论。
```

### 大跨度分支或 PR 联动 `ocr` 规则分发

```text
请用 otto-code-review 的 PR/规则分发模式审查当前分支相对 main 的改动。
核对文件覆盖率、对既有 CLI 调用方的行为影响，并确认是否需要同步跑 formal/ 检查。
```

### 定期给审查规范文档瘦身

```text
请运行 otto-code-review 的审查规则瘦身模式检查 AGENTS.md 和 REVIEW.md，
列出已被 linter/测试接管或长期未复发的条目供我确认删除。
```

## 能力边界、数据与隐私

- **默认只读**：除非用户明确要求“review and fix”，绝不修改业务源码、测试断言或规范文档。
- **无需额外密钥，默认纯本地运行**：`review_helper.py` 在本地离线执行，除当前编程 Agent 会话本身外不向外部发送代码；仅当你主动启用可选 `ocr` Native 模式（发送到你自配的模型提供商）或 GitHub PR 模式（通过本地 `gh` CLI）时才会发生外部请求。
- **平台与宿主兼容**：脚本与 7 项单测已在 Windows（Python 3.10+）实机通过，macOS/Linux 代码层面无平台假设、待实机验证；宿主不支持启动只读子 Agent 时，自动降级为当前会话独立只读复核并在报告中标注未隔离上下文。
- **职责边界与配套技能**：只审已写代码与测试，不审未动工方案；脚本会探测仓库已有的 `formal/*.tla` 与 `verify-*` 并在触及高危协议时提示升级，从零设计 Sweep Grid、有界 TLA+ 或隔离实证收据请交由 [otto-formal-verify](https://github.com/Isaac-ingrid/otto-formal-verify)。

<details>
<summary><strong>可选：在项目 AGENTS.md 与 .opencodereview/rule.json 中声明风险边界</strong></summary>

在目标仓库根目录的 `AGENTS.md` 或 `CLAUDE.md` 中添加标题包含 `otto-dev`（同时兼容 `oil-dev` 与 `dev-profile`）的小节，`review_helper.py` 会自动读取并标记告警：

```markdown
## 开发约定（otto-dev）

- 快测：`pnpm test --run`
- 高风险：`src/storage/**`, `src/auth/**`
- 禁改：`vendor/`, `generated/`
- 验证触发：`src/protocol/**`
- 文件上限：500
```

按路径通配符挂载 `ocr` 规则的配置写法见 [references/ocr-integration.md](./references/ocr-integration.md)。

</details>

## 目录结构

| 路径 | 职责 |
| --- | --- |
| [SKILL.md](./SKILL.md) | 主技能指令：风险分档、四步流程与结构化输出契约 |
| [references/review-playbook.md](./references/review-playbook.md) | 五维判定细则、独立只读深审提示词模板与严进常删规则标准 |
| [references/ocr-integration.md](./references/ocr-integration.md) | 按需调用 `ocr` CLI 的 Delegation / Native 模式与 `rule.json` 指南 |
| [scripts/review_helper.py](./scripts/review_helper.py) | 零依赖 Git Diff、方案越界、膨胀、换行翻写与验证资产采集脚本 |
| [tests/test_review_helper.py](./tests/test_review_helper.py) | `review_helper.py` 自动化回归测试套件 |

## 配套技能与许可证

- 配套高风险验证方法论：[otto-formal-verify](https://github.com/Isaac-ingrid/otto-formal-verify)
- 开源协议：[MIT](./LICENSE)
