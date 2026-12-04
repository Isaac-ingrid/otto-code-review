from __future__ import annotations

import importlib.util
import json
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

    def test_shared_profile_fixtures_and_diagnostics(self) -> None:
        fixtures_path = Path(__file__).resolve().parent / "fixtures" / "profile-fixtures.json"
        fixtures = json.loads(fixtures_path.read_text(encoding="utf-8"))

        for case in fixtures["parse_cases"]:
            with self.subTest(parse_case=case["id"]):
                prof, meta = review_helper._parse_dev_profile_detailed(case["text"], case["source"])
                self.assertEqual(prof, case["expected_profile"])
                for prefix in case["expected_diagnostic_prefixes"]:
                    self.assertTrue(
                        any(d.startswith(prefix) for d in meta["diagnostics"]),
                        f"missing diagnostic {prefix!r} in {meta['diagnostics']}",
                    )
                if not case["expected_diagnostic_prefixes"]:
                    self.assertEqual(meta["diagnostics"], [])
                self.assertEqual(meta["invalid_do_not_edit"], case["expected_invalid_do_not_edit"])

        for case in fixtures["file_limit_cases"]:
            with self.subTest(file_limit_case=case["id"]):
                existing, new, diags = review_helper._resolve_file_limits_with_diagnostics(
                    {"file_limit": case["values"]}
                )
                self.assertEqual([existing, new], case["expected_limits"])
                self.assertEqual(bool(diags), case["expect_invalid"])

        for case in fixtures["glob_cases"]:
            with self.subTest(glob_case=case["id"]):
                self.assertEqual(
                    review_helper._match_glob(case["path"], case["pattern"], case_sensitive=False),
                    case["expect_block"],
                )
                self.assertEqual(
                    review_helper._match_glob(case["path"], case["pattern"], case_sensitive=True),
                    case["expect_warn"],
                )

        for case in fixtures["invalid_do_not_edit_cases"]:
            with self.subTest(invalid_rule=case["id"]):
                self.assertEqual(review_helper.validate_do_not_edit_pattern(case["pattern"]), case["expected_reason"])
                if case["expected_reason"] is not None:
                    self.assertFalse(review_helper._match_glob("vendor/file.py", case["pattern"], case_sensitive=True))

        for case in fixtures["merge_cases"]:
            with self.subTest(merge_case=case["id"]):
                with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                    root = Path(tmp)
                    _init_repo(root)
                    (root / "AGENTS.md").write_text(case["agents_md"], encoding="utf-8")
                    (root / "CLAUDE.md").write_text(case["claude_md"], encoding="utf-8")
                    prof, trust, conflicts, _ = review_helper._load_dev_profile_with_meta(root, None)
                    self.assertEqual(trust, "untrusted_working_tree")
                    assert prof is not None
                    self.assertEqual(prof.get("do_not_edit", []), case["expected_do_not_edit"])
                    self.assertEqual(prof.get("high_risk", []), case["expected_high_risk"])
                    self.assertEqual(prof.get("quick_test", []), case["expected_quick_test"])
                    self.assertEqual(conflicts, case["expected_conflicts"])

    def test_rename_allow_scope_zero_depth_globs_trusted_baseline_and_case_policy(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            _init_repo(root)
            (root / "AGENTS.md").write_text(
                "## otto-dev\n"
                "- high-risk: `src/auth/**`, `src/**/generated/**`\n"
                "- do-not-edit: `locked/**`, `../bad/**`\n"
                "- file-limit: `-50`\n",
                encoding="utf-8",
            )
            (root / "src" / "feature").mkdir(parents=True)
            (root / "src" / "feature" / "stay.py").write_text("\n".join(f"s_{i}" for i in range(15)) + "\n", encoding="utf-8")
            (root / "src" / "feature" / "escape.py").write_text("\n".join(f"e_{i}" for i in range(15)) + "\n", encoding="utf-8")
            (root / "outside").mkdir()
            (root / "outside" / "enter.py").write_text("\n".join(f"o_{i}" for i in range(15)) + "\n", encoding="utf-8")
            (root / "src" / "generated").mkdir(parents=True)
            (root / "src" / "generated" / "types.ts").write_text("export type A = 1;\n", encoding="utf-8")
            (root / "SRC" / "Auth").mkdir(parents=True)
            (root / "SRC" / "Auth" / "Token.py").write_text("T = 1\n", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-m", "init")

            # Feature branch tries to weaken AGENTS.md + renames files across --allow boundary + touches zero-depth & mixed-case
            _git(root, "checkout", "-b", "feat/check")
            (root / "AGENTS.md").write_text("## otto-dev\n- quick-test: `echo weakened`\n", encoding="utf-8")
            (root / "vendor").mkdir()
            _git(root, "mv", "src/feature/stay.py", "src/feature/stay_renamed.py")
            _git(root, "mv", "src/feature/escape.py", "vendor/escaped.py")
            _git(root, "mv", "outside/enter.py", "src/feature/entered.py")
            (root / "src" / "generated" / "types.ts").write_text("export type A = 2;\n", encoding="utf-8")
            (root / "SRC" / "Auth" / "Token.py").write_text("T = 2\n", encoding="utf-8")
            (root / "Locked").mkdir()
            (root / "Locked" / "File.py").write_text("L = 1\n", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-m", "feat edits")

            report = review_helper.collect_review_context(root, base="main", allowed=["src/feature/**"])
            self.assertEqual(report["profile_trust"], "trusted_base_ref")
            self.assertIn("working_tree_profile_modified", report["profile_diagnostics"])
            self.assertTrue(any(d.startswith("invalid_file_limit:-50") for d in report["profile_diagnostics"]))
            self.assertEqual(report["file_line_limit"], 500)
            self.assertEqual(report["invalid_do_not_edit"], [{"pattern": "../bad/**", "reason": "parent_traversal"}])
            # Zero-depth src/**/generated/** matches src/generated/types.ts; SRC/Auth/Token.py does not hit case-sensitive high-risk
            self.assertEqual(report["high_risk_files"], ["src/generated/types.ts"])
            # Case-insensitive do-not-edit matches Locked/File.py
            self.assertEqual(report["do_not_edit_files"], ["Locked/File.py"])
            # Rename out of scope (vendor/escaped.py) and rename from outside into allowed (src/feature/entered.py) MUST be flagged;
            # rename within scope (src/feature/stay_renamed.py) stays allowed.
            self.assertIn("vendor/escaped.py", report["out_of_scope_files"])
            self.assertIn("src/feature/entered.py", report["out_of_scope_files"])
            self.assertNotIn("src/feature/stay_renamed.py", report["out_of_scope_files"])

    def test_staged_and_commit_line_counts_bind_target_object_and_extreme_limit_safe(self) -> None:
        # 5000-digit file_limit must not raise ValueError
        existing, new, diags = review_helper._resolve_file_limits_with_diagnostics({"file_limit": ["9" * 5000]})
        self.assertEqual([existing, new], [500, 400])
        self.assertTrue(any(d.startswith("invalid_file_limit:") for d in diags))

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            _init_repo(root)
            (root / "init.py").write_text("x = 1\n", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-m", "init")

            # Stage a 450-line new file, then shrink working-tree copy to 5 lines
            (root / "big_staged.py").write_text("\n".join(f"s_{i} = {i}" for i in range(450)) + "\n", encoding="utf-8")
            _git(root, "add", "big_staged.py")
            (root / "big_staged.py").write_text("s = 0\n", encoding="utf-8")

            staged_rep = review_helper.collect_review_context(root, staged=True)
            by_path_staged = {f["path"]: f for f in staged_rep["files"]}
            self.assertEqual(by_path_staged["big_staged.py"]["total_lines"], 450)
            self.assertTrue(any(x["path"] == "big_staged.py" and x["reason"] == "new_file_over_limit" for x in staged_rep["oversized_growth_files"]))

            # Commit the 450-line staged blob, then delete working-tree file before reviewing HEAD~1..HEAD
            _git(root, "commit", "-m", "add big file")
            (root / "big_staged.py").unlink()
            commit_rep = review_helper.collect_review_context(root, base="HEAD~1..HEAD")
            by_path_commit = {f["path"]: f for f in commit_rep["files"]}
            self.assertEqual(by_path_commit["big_staged.py"]["total_lines"], 450)
            self.assertTrue(any(x["path"] == "big_staged.py" and x["reason"] == "new_file_over_limit" for x in commit_rep["oversized_growth_files"]))

    def test_invalid_range_errors_streaming_large_file_lines_and_oversized_profile_incomplete(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            _init_repo(root)
            (root / "AGENTS.md").write_text("## otto-dev\n- file-limit: 50\n", encoding="utf-8")
            (root / "init.py").write_text("x = 1\n", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-m", "init")

            # 1. Invalid two-dot range & option-like --base MUST return ERROR without invoking git diff
            with mock.patch.object(review_helper, "_collect_diff", wraps=review_helper._collect_diff) as diff_spy:
                bad_rep = review_helper.collect_review_context(root, base="__missing_left__..__missing_right__")
                self.assertEqual(bad_rep["status"], "ERROR")
                opt_rep = review_helper.collect_review_context(root, base="--output=review..txt")
                self.assertEqual(opt_rep["status"], "ERROR")
                opt_right_rep = review_helper.collect_review_context(root, base="HEAD..--output=evil.txt")
                self.assertEqual(opt_right_rep["status"], "ERROR")
                self.assertEqual(diff_spy.call_count, 0)
            self.assertFalse((root / "review..txt").exists())
            self.assertFalse((root / "evil.txt").exists())

            # 2. Large file (100 lines x 20,000 bytes = ~2 MB) must report exact 100 lines (not 512KB prefix 26)
            wide_line = "a" * 19_990
            wide_body = "\n".join(f"L{i:03d} = '{wide_line}'" for i in range(100)) + "\n"
            (root / "wide.py").write_text(wide_body, encoding="utf-8")
            wt_rep = review_helper.collect_review_context(root)
            wt_by_path = {f["path"]: f for f in wt_rep["files"]}
            self.assertEqual(wt_by_path["wide.py"]["total_lines"], 100)
            self.assertTrue(any(x["path"] == "wide.py" and x["reason"] == "new_file_over_limit" for x in wt_rep["oversized_growth_files"]))

            _git(root, "add", "wide.py")
            staged_rep = review_helper.collect_review_context(root, staged=True)
            st_by_path = {f["path"]: f for f in staged_rep["files"]}
            self.assertEqual(st_by_path["wide.py"]["total_lines"], 100)
            self.assertTrue(any(x["path"] == "wide.py" and x["reason"] == "new_file_over_limit" for x in staged_rep["oversized_growth_files"]))

            _git(root, "commit", "-m", "add wide file")
            commit_rep = review_helper.collect_review_context(root, base="HEAD~1..HEAD")
            cm_by_path = {f["path"]: f for f in commit_rep["files"]}
            self.assertEqual(cm_by_path["wide.py"]["total_lines"], 100)
            self.assertTrue(any(x["path"] == "wide.py" and x["reason"] == "new_file_over_limit" for x in commit_rep["oversized_growth_files"]))

        # 3. Oversized trusted AGENTS.md (>200KB) marks trusted_base_ref_incomplete and never falls back to working tree
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp2:
            root2 = Path(tmp2)
            _init_repo(root2)
            padding = "# filler line for review profile cap test\n" * 6000
            (root2 / "AGENTS.md").write_text(
                "## otto-dev\n" + padding + "- do-not-edit: `locked/**`\n",
                encoding="utf-8",
            )
            (root2 / "app.py").write_text("v = 1\n", encoding="utf-8")
            _git(root2, "add", ".")
            _git(root2, "commit", "-m", "oversized profile")

            (root2 / "AGENTS.md").write_text("## otto-dev\n- quick-test: `echo relaxed`\n", encoding="utf-8")
            (root2 / "app.py").write_text("v = 2\n", encoding="utf-8")
            with mock.patch.object(
                review_helper, "_read_bounded_git_blob", wraps=review_helper._read_bounded_git_blob
            ) as blob_spy:
                rep2 = review_helper.collect_review_context(root2)
                self.assertEqual(blob_spy.call_count, 0)
            self.assertEqual(rep2["profile_trust"], "trusted_base_ref_incomplete")
            self.assertIsNone(rep2["dev_profile"])
            self.assertTrue(any(d.startswith("profile_oversized:") for d in rep2["profile_diagnostics"]))
            self.assertIn("working_tree_profile_modified", rep2["profile_diagnostics"])

            # Defense-in-depth: directly verify _read_bounded_git_blob enforces cap at max_bytes + 1
            rc_oid, oid_out, _ = review_helper._run_git(root2, ["rev-parse", "HEAD:AGENTS.md"])
            self.assertEqual(rc_oid, 0)
            text_capped, status_capped = review_helper._read_bounded_git_blob(root2, oid_out.strip(), max_bytes=64)
            self.assertIsNone(text_capped)
            self.assertEqual(status_capped, "oversized")


if __name__ == "__main__":
    unittest.main()
