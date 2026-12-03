---
name: otto-code-review
description: >-
  按风险分级审查已完成的代码改动、分支或 PR：自动采集 Git Diff 与方案范围、高风险、禁改及文件膨胀告警，按需联动 ocr CLI 补全文件覆盖率与路径规则分发，执行五维深度审查与独立只读复核，并在触及状态机或并发/持久化协议时衔接项目实证与形式化验证。完成功能实现、跨文件重构或缺陷修复后准备提交、提 PR、合并前，或用户要求 code review / 查隐患时使用；不用于审尚未动工的方案文档，不用于从零编写形式化模型（交给 otto-formal-verify）。
license: MIT
compatibility: >-
  核心脚本仅依赖 Git 与 Python 3.10+ 标准库（已在 Windows 实机验证，macOS/Linux 静态无平台假设、待实机验证）；
  独立深审优先复用宿主的只读子 Agent 或外部模型能力，无子 Agent 时降级为当前会话独立只读复核并在结论中标注未隔离上下文；
  ocr CLI 为可选增强，仅在审 GitHub PR 或解析 .opencodereview/rule.json 时需要。
metadata:
  version: "1.0.1"
---

# otto-code-review

`SKILL_DIR` 指当前 Skill 的绝对目录；`<python>` 指 Python 3.10+（Windows 常用 `python` 或 `py -3`，macOS/Linux 常用 `python3`）；`REVIEW_HELPER` 是 `<python> "$SKILL_DIR/scripts/review_helper.py"` 的简写。

## 核心规则

- **默认只读，不擅自改代码**：未经用户明确要求（如“review and fix”），只输出审查结论，不修改业务代码、规范文档或测试断言；审完确认 `git status` 未被审查动作污染。
- **按风险分档，不搞一刀切**：样式、文案、低风险小改走**轻量核对**；核心逻辑、并发与异步取消、持久化与迁移、不可逆操作、安全与鉴权、对外契约、打包发布，或脚本标出 `[高风险目录]`、`[禁改目录]`、`[文件膨胀告警]`、`[超出方案允许范围]`、`[触及形式化/验证资产]` 的改动，走**独立干净上下文五维深审**。
- **不漏文件、不报猜测**：大改动必须核对文件覆盖率（`total / reviewed / skipped + 原因`）。独立审查或 `ocr` CLI 抛出的每条问题，主 Agent 必须回读对应源码核实，按 **Reproduced（已确认）** 与 **Uncertain（待确认）** 分组，并标明精确 `file:line`。
- **行为变更独立汇报**：即使不是缺陷，只要改动影响了既有调用方、CLI/API 契约、配置语义或用户工作流，都必须在 **Behavior & Impact** 小节说明前后差异。
- **诚实证据边界**：审查期间亲自跑一次受影响模块的局部快测（秒级），全量重测留到合并门禁；报告中必须如实写明**实际跑了什么、结果如何、哪些层未验证**，禁止用无关绿灯单测替代真实闭环验证，禁止靠静默重试把失败洗绿。
- **规则沉淀坚持单源优先、严进常删**：真正高频（`>= 2–3` 次）且跨模块通用的坑，优先写入项目 `AGENTS.md` / `DESIGN.md` 或固化为静态单测 / 校验脚本；偶发问题绝不入库，误报或已被脚本接管的旧条款果断删除。

## 先选审查档位

| 档位 | 适用场景 | 执行路径 | 默认停止点 |
| --- | --- | --- | --- |
| **轻量审查** | 纯样式、排版、文案、低风险小功能或辅助脚本（无高风险/禁改/膨胀/协议告警） | `REVIEW_HELPER` 采集范围 → 核对基建复用、多语言配对、行为影响与局部快测 | 输出简明结论与 `PASS / NEEDS_CHANGES` |
| **独立深审** | 核心逻辑、跨模块改动、高风险类别，或命中高风险/禁改/文件膨胀/越界/验证资产告警 | `REVIEW_HELPER` 采集范围 → 全新只读子 Agent（或外部异构模型）五维深审 → 主 Agent 回读复核 → 按需衔接项目实证/形式化检查 | 输出分级结论、覆盖率、行为影响与证据边界 |
| **PR / 规则分发增强** | 审 GitHub PR、超大跨度分支，仓库有 `.opencodereview/rule.json`，或用户要求跑 `ocr` | 按 [references/ocr-integration.md](references/ocr-integration.md) 联动 `ocr` CLI 拉取覆盖率与路径规则 → 并入上述复核流程 | 输出 `Reproduced / Uncertain` 分组报告 |
| **审查规则瘦身** | 定期清理 `AGENTS.md`、`REVIEW.md` 或 `.opencodereview/rule.json` | 对照近期真实缺陷频率与自动化覆盖情况，提议删除伪问题或窄规则 | 经用户确认后完成精简 |

## 工作流

### 1. 采集真实改动与项目上下文

先运行零依赖采集脚本（支持工作区、暂存区、`--base` 分支对比；工作区干净时自动回退到当前分支领先 `main/master` 或 `HEAD~1..HEAD`）：

```text
# 默认审查当前工作区改动（干净时自动回退已提交范围）
REVIEW_HELPER --workspace "<项目路径>"

# 对比基准分支（含分支提交与工作区未提交修改）
REVIEW_HELPER --workspace "<项目路径>" --base main

# 有已确认方案时传入允许路径，自动标出越界改动
REVIEW_HELPER --workspace "<项目路径>" --base main --allow "src/feature/**" --allow "tests/feature/*"
```

逐项检查脚本输出：
- 提示“已自动改为审查已提交范围”时，先确认是否符合用户意图。
- 标出 `[疑似换行符整文件翻写]`（常见于 Windows `core.autocrlf` 差异）时，先用 `git diff -w` 核对真实内容差异，避免误把换行翻写当业务改动。
- 标出 `[已删除]` 文件时，搜索仓库确认是否存在残留引用。
- 读取脚本列出的仓库规范文件（`AGENTS.md` / `CLAUDE.md` / `DESIGN.md` / `REVIEW.md`），并以项目约定为准绳。
- 若脚本探测到 `.opencodereview/rule.json` 或需要审 GitHub PR，按 [references/ocr-integration.md](references/ocr-integration.md) 联动 `ocr` CLI。

### 2. 方案符合度核对（有已确认方案时）

1. **范围**：逐个核对 `[超出方案允许范围]` 文件，区分必要联动与顺手发散；无合理依据的发散列为 `Must Fix`。
2. **禁改与本期不做**：触及 `[禁改目录]` 或方案明确排除的模块，无明确授权即列为 `Must Fix`。
3. **必须复用**：方案点名要复用的组件或模块是否真的落地。

### 3. 执行五维审查与独立复核

阅读 [references/review-playbook.md](references/review-playbook.md) 中的五维判定细则与独立深审提示词。

- **高风险改动优先隔离上下文**：宿主支持启动独立只读子 Agent（或已配置外部异构模型审查入口）时，开启全新只读上下文执行五维审阅，避免顺着写代码时的惯性自圆其说；若当前宿主不支持子 Agent，则在当前会话先停止修改动作、按五维清单做独立只读复核，并在报告的未验证边界中明确标注“未隔离审查上下文”。
- **审查缺陷修复时**：额外核对修复点是否在坏数据/错误状态的产生源头，而不是在下游报错处掩盖症状。
- **五维核查重点**：
  1. **业务闭环、打包一致性与测试真假**：主流程与边界闭环、脱离开发目录的打包与跨平台兼容、过程不变量、拦截纯 mock 自证 / 脆性文案断言 / 长 `sleep` / 弹窗或污染用户环境的坏测试。
  2. **基建复用与防文件膨胀**：是否复用仓库公共组件/共享模块；结合 `[文件膨胀告警]` 拦截把独立新职责塞进巨文件的改动。
  3. **冗余与高维护算法**：死代码、重复防御、把常规逻辑绕成晦涩状态机的自研算法。
  4. **运行期缺陷与遗漏**：空值/越界崩溃、并发竞态与异步取消残留、空 `catch` 静默吞错、请求路径阻塞 I/O、多语言文案漏改一边、删除后残留引用。
  5. **安全与兼容**：注入/路径穿越/XSS、鉴权缺失或绕过、密钥/敏感信息泄露、存储迁移与回退、未声明的对外接口破坏性变更、依赖与锁文件一致性。

**主 Agent 逐条回读核实**：对独立深审或 `ocr` 返回的每条问题，回读源码验证触发路径，确认成立才进入 `Reproduced`，证据不足或需业务拍板的归入 `Uncertain`，已证伪的静默剔除。

### 4. 验证升级核查（实证与形式化联动）

查看 `REVIEW_HELPER` 探测到的项目验证资产（`.agents/skills/verify-*`、`formal/*.tla`、测试脚本）以及改动的实际行为影响：

1. **命中项目已有验证闭环**：若改动触及项目本地 `verify-*` 技能、决策空间穷举单测或 `formal/` 形式化模型覆盖的源码路径，要求同步运行对应验证命令（含 TLA+ 正/负向对照），不得只看静态代码就给 `PASS`。
2. **未建验证基建但属高危协议/决策**：若改动引入或修改了高风险的**多维状态决策矩阵**，或**持久化顺序、Ack/重试/幂等、崩溃重连、队列防毒丸**等并发协议，且当前单测无法覆盖关键交错或组合边界，在报告中标出验证缺口，并建议后续使用 `otto-formal-verify` 补齐（Sweep Grid 或 Bounded TLA+）。
3. **局部快测核实**：亲自跑一次改动关联的秒级局部快测；区分真实代码失败与已知平台环境限制（如 Windows 符号链接/临时目录清理权限差异），切勿把环境噪音和真实缺陷混为一谈。

### 5. 输出结构化审查报告

审查报告固定包含以下 5 块（无内容的项简明说明“无”）：

1. **结论与覆盖率**：`PASS` 或 `NEEDS_CHANGES`；审查档位；`total_files` / `reviewed_files` / `skipped_files`（含跳过原因）。
2. **Reproduced（已确认问题）**：分 **Must Fix（阻塞）** 与 **Should Fix（重要改进）**，每条附 `file:line`、触发路径、复核方式（源码实证 / 运行复现）与实际影响。
3. **Uncertain（待确认项）**：说明检查了什么、为何无法定论、需要什么测试或决策来收口。
4. **Behavior & Impact（行为与调用方影响）**：列出对既有调用方、CLI/API、配置或用户工作流的前后变化（无实质行为变化时省略）。
5. **Evidence & Unverified（实测证据与未验证边界）**：列出本次实际运行的命令、结果与证据路径，以及明确尚未验证的层级（如未跑全量重测、未做生产部署验收）。

如果用户仅要求审查，到此停止并询问是否需要修复；只有用户明确授权修复后，才按 `Must Fix` 逐项修改并仅复审改动点及关联快测。

## 资源导航

- [references/review-playbook.md](references/review-playbook.md)：五维审查判定细则、独立只读深审提示词模板、规则严进常删标准。
- [references/ocr-integration.md](references/ocr-integration.md)：按需联动 `ocr` CLI（delegate 模式、native 模式、GitHub PR 模式与 `.opencodereview/rule.json`）的操作指南。
- [scripts/review_helper.py](scripts/review_helper.py)：零第三方依赖 Git 改动、方案范围、高风险/禁改/膨胀、换行翻写与验证资产采集脚本。
- [tests/test_review_helper.py](tests/test_review_helper.py)：`review_helper.py` 回归测试，修改脚本时运行。
