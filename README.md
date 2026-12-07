<p align="right">
  <strong>English</strong> | <a href="./README.zh-CN.md">简体中文</a> | <a href="./SKILL.md">SKILL.md</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/readme/en/hero-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="./assets/readme/en/hero-light.svg">
    <img src="./assets/readme/en/hero-light.svg" width="100%" alt="otto-code-review hero showing deterministic pre-flight diff checks, a verified redline Must Fix defect, and read-only coverage metrics">
  </picture>
</p>

**`otto-code-review` is a risk-tiered code review skill for AI coding agents.** A zero-dependency Python helper inspects Git diffs for scope drift, bloat, CRLF flips, and local verification assets first, then routes work to a light check or an isolated five-axis review where every finding is re-read against source.

<p align="center">
  <a href="#why-it-exists">Why It Exists</a> |
  <a href="#workflow">Workflow</a> |
  <a href="#quick-start">Quick Start</a> |
  <a href="#examples">Examples</a> |
  <a href="#boundaries-privacy--data">Boundaries &amp; Data</a> |
  <a href="#repository-layout">Layout</a>
</p>

## Why It Exists

Asking an agent to "review my changes" usually breaks at both ends: tiny copy edits trigger slow multi-pass ceremonies, while multi-module diffs get superficial naming nits that miss silent error swallowing, mock-only tests, out-of-scope edits, or skipped files.

<table width="100%">
  <tr>
    <td width="50%" valign="top">
      <strong>1. Deterministic Pre-Flight Helper</strong><br>
      <code>scripts/review_helper.py</code> (Python 3.10+ stdlib only) reports exact hunks, renames/deletes, <code>--allow</code> scope drift, streaming full-file bloat, CRLF flips, trusted <code>otto-dev</code> Profile v1 rules, and repo verification assets.
    </td>
    <td width="50%" valign="top">
      <strong>2. Risk-Tiered Isolation</strong><br>
      Copy and low-risk edits take a light check; concurrency, storage, auth, contracts, and flagged paths run in a fresh read-only subagent or separate model.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>3. Source-Verified Claims Only</strong><br>
      The host agent re-reads every subagent or <code>ocr</code> claim against source, splitting findings into <strong>Reproduced</strong> (with <code>file:line</code>) and <strong>Uncertain</strong>.
    </td>
    <td width="50%" valign="top">
      <strong>4. Mandatory Coverage &amp; Impact</strong><br>
      Reports <code>total / reviewed / skipped</code> counts, caller-facing <strong>Behavior &amp; Impact</strong> changes, exact quick tests run, and explicit unverified layers.
    </td>
  </tr>
</table>

### Concrete Review Upgrade

| Typical AI Diff Review | With `otto-code-review` |
| --- | --- |
| *"Looks clean overall. Consider renaming `tmp` to `result` for readability."* | **`MUST FIX` `src/store.ts:142` (Reproduced)** — empty `catch` swallows write error before `ack()` fires; confirmed in source and local contract test. |
| Silently reviews 8 of 14 changed files in a large PR without noting omissions. | Prints **`14 / 14 reviewed · 0 skipped`** and flags `src/worker.ts` (`640 lines, +88`) plus `docs/api.md` whole-file CRLF flip. |
| Runs heavy multi-agent review on a 2-line typo fix, or skips `formal/` checks on a protocol edit. | Routes typos to **Light Check**; detects `formal/*.tla` / `verify-*` assets and requires paired regression + model verification. |

### Sample Pre-Flight Output

Before any model reviews a line of code, `scripts/review_helper.py` emits a compact scope and risk summary:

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
    <img src="./assets/readme/en/pipeline-light.svg" width="100%" alt="Three-stage otto-code-review workflow: Stage 1 runs review_helper.py pre-flight checks; Stage 2 grades risk for light or isolated 5-axis deep review; Stage 3 steps forward as the host proof gate to re-read findings and escalate verification">
  </picture>
</p>

| Tier | Trigger Condition | Execution Path |
| --- | --- | --- |
| **Light Check** | Styling, copy, or small low-risk edits with zero script alerts | `review_helper.py` -> check reuse, i18n pairing, behavior impact, and local quick test |
| **Isolated Deep Review** | Core logic, concurrency, storage, auth, public contracts, or any risk/bloat/asset alert | `review_helper.py` -> fresh read-only subagent 5-axis audit -> host line-by-line re-read -> verification escalation |
| **PR / Rule Dispatch (`ocr`)** | GitHub PR URL/number, large branches, or repos with `.opencodereview/rule.json` | Optional `ocr` CLI bridge ([references/ocr-integration.md](./references/ocr-integration.md)) merged into the same proof gate |
| **Rule Pruning** | Periodic hygiene on `AGENTS.md`, `REVIEW.md`, or `.opencodereview/rule.json` | Propose deleting stale, noisy, or linter-covered rules (strict add, frequent prune) |

> [!IMPORTANT]
> **Read-only by default.** `otto-code-review` never modifies source files, tests, or docs unless you explicitly authorize fixes (for example, "review and fix"). Every reported `Must Fix` must be re-read against real source by the host agent.

<details>
<summary><strong>Five Audit Dimensions (deep-review rubric)</strong></summary>

1. **Closure, packaging & real tests** — post-build self-containment, Windows/POSIX path & lock safety, process invariants; blocks mock-only tests, fixed long `sleep`s, and tests that touch real user state.
2. **Reuse & file-bloat control** — flags reimplemented shared utilities and blocks adding independent responsibilities into already oversized files.
3. **Dead code & maintainability** — trims unreachable branches, redundant type guards, and over-engineered state machines.
4. **Runtime defects** — catches null/bounds crashes, async cancellation leaks, empty `catch` blocks, blocking I/O on request paths, missing i18n pairs, and dangling references to deleted files.
5. **Security & compatibility** — inspects injection, path traversal, auth bypass, secret leaks, storage migrations, undeclared breaking API/CLI changes, and lockfile drift.

</details>

## Quick Start

**Requirements:** Git and Python 3.10+ (standard library only; no `pip install`). **No extra configuration or API keys are required.** Optional `ocr` CLI (`npm i -g @alibaba-group/open-code-review@latest`) is only needed for GitHub PR mode or `.opencodereview/rule.json` rule dispatch.

### 1. Install the skill

**Option A — Ask your agent (easiest):**

```text
Please install this skill: https://github.com/Isaac-ingrid/otto-code-review
```

**Option B — Install via CLI** (optional installer; `npx` requires Node.js, the skill itself does not):

```bash
npx skills add Isaac-ingrid/otto-code-review
```

**Option C — Manual clone** into `.agents/skills/`:

```bash
git clone https://github.com/Isaac-ingrid/otto-code-review.git .agents/skills/otto-code-review
```

### 2. Verify locally (safe, read-only)

Run the helper against any Git repository (use `python3` on macOS/Linux, `py -3` or `python` on Windows):

```bash
python .agents/skills/otto-code-review/scripts/review_helper.py --workspace .
```

**Done when:** exits `0`, prints the resolved diff scope (`working-tree`, `auto:main...HEAD`, or `auto:HEAD~1..HEAD`), lists changed files with hunk ranges, and reports detected rule files or verification assets.

Run the bundled regression suite:

```bash
python -m unittest discover -s .agents/skills/otto-code-review/tests -v
```

**Done when:** all regression tests pass (`OK`), covering shared `otto-dev` Profile v1 fixtures, trusted baseline overflow handling, streaming full-file line counts, and option-safe `--base` validation.

> [!TIP]
> Add a `## Dev Conventions (otto-dev)` section in your repo's `AGENTS.md` (expand the optional block below) so `review_helper.py` flags your high-risk, do-not-edit, and formal-watch paths automatically.

## Examples

- **Review working tree against a plan:** `Use otto-code-review against main. Allowed scope: src/export/** and tests/export/*. Keep read-only and group findings into Reproduced vs Uncertain.`
- **Cross-check a large branch with `ocr`:** `Use otto-code-review in PR/rule-dispatch mode against main. Verify file coverage, caller behavior impact, and whether formal/ checks need to run.`
- **Prune noisy review rules:** `Run otto-code-review in rule-pruning mode on AGENTS.md and REVIEW.md; list rules already enforced by linters/tests or never triggered again.`

<details>
<summary><strong>Optional: declare risk boundaries in AGENTS.md &amp; .opencodereview/rule.json</strong></summary>

Add a heading containing `otto-dev` (also compatible with `oil-dev` or `dev-profile`) in `AGENTS.md` or `CLAUDE.md`:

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

## Boundaries, Privacy & Data

- **Read-only by default:** Never modifies code, tests, or docs unless you explicitly request fixes.
- **No extra credentials & local-first data:** `review_helper.py` runs offline locally and sends zero code outside your active coding-agent session. External network calls happen only if you explicitly invoke optional `ocr` Native mode (sends diffs to your own configured LLM provider) or GitHub PR mode (`gh` CLI).
- **Fail-closed input & profile guards:** Rejects option-like `--base` arguments and resolves range endpoints to commit OIDs before invoking `git diff`, checks Git blob metadata size before bounded `otto-dev` profile reads, and marks oversized or unreadable trusted profiles `trusted_base_ref_incomplete` without falling back to the working tree.
- **Platform & host compatibility:** `review_helper.py` and the full regression suite are verified on Windows (Python 3.10+); macOS and Linux have no platform-specific assumptions in code and are pending live hardware verification. Hosts without subagents degrade to an explicit read-only pass in the current session and label context as unisolated.
- **Scope & companion skill:** Evaluates written diffs and tests, not unstarted specs; detects `formal/*.tla` and `verify-*` assets and escalates gaps—use [otto-formal-verify](https://github.com/Isaac-ingrid/otto-formal-verify) to design Sweep Grids, Bounded TLA+ models, or isolated verification harnesses.

## Repository Layout

```text
otto-code-review/
├── SKILL.md                         # Risk-tiered workflow, verification gate & output contract
├── README.md                        # English homepage
├── README.zh-CN.md                  # Chinese homepage
├── LICENSE                          # MIT License
├── assets/readme/                   # Adaptive Light/Dark pure SVGs (en & zh-CN)
├── references/
│   ├── review-playbook.md           # Five-axis rubric, isolated subagent prompt & rule pruning
│   └── ocr-integration.md           # Optional ocr CLI delegation, native & rule.json guide
├── scripts/
│   └── review_helper.py             # Zero-dep Git diff, scope, bloat, CRLF & asset collector
└── tests/
    ├── fixtures/
    │   └── profile-fixtures.json    # Shared otto-dev Profile v1 behavioral fixtures
    └── test_review_helper.py        # Automated regression tests
```

## License

Released under the [MIT License](./LICENSE). Companion verification skill: [otto-formal-verify](https://github.com/Isaac-ingrid/otto-formal-verify).
