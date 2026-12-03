from __future__ import annotations

import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "review_helper.py"
SPEC = importlib.util.spec_from_file_location("otto_review_helper", SCRIPT_PATH)
assert SPEC and SPEC.loader
review_helper = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review_helper)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
    )


def _init_repo(root: Path) -> None:
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.email", "dev@example.com")
    _git(root, "config", "user.name", "Dev")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "config", "core.autocrlf", "false")


class ReviewHelperTest(unittest.TestCase):
    def test_collects_working_tree_and_clean_branch_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_repo(root)

            (root / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")
            (root / "src").mkdir()
            (root / "src" / "feature.ts").write_text("export const a = 1;\n", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-m", "init")

            _git(root, "checkout", "-b", "feat/demo")
            (root / "src" / "feature.ts").write_text("export const a = 2;\n", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-m", "feat commit")

            clean_report = review_helper.collect_review_context(root)
            self.assertEqual(clean_report["status"], "OK")
            self.assertEqual(clean_report["scope"], "auto:main...HEAD")
            self.assertTrue(clean_report["auto_fallback"])
            self.assertEqual(clean_report["summary"]["changed_files"], 1)

            (root / "src" / "extra.ts").write_text("export const b = 3;\n", encoding="utf-8")
            base_report = review_helper.collect_review_context(root, base="main")
            self.assertEqual(base_report["scope"], "main..working-tree")
            self.assertFalse(base_report["auto_fallback"])
            paths = {f["path"] for f in base_report["files"]}
            self.assertEqual(paths, {"src/feature.ts", "src/extra.ts"})

    def test_non_ascii_deleted_renamed_and_spaced_paths_are_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_repo(root)
            _git(root, "config", "diff.noprefix", "true")
            (root / "a.py").write_text("a\n", encoding="utf-8")
            (root / "b.py").write_text("b\n", encoding="utf-8")
            (root / "说明.md").write_text("旧\n", encoding="utf-8")
            (root / "with space.py").write_text("x\n", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-m", "one")

            with (root / "说明.md").open("a", encoding="utf-8") as fh:
                fh.write("新增一行\n")
            with (root / "with space.py").open("a", encoding="utf-8") as fh:
                fh.write("y\n")
            _git(root, "rm", "-q", "a.py")
            _git(root, "mv", "b.py", "renamed.py")
            (root / "新文件.py").write_text("x = 1\n", encoding="utf-8")

            report = review_helper.collect_review_context(root)
            self.assertEqual(report["scope"], "working-tree")
            by_path = {f["path"]: f for f in report["files"]}
            self.assertEqual(
                set(by_path),
                {"a.py", "renamed.py", "说明.md", "with space.py", "新文件.py"},
            )
            self.assertEqual(by_path["a.py"]["status"], "deleted")
            self.assertEqual(by_path["renamed.py"]["status"], "renamed")
            self.assertEqual(by_path["renamed.py"]["old_path"], "b.py")
            self.assertEqual(by_path["新文件.py"]["status"], "untracked")

    def test_allow_patterns_and_dev_profile_otto_and_oil_markers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_repo(root)
            (root / "AGENTS.md").write_text(
                "# Rules\n\n"
                "```markdown\n## 示例（otto-dev）\n- 高风险：`src/ui/**`\n```\n\n"
                "## 开发约定（otto-dev）\n\n"
                "- **快测**：`pytest tests/{target} -q`\n"
                "- 高风险：`src/storage/**`\n"
                "- 禁改: vendor/, generated/\n"
                "- 验证触发：`src/protocol/**`\n"
                "- 文件上限：100\n",
                encoding="utf-8",
            )
            for rel in ("src/storage/db.py", "src/protocol/ack.py", "vendor/lib.py", "src/other.py"):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text("1\n", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-m", "init")

            for rel in ("src/storage/db.py", "src/protocol/ack.py", "vendor/lib.py", "src/other.py"):
                (root / rel).write_text("2\n", encoding="utf-8")

            report = review_helper.collect_review_context(
                root, allowed=["src/storage/**", "src/protocol/**"]
            )
            self.assertEqual(report["dev_profile"]["quick_test"], ["pytest tests/{target} -q"])
            self.assertEqual(report["high_risk_files"], ["src/storage/db.py"])
            self.assertEqual(report["do_not_edit_files"], ["vendor/lib.py"])
            self.assertIn("src/protocol/ack.py", report["verification_touched_files"])
            self.assertEqual(sorted(report["out_of_scope_files"]), ["src/other.py", "vendor/lib.py"])
            self.assertEqual(report["file_line_limit"], 100)

    def test_discovers_generic_verification_assets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_repo(root)
            (root / ".opencodereview").mkdir()
            (root / ".opencodereview" / "rule.json").write_text('{"rules":[]}\n', encoding="utf-8")
            (root / ".agents" / "skills" / "verify-payments").mkdir(parents=True)
            (root / ".agents" / "skills" / "verify-payments" / "SKILL.md").write_text("---\nname: verify-payments\n---\n", encoding="utf-8")
            (root / "formal").mkdir()
            (root / "formal" / "Queue.tla").write_text("---- MODULE Queue ----\n====\n", encoding="utf-8")
            (root / ".github" / "workflows").mkdir(parents=True)
            (root / ".github" / "workflows" / "formal-check.yml").write_text("name: formal\n", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-m", "init")

            (root / "formal" / "Queue.tla").write_text("---- MODULE Queue ----\n\\* edit\n====\n", encoding="utf-8")
            report = review_helper.collect_review_context(root)
            va = report["verification_assets"]
            self.assertEqual(va["ocr_rule_file"], ".opencodereview/rule.json")
            self.assertEqual(va["verification_skills"], [".agents/skills/verify-payments/SKILL.md"])
            self.assertEqual(va["formal_models"], ["formal/Queue.tla"])
            self.assertEqual(va["verification_workflows"], [".github/workflows/formal-check.yml"])
            self.assertEqual(report["verification_touched_files"], ["formal/Queue.tla"])

    def test_detects_whole_file_crlf_line_ending_flip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_repo(root)
            body_lf = "\n".join(f"line_{i} = {i}" for i in range(40)) + "\n"
            (root / "sample.py").write_bytes(body_lf.encode("utf-8"))
            _git(root, "add", ".")
            _git(root, "commit", "-m", "init")

            # Flip entire file from LF to CRLF with only 1 real edit
            lines = body_lf.splitlines()
            lines[5] = "line_5 = 500"
            body_crlf = "\r\n".join(lines) + "\r\n"
            (root / "sample.py").write_bytes(body_crlf.encode("utf-8"))

            report = review_helper.collect_review_context(root)
            flips = report["line_ending_flip_files"]
            self.assertEqual(len(flips), 1)
            self.assertEqual(flips[0]["path"], "sample.py")
            self.assertEqual(flips[0]["raw_added"], 40)
            self.assertEqual(flips[0]["non_whitespace_added"], 1)

    def test_file_growth_alert_flags_oversized_new_and_growing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_repo(root)
            (root / "big.py").write_text("\n".join(f"x{i} = {i}" for i in range(510)) + "\n", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-m", "init")

            with (root / "big.py").open("a", encoding="utf-8") as fh:
                fh.write("\n".join(f"y{i} = {i}" for i in range(40)) + "\n")
            (root / "huge_new.py").write_text("\n".join(f"z{i} = {i}" for i in range(420)) + "\n", encoding="utf-8")

            report = review_helper.collect_review_context(root)
            by_path = {item["path"]: item for item in report["oversized_growth_files"]}
            self.assertEqual(set(by_path), {"big.py", "huge_new.py"})
            self.assertEqual(by_path["big.py"]["reason"], "existing_file_growing")
            self.assertEqual(by_path["huge_new.py"]["reason"], "new_file_over_limit")

    def test_missing_git_binary_returns_clear_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(review_helper.shutil, "which", return_value=None):
                report = review_helper.collect_review_context(Path(tmp))
            self.assertEqual(report["status"], "ERROR")
            self.assertIn("未检测到 git 命令", report["error"])


if __name__ == "__main__":
    unittest.main()
