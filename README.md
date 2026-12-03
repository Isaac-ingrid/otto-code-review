<p align="right">
  <strong>English</strong> | <a href="./README.zh-CN.md">简体中文</a> | <a href="./SKILL.md">SKILL.md</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/readme/en/hero-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="./assets/readme/en/hero-light.svg">
    <img src="./assets/readme/en/hero-light.svg" width="100%" alt="otto-code-review hero showing review_helper.py scope alerts, risk tiering, and source-verified verdict output">
  </picture>
</p>

**`otto-code-review` is a risk-tiered code review skill for AI coding agents.** A zero-dependency Python helper inspects your Git diff first—flagging out-of-scope files, high-risk directories, file bloat, CRLF line-ending flips, and local verification assets—before routing to either a quick check or an isolated read-only five-axis review where every finding is re-verified against source.

<p align="center">
  <a href="#why-it-exists">Why It Exists</a> |
  <a href="#workflow">Workflow</a> |
  <a href="#quick-start">Quick Start</a> |
  <a href="#examples">Examples</a> |
  <a href="#boundaries-privacy--data">Boundaries &amp; Data</a> |
  <a href="#repository-layout">Layout</a>
</p>

## Why It Exists

Asking an AI coding agent to "review my diff" typically fails in two predictable ways: small copy edits get bogged down in heavy review ceremonies, while multi-module changes receive shallow style nits that miss silent error swallowing, mock-only tests, plan scope drift, or skipped files.

`otto-code-review` separates deterministic collection from judgment:

- **Risk-tiered execution:** UI copy and low-risk tweaks run a quick check; concurrency, persistence, auth, public contracts, and flagged directories run in a fresh read-only subagent or separate model so the reviewer cannot rationalize its own edits.
- **Deterministic pre-flight checks:** `scripts/review_helper.py` uses Python 3.10+ stdlib only to report exact hunk ranges, renamed/deleted paths, `--allow` plan drift, oversized file growth, whole-file CRLF flips, and repo verification assets (`verify-*` skills, `formal/*.tla`, `.opencodereview/rule.json`).
- **Source-verified findings only:** Claims from subagents or optional `ocr` runs are re-read by the host agent and split into **Reproduced** (confirmed with `file:line` and evidence) and **Uncertain** (explicitly stating what remains unproven).
- **Mandatory coverage and impact:** Large diffs report `total / reviewed / skipped` counts with explicit skip reasons, plus a dedicated **Behavior & Impact** section for intentional caller or CLI changes.
- **Honest verification boundaries:** Every report lists the exact local quick tests executed and explicitly names unverified layers instead of treating unrelated green tests as full acceptance.

### Sample Pre-Flight Output

Running `scripts/review_helper.py` on a repository produces a compact, machine- and agent-readable inventory before any LLM reviews a line of code:

```text
# 待审改动清单（范围：main..working-tree）
- 共 4 个文件，+142 / -19 行
- 仓库规范文件：`AGENTS.md` (58 行)
- 探测到项目审查/验证资产：OCR 规则 `.opencodereview/rule.json`；TLA+ 模型 `formal/Protocol.tla`；验证 CI `.github/workflows/formal-check.yml`
- [高风险目录] 1 个文件，按独立深审处理：`src/storage/ledger.ts`
- [文件膨胀告警] 1 个代码文件超上限（500 行）：`src/worker.ts` (548 行, 净增 +52)
- [触及形式化/验证资产] 1 个文件，按独立深审并同步核验双层测试：`formal/Protocol.tla`
```

## Workflow

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/readme/en/pipeline-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="./assets/readme/en/pipeline-light.svg">
    <img src="./assets/readme/en/pipeline-light.svg" width="100%" alt="Four-stage otto-code-review pipeline: collect scope, grade risk, verify claims against source, and escalate verification">
  </picture>
</p>

### Review Tiers

| Tier | Trigger Condition | Execution Path |
| --- | --- | --- |
| **Light Check** | Copy, styling, or low-risk edits with zero high-risk, bloat, or protocol alerts | `review_helper.py` -> verify reuse, i18n pairing, behavior impact, and local quick test |
| **Isolated Deep Review** | Core logic, concurrency, storage, auth, public contracts, or any script alert | `review_helper.py` -> clean read-only subagent 5-axis audit -> host line-by-line re-read -> verification escalation |
| **PR / Rule Dispatch (`ocr`)** | GitHub PR URL/number, large multi-file branches, or repos with `.opencodereview/rule.json` | Optional `ocr` CLI bridge (`references/ocr-integration.md`) merged into the same verification and reporting rules |
| **Rule Pruning** | Periodic hygiene on `AGENTS.md`, `REVIEW.md`, or `.opencodereview/rule.json` | Propose removing stale, noisy, or script-covered rules under strict add / frequent prune criteria |

### Five Audit Dimensions

1. **End-to-end closure, packaging, and real tests** — checks post-build self-containment, cross-platform behavior (Windows/POSIX paths, line endings, locks), process invariants, and blocks mock-only tests, long `sleep`s, or tests that mutate real user state.
2. **Reuse and file-bloat control** — flags reimplemented shared utilities and blocks stuffing new independent responsibilities into already oversized files.
3. **Dead code and maintainability** — trims unreachable branches, redundant type guards, and over-engineered state machines.
4. **Runtime defects** — catches null/bounds crashes, async cancellation leaks, silent empty `catch` blocks, blocking I/O on request paths, missing i18n pairs, and dangling references to deleted files.
5. **Security and compatibility** — inspects injection, path traversal, auth bypass, secret leaks, storage migrations, undeclared breaking API/CLI changes, and lockfile consistency.

## Quick Start

**Requirements:** Git and Python 3.10+ (standard library only; no `pip install`). **No extra configuration or API keys are required.** Optional `ocr` CLI (`npm i -g @alibaba-group/open-code-review@latest`) is only needed for GitHub PR mode or `.opencodereview/rule.json` dispatch.

### 1. Install the skill

**Option A — Ask your agent (easiest):**

```text
Please install this skill: https://github.com/Isaac-ingrid/otto-code-review
```

**Option B — Install via CLI** (optional installer; requires Node.js only for `npx`, not for running this skill):

```bash
npx skills add Isaac-ingrid/otto-code-review
```

**Option C — Manual clone** into your repository's `.agents/skills/` directory:

```bash
git clone https://github.com/Isaac-ingrid/otto-code-review.git .agents/skills/otto-code-review
```

### 2. Verify the helper script locally

Run one read-only command against any Git repository (use `python3` on macOS/Linux, or `py -3` / `python` on Windows):

```bash
python .agents/skills/otto-code-review/scripts/review_helper.py --workspace .
```

**Done when:** the script exits with code `0`, prints the resolved diff scope (`working-tree`, `auto:main...HEAD`, or `auto:HEAD~1..HEAD`), lists changed files with line hunk ranges, and reports any detected repo rule files or verification assets.

To run the bundled regression suite:

```bash
python -m unittest discover -s .agents/skills/otto-code-review/tests -v
```

**Done when:** all 7 tests pass (`OK`).

## Examples

### Review working-tree changes against a plan

```text
Use otto-code-review to review my current changes against main.
Allowed scope from our plan: src/export/** and tests/export/*.
Do not edit files; report Reproduced vs Uncertain findings.
```

### Cross-check a large branch with optional `ocr` rules

```text
Use otto-code-review in PR/rule-dispatch mode on my feature branch against main.
Verify file coverage, check behavior changes for existing CLI callers, and confirm whether formal/ checks need to run.
```

### Prune stale review rules

```text
Run otto-code-review in rule-pruning mode on AGENTS.md and REVIEW.md.
List any rules that are already enforced by linters/tests or never recurred.
```

## Boundaries, Privacy & Data

- **Read-only by default:** Never modifies source files, tests, or docs unless you explicitly ask to fix confirmed findings.
- **No extra credentials & local-first data boundary:** Default runs execute `review_helper.py` locally with zero network calls and send no code outside your active coding-agent session. External network requests happen only if you explicitly invoke optional `ocr` Native mode (sends diffs to your own configured LLM provider) or GitHub PR mode (`gh` CLI).
- **Platform & host compatibility:** `review_helper.py` and its 7 regression tests are verified on Windows (Python 3.10+); macOS and Linux have no platform-specific assumptions in code and are pending live hardware verification. Hosts that do not support spawning read-only subagents degrade to an explicit read-only review pass in the current session and label context as unisolated.
- **Scope & companion skill:** Evaluates written diffs and tests, not unstarted specs; detects `formal/*.tla` and `verify-*` assets and escalates when high-risk protocols lack proof—use [otto-formal-verify](https://github.com/Isaac-ingrid/otto-formal-verify) to design Sweep Grids, Bounded TLA+ models, or isolated verification harnesses.

<details>
<summary><strong>Optional project conventions in AGENTS.md &amp; .opencodereview/rule.json</strong></summary>

Add a section whose heading contains `otto-dev` (also compatible with `oil-dev` or `dev-profile`) in your repo's `AGENTS.md` or `CLAUDE.md` so `review_helper.py` flags risk boundaries automatically:

```markdown
## Dev Conventions (otto-dev)

- quick-test: `pnpm test --run`
- high-risk: `src/storage/**`, `src/auth/**`
- do-not-edit: `vendor/`, `generated/`
- formal-watch: `src/protocol/**`
- file-limit: 500
```

For path-scoped `ocr` rules, place `.opencodereview/rule.json` at the repo root (see [references/ocr-integration.md](./references/ocr-integration.md)).

</details>

## Repository Layout

| Path | Role |
| --- | --- |
| [SKILL.md](./SKILL.md) | Primary agent instructions: risk tiering, workflow, output contract |
| [references/review-playbook.md](./references/review-playbook.md) | Five-dimension rubric, isolated subagent prompt, strict rule-pruning criteria |
| [references/ocr-integration.md](./references/ocr-integration.md) | Optional `ocr` CLI delegation, native mode, and `rule.json` guide |
| [scripts/review_helper.py](./scripts/review_helper.py) | Zero-dependency Git diff, scope, bloat, CRLF-flip, and verification-asset collector |
| [tests/test_review_helper.py](./tests/test_review_helper.py) | Automated regression tests for `review_helper.py` |

## Companion Skill & License

- Companion verification methodology: [otto-formal-verify](https://github.com/Isaac-ingrid/otto-formal-verify)
- License: [MIT](./LICENSE)
