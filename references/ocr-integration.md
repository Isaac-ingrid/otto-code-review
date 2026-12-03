# 按需联动 `ocr` CLI（Open Code Review）指南

当遇到以下 4 种场景时，`otto-code-review` 可调用本机已安装的 `ocr` CLI 补全 **文件覆盖率清单、路径通配符规则分发、GitHub PR 隔离审查或异构独立模型审查**：

1. 需要审查 **GitHub PR（编号或 URL）**；
2. 改动文件很多（如超过 15 个文件），需要机器强制生成 `reviewable_files / excluded_files` 覆盖率清单；
3. 目标仓库配置了 `.opencodereview/rule.json`（或用户主目录有 `~/.opencodereview/rule.json`）；
4. 用户明确要求使用独立配置的第三方模型跑一轮双盲交叉审查。

> 未安装 `ocr` 时可跳过本指南，直接使用 `review_helper.py` + 只读子 Agent 完成审查；需要安装时运行 `npm i -g @alibaba-group/open-code-review@latest`。

---

## 模式 A：Delegation 模式（默认推荐，复用宿主模型、无需独立 API Key）

适合绝大多数场景，利用 `ocr` 做文件筛选与规则匹配，由当前宿主 Agent（或独立只读子 Agent）审查 Diff。

### 1. 获取待审文件与覆盖率清单

```bash
# 工作区改动（含暂存、未暂存、未跟踪）
ocr delegate preview --format json

# 当前分支对比 main（仅已提交，不含工作区未提交修改）
ocr delegate preview --format json --from main

# 指定分支区间或单次提交
ocr delegate preview --format json --from <base> --to <head>
ocr delegate preview --format json -c <commit_hash>
```

> 若旧版 `ocr` 报 `unknown flag: --format`，去掉 `--format json` 改读纯文本输出，不捏造 JSON 字段。

### 2. 获取按路径分组的审查规则

将上一步输出的 `reviewable_files` 传入：

```bash
ocr delegate rule --format json [--from <ref> [--to <ref>]] [--commit <hash>] <path1> <path2> ...
```

规则按解析优先级生效：`--rule <path>` > `<repo>/.opencodereview/rule.json` > `~/.opencodereview/rule.json` > 内置默认规则。

### 3. 逐文件审阅与强制覆盖率核算

- 以 `(path, status)` 建立待审清单，每个 `reviewable_files` 必须落位为 `reviewed` 或 `skipped`（附具体跳过原因），绝不静默跳过。
- 使用 `git --no-pager diff --no-ext-diff --no-textconv --no-color` 读取 Diff；大 Diff 写到仓库外的临时文件分块阅读并在审完删除。
- 已被排除的 `deleted` 文件在需要核对“移除接口对调用方影响”时，可只读旧版本做上下文，不计入已审文件数。
- 完成后将结果并入 `otto-code-review` 的五维复核、`Reproduced / Uncertain` 分组与 `Behavior & Impact` 报告。

---

## 模式 B：Native 独立模型模式（仅当用户显式要求且已配置 OCR Provider）

用于让独立配置的异构模型执行多轮扫描与行为影响分析：

```bash
# 审查工作区改动（省略 --analysis）
ocr review --audience agent --background "<简要业务背景>"

# 审查分支或提交（默认附带 --analysis --format json）
ocr review --audience agent --background "<简要业务背景>" --from main --analysis --format json
ocr review --audience agent --background "<简要业务背景>" --commit <hash> --analysis --format json
```

执行要点：
- **始终传 `--audience agent`**，避免进度条污染输出；大输出传 `--output <临时文件路径>` 并完整读取，绝不用 `head`/`tail` 截断。
- **不盲目重试失败**：若报 LLM 连接/凭据错误，不要在对话中索要密钥，改问用户是否切换回模式 A（Delegation）或本地运行 `ocr config provider`。
- **所有 Native 评论视为待验证主张（Claim）**：主 Agent 必须回到工作区或精确提交核查，拆分为 `Reproduced` 与 `Uncertain` 两组报告；若含 `analysis`，原样保留其关键表格与 caveats，并区分 `analysis_meta.execution_status` 与 `declared_completion`。

---

## 模式 C：项目自定义 `.opencodereview/rule.json` 示例

仅把高频、按文件路径精准触发的审查红线写入 `.opencodereview/rule.json`（与 `AGENTS.md` 保持单源互补、避免重复）：

```json
{
  "rules": [
    {
      "path": "**/migrations/**/*.sql",
      "rule": "检查向前兼容、锁表风险、可回滚性与存量空值处理",
      "merge_system_rule": true
    },
    {
      "path": "**/protocol/**",
      "rule": "核对消息字段向后兼容、幂等去重键与持久化先于 Ack 的顺序保证",
      "merge_system_rule": true
    }
  ]
}
```

预览某文件命中的规则：`ocr rules check <relative-path>`。
