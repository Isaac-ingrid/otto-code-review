#!/usr/bin/env python3
"""采集待审 Git 改动文件、行号范围、项目规范与验证资产清单（仅使用 Python 3.10+ 标准库）。"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

if sys.version_info < (3, 10):
    sys.stderr.write("错误：需要 Python 3.10 或更高版本。\n")
    raise SystemExit(2)

CONTRACT_VERSION = 2
HUNK_HEADER_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
RULE_CANDIDATES = ("AGENTS.md", "CLAUDE.md", "DESIGN.md", "REVIEW.md")
# 固定前缀并关闭路径转义：不受用户 diff.noprefix / diff.mnemonicPrefix / core.quotePath 配置影响
DIFF_COMMON = ["--no-color", "--no-ext-diff", "--find-renames"]
PATCH_PREFIX = ["--src-prefix=a/", "--dst-prefix=b/"]
STATUS_NAMES = {
    "A": "added",
    "M": "modified",
    "D": "deleted",
    "R": "renamed",
    "C": "copied",
    "T": "typechange",
    "U": "unmerged",
}
GIT_ESCAPES = {"n": 10, "t": 9, '"': 34, "\\": 92, "a": 7, "b": 8, "f": 12, "r": 13, "v": 11}
HUMAN_HUNK_LIMIT = 6
JSON_HUNK_LIMIT = 15
DEFAULT_FILE_LINE_LIMIT = 500
DEFAULT_NEW_FILE_LINE_LIMIT = 400
GROWTH_NET_LINES_THRESHOLD = 30
LINE_ENDING_FLIP_MIN_LINES = 20
DATA_OR_DOC_EXTS = {
    ".md", ".mdx", ".json", ".lock", ".yaml", ".yml", ".toml",
    ".svg", ".txt", ".csv", ".strings", ".stringsdict",
}

DEV_PROFILE_FILES = ("AGENTS.md", "CLAUDE.md")
DEV_PROFILE_MARKERS = ("otto-dev", "oil-dev", "dev-profile")
DEV_PROFILE_KEYS = {
    "快测": "quick_test",
    "快测命令": "quick_test",
    "quick-test": "quick_test",
    "重测": "full_test",
    "重测命令": "full_test",
    "full-test": "full_test",
    "门禁": "merge_gate",
    "合并门禁": "merge_gate",
    "merge-gate": "merge_gate",
    "高风险": "high_risk",
    "高风险目录": "high_risk",
    "high-risk": "high_risk",
    "禁改": "do_not_edit",
    "禁改目录": "do_not_edit",
    "do-not-edit": "do_not_edit",
    "重构建": "heavy_build",
    "重构建触发": "heavy_build",
    "heavy-build": "heavy_build",
    "验证触发": "formal_watch",
    "形式化触发": "formal_watch",
    "formal-watch": "formal_watch",
    "文件上限": "file_limit",
    "file-limit": "file_limit",
}
DEV_PROFILE_GLOB_KEYS = {"high_risk", "do_not_edit", "heavy_build", "formal_watch"}
DEV_PROFILE_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
DEV_PROFILE_ITEM_RE = re.compile(r"^\s*[-*+]\s+([^:：]+?)\s*[:：]\s*(.*)$")
DEV_PROFILE_CODE_RE = re.compile(r"`([^`]*)`")
FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})")
DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
LEADING_DOTSLASH_RE = re.compile(r"^(?:\./)+")
FILE_LIMIT_VALUE_RE = re.compile(r"^(\d+)(?:\s*(?:行|lines?))?$", re.IGNORECASE)

BUILTIN_VERIFICATION_PATTERNS = [
    "formal/**",
    "specs/**/*.tla",
    "specs/**/*.cfg",
    "tla/**/*.tla",
    "tla/**/*.cfg",
    ".agents/skills/verify-*/**",
    ".agent/skills/verify-*/**",
    "scripts/verification/**",
    ".opencodereview/**",
]


def _to_posix(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _norm_rel(path: str) -> str:
    return LEADING_DOTSLASH_RE.sub("", path.replace("\\", "/"))


def validate_do_not_edit_pattern(pattern: str) -> str | None:
    """按照共享 otto-dev 契约校验规则，命中 5 类不可判定情况则返回原因代码。"""
    raw = (pattern or "").strip()
    if not raw:
        return "empty_pattern"
    norm_slashes = raw.replace("\\", "/")
    if norm_slashes.startswith("!"):
        return "negated_pattern_unsupported"
    if norm_slashes.startswith("/") or norm_slashes.startswith("~") or DRIVE_PREFIX_RE.match(norm_slashes):
        return "absolute_path"
    if ".." in norm_slashes.split("/"):
        return "parent_traversal"
    norm_rel = LEADING_DOTSLASH_RE.sub("", norm_slashes)
    if not norm_rel or norm_rel == ".":
        return "empty_pattern"
    for seg in norm_rel.split("/"):
        i = 0
        n = len(seg)
        while i < n:
            if seg[i] == "[":
                j = i + 1
                if j < n and seg[j] in {"!", "^"}:
                    j += 1
                if j < n and seg[j] == "]":
                    j += 1
                close = seg.find("]", j)
                if close == -1:
                    return "unclosed_bracket"
                i = close + 1
            else:
                i += 1
    return None


MAX_PROFILE_BYTES = 200_000


def _extract_profile_tokens_with_errors(raw_rhs: str, key: str) -> tuple[list[str], list[dict[str, str]]]:
    rhs = raw_rhs.strip()
    if not rhs:
        return [], []
    syntax_errors: list[dict[str, str]] = []
    if key in DEV_PROFILE_GLOB_KEYS:
        pieces: list[str] = []
        buf: list[str] = []
        in_bt = False
        for ch in rhs:
            if ch == "`":
                in_bt = not in_bt
                buf.append(ch)
            elif not in_bt and ch in {",", "，", "、"}:
                pieces.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
        pieces.append("".join(buf).strip())

        out: list[str] = []
        for piece in pieces:
            if not piece:
                out.append("")
                continue
            if "`" not in piece:
                out.append(piece)
                continue
            pos = 0
            n = len(piece)
            while pos < n:
                if piece[pos].isspace():
                    pos += 1
                    continue
                if piece[pos] == "`":
                    close = piece.find("`", pos + 1)
                    if close == -1:
                        syntax_errors.append({"pattern": piece[pos:], "reason": "unclosed_backtick"})
                        break
                    out.append(piece[pos + 1 : close].strip())
                    pos = close + 1
                else:
                    next_bt = piece.find("`", pos)
                    if next_bt == -1:
                        bare = piece[pos:].strip()
                        if bare:
                            syntax_errors.append({"pattern": bare, "reason": "unconsumed_bare_text"})
                        break
                    bare = piece[pos:next_bt].strip()
                    if bare:
                        syntax_errors.append({"pattern": bare, "reason": "unconsumed_bare_text"})
                    pos = next_bt
        return out, syntax_errors

    if "`" in rhs:
        if rhs.count("`") % 2 != 0:
            return [], [{"pattern": rhs, "reason": "unclosed_backtick"}]
        spans = DEV_PROFILE_CODE_RE.findall(rhs)
        if spans:
            return [s.strip() for s in spans], []
    return [rhs], []


def _extract_profile_tokens(raw_rhs: str, key: str) -> list[str]:
    tokens, _ = _extract_profile_tokens_with_errors(raw_rhs, key)
    return tokens


def _parse_dev_profile_detailed(text: str, source_name: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    lines = text.lstrip("\ufeff").splitlines()
    level = 0
    start_line = 0
    in_section = False
    in_fence = False
    fence_char = ""
    fence_len = 0
    values: dict[str, list[str]] = {}
    diagnostics: list[str] = []
    invalid_do_not_edit: list[dict[str, str]] = []

    for line_no, line in enumerate(lines, start=1):
        fence_match = FENCE_OPEN_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if not in_fence:
                in_fence = True
                fence_char, fence_len = marker[0], len(marker)
            elif (
                marker[0] == fence_char
                and len(marker) >= fence_len
                and not line[fence_match.end() :].strip()
            ):
                in_fence = False
                fence_char, fence_len = "", 0
            continue
        if in_fence:
            continue

        heading = DEV_PROFILE_HEADING_RE.match(line)
        if heading:
            depth = len(heading.group(1))
            title_lower = heading.group(2).lower()
            is_profile_heading = any(marker in title_lower for marker in DEV_PROFILE_MARKERS)
            if in_section:
                if depth <= level:
                    in_section = False
                    if is_profile_heading:
                        diagnostics.append(f"duplicate_profile_section:{source_name}:{line_no}")
                elif is_profile_heading:
                    diagnostics.append(f"duplicate_profile_section:{source_name}:{line_no}")
                continue
            if start_line:
                if is_profile_heading:
                    diagnostics.append(f"duplicate_profile_section:{source_name}:{line_no}")
                continue
            if is_profile_heading:
                level, start_line, in_section = depth, line_no, True
            continue

        item = DEV_PROFILE_ITEM_RE.match(line) if in_section else None
        if not item:
            continue
        raw_label = re.sub(r"[*`_]", "", item.group(1)).strip()
        key = DEV_PROFILE_KEYS.get(raw_label.lower())
        if not key:
            if raw_label:
                diagnostics.append(f"unknown_profile_key:{raw_label}")
            continue
        tokens, syntax_errors = _extract_profile_tokens_with_errors(item.group(2), key)

        if key == "do_not_edit":
            if not tokens and not syntax_errors:
                invalid_do_not_edit.append({"pattern": "", "reason": "empty_pattern"})
                diagnostics.append("invalid_do_not_edit:empty_pattern")
                continue
            for pat in tokens:
                err = validate_do_not_edit_pattern(pat)
                if err:
                    invalid_do_not_edit.append({"pattern": pat, "reason": err})
                    diag = "invalid_do_not_edit:empty_pattern" if err == "empty_pattern" else f"invalid_do_not_edit:{err}:{pat}"
                    diagnostics.append(diag)
                else:
                    values.setdefault(key, []).append(pat)
            for serr in syntax_errors:
                invalid_do_not_edit.append(serr)
                diagnostics.append(f"invalid_do_not_edit:{serr['reason']}:{serr['pattern']}")
            continue

        for serr in syntax_errors:
            diagnostics.append(f"profile_syntax_error:{key}:{serr['reason']}:{serr['pattern']}")
        non_empty = [tok for tok in tokens if tok]
        if (not tokens and not syntax_errors) or any(not tok for tok in tokens):
            if key == "file_limit":
                diagnostics.append("invalid_file_limit:")
            else:
                diagnostics.append(f"empty_profile_value:{key}")
        if non_empty:
            values.setdefault(key, []).extend(non_empty)

    if not start_line:
        return None, {"diagnostics": [], "invalid_do_not_edit": []}
    if not values and not invalid_do_not_edit:
        diagnostics.append(f"empty_profile_section:{source_name}:{start_line}")
    return {"source": f"{source_name}:{start_line}", **values}, {
        "diagnostics": diagnostics,
        "invalid_do_not_edit": invalid_do_not_edit,
    }


def _read_bounded_git_blob(root: Path, oid: str, max_bytes: int = MAX_PROFILE_BYTES) -> tuple[str | None, str]:
    try:
        proc = subprocess.Popen(
            ["git", "cat-file", "blob", oid],
            cwd=str(root),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError:
        return None, "read_error"
    assert proc.stdout is not None and proc.stderr is not None
    limit = max_bytes + 1
    chunks: list[bytes] = []
    total = 0
    try:
        while total < limit:
            chunk = proc.stdout.read(min(65_536, limit - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        proc.stdout.close()
        if total > max_bytes:
            proc.stderr.close()
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            return None, "oversized"
        proc.stderr.read()
        proc.stderr.close()
        rc = proc.wait()
        if rc != 0:
            return None, "read_error"
        return b"".join(chunks).decode("utf-8", errors="replace"), "ok"
    except OSError:
        proc.kill()
        proc.wait()
        return None, "read_error"


def _read_profile_from_ref(root: Path, ref: str, rel_path: str) -> tuple[str | None, str]:
    try:
        meta_proc = subprocess.run(
            ["git", "ls-tree", "-z", "-l", ref, "--", rel_path],
            cwd=str(root),
            capture_output=True,
            check=False,
        )
    except OSError:
        return None, "read_error"
    if meta_proc.returncode != 0:
        return None, "read_error"
    entries = [e for e in meta_proc.stdout.split(b"\x00") if e]
    if not entries:
        return None, "missing"
    for entry in entries:
        if b"\t" not in entry:
            continue
        header_b, path_b = entry.split(b"\t", 1)
        if path_b.decode("utf-8", errors="replace") != rel_path:
            continue
        parts = header_b.decode("ascii", errors="replace").split()
        if len(parts) < 4:
            return None, "read_error"
        mode, obj_type, oid, size_str = parts[0], parts[1], parts[2], parts[3]
        if mode == "120000" or obj_type != "blob":
            return None, "missing"
        try:
            size = int(size_str)
        except ValueError:
            return None, "read_error"
        if size > MAX_PROFILE_BYTES:
            return None, "oversized"
        return _read_bounded_git_blob(root, oid, MAX_PROFILE_BYTES)
    return None, "missing"


def _read_profile_from_worktree(path: Path) -> tuple[str | None, str]:
    if not path.exists() or path.is_symlink() or not path.is_file():
        return None, "missing"
    try:
        with path.open("rb") as fh:
            raw = fh.read(MAX_PROFILE_BYTES + 1)
    except OSError:
        return None, "read_error"
    if len(raw) > MAX_PROFILE_BYTES:
        return None, "oversized"
    return raw.decode("utf-8", errors="replace"), "ok"


def _read_file_from_ref(root: Path, ref: str, rel_path: str) -> str | None:
    text, status = _read_profile_from_ref(root, ref, rel_path)
    return text if status == "ok" else None


def _load_dev_profile_with_meta(
    root: Path,
    trusted_ref: str | None = None,
) -> tuple[dict[str, Any] | None, str, list[str], dict[str, Any]]:
    """读取 AGENTS.md / CLAUDE.md 中的 otto-dev 约定；优先读取可信基线并 Fail-Closed 合并 glob。"""
    trust = "none"
    found_profiles: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    load_errors: list[str] = []

    if trusted_ref:
        for name in DEV_PROFILE_FILES:
            text, status = _read_profile_from_ref(root, trusted_ref, name)
            if status in {"oversized", "read_error"}:
                load_errors.append(f"profile_{status}:{trusted_ref}:{name}")
            elif text is not None:
                parsed, meta = _parse_dev_profile_detailed(text, f"{trusted_ref}:{name}")
                if parsed:
                    found_profiles.append((name, parsed, meta))
        if load_errors:
            trust = "trusted_base_ref_incomplete"
        elif found_profiles:
            trust = "trusted_base_ref"

    if not found_profiles and not load_errors:
        for name in DEV_PROFILE_FILES:
            text, status = _read_profile_from_worktree(root / name)
            if status in {"oversized", "read_error"}:
                load_errors.append(f"profile_{status}:{name}")
            elif text is not None:
                parsed, meta = _parse_dev_profile_detailed(text, name)
                if parsed:
                    found_profiles.append((name, parsed, meta))
        if load_errors:
            trust = "untrusted_working_tree_incomplete"
        elif found_profiles:
            trust = "untrusted_working_tree"

    diagnostics: list[str] = list(load_errors)
    invalid_do_not_edit: list[dict[str, str]] = []
    if not found_profiles:
        return None, trust, [], {
            "diagnostics": diagnostics,
            "invalid_do_not_edit": invalid_do_not_edit,
            "load_errors": load_errors,
        }

    for _, _, meta in found_profiles:
        for diag in meta.get("diagnostics", []):
            if diag not in diagnostics:
                diagnostics.append(diag)
        for inv in meta.get("invalid_do_not_edit", []):
            if inv not in invalid_do_not_edit:
                invalid_do_not_edit.append(inv)

    if len(found_profiles) == 1:
        return found_profiles[0][1], trust, [], {
            "diagnostics": diagnostics,
            "invalid_do_not_edit": invalid_do_not_edit,
            "load_errors": load_errors,
        }

    conflicts: list[str] = []
    merged: dict[str, Any] = {"source": ", ".join(p["source"] for _, p, _ in found_profiles)}
    all_keys: set[str] = set()
    for _, prof, _ in found_profiles:
        all_keys.update(k for k in prof if k != "source")

    for key in sorted(all_keys):
        per_file = [(name, prof.get(key, [])) for name, prof, _ in found_profiles if prof.get(key)]
        if not per_file:
            continue
        if key in DEV_PROFILE_GLOB_KEYS:
            combined: list[str] = []
            for _, vals in per_file:
                for v in vals:
                    if v not in combined:
                        combined.append(v)
            merged[key] = combined
        else:
            merged[key] = per_file[0][1]
            if len(per_file) > 1 and per_file[0][1] != per_file[1][1]:
                conflicts.append(f"profile_conflict:{key}({per_file[0][0]}!={per_file[1][0]})")

    return merged, trust, conflicts, {
        "diagnostics": diagnostics,
        "invalid_do_not_edit": invalid_do_not_edit,
        "load_errors": load_errors,
    }


def _load_dev_profile(root: Path) -> dict[str, Any] | None:
    """读取 AGENTS.md / CLAUDE.md 中标题含 otto-dev / oil-dev / dev-profile 的约定小节。"""
    profile, _, _, _ = _load_dev_profile_with_meta(root, None)
    return profile


def _discover_verification_assets(root: Path) -> dict[str, Any]:
    """探测仓库内通用的审查规则、项目级验证技能、TLA+ 形式化模型与验证 CI。"""
    assets: dict[str, Any] = {
        "ocr_rule_file": None,
        "verification_skills": [],
        "formal_models": [],
        "verification_workflows": [],
    }

    ocr_rule = root / ".opencodereview" / "rule.json"
    if ocr_rule.is_file():
        assets["ocr_rule_file"] = _to_posix(ocr_rule, root)

    for dot_dir in (".agents", ".agent"):
        skills_dir = root / dot_dir / "skills"
        if skills_dir.is_dir():
            for child in sorted(skills_dir.iterdir()):
                if child.is_dir() and child.name.startswith("verify-"):
                    skill_md = child / "SKILL.md"
                    if skill_md.is_file():
                        assets["verification_skills"].append(_to_posix(skill_md, root))

    for formal_dir_name in ("formal", "specs", "tla"):
        formal_dir = root / formal_dir_name
        if formal_dir.is_dir():
            for tla_file in sorted(formal_dir.glob("*.tla")):
                if tla_file.is_file():
                    assets["formal_models"].append(_to_posix(tla_file, root))
            for sub in sorted(formal_dir.iterdir()):
                if sub.is_dir():
                    for tla_file in sorted(sub.glob("*.tla")):
                        if tla_file.is_file():
                            assets["formal_models"].append(_to_posix(tla_file, root))

    wf_dir = root / ".github" / "workflows"
    if wf_dir.is_dir():
        for wf in sorted(wf_dir.iterdir()):
            if wf.is_file() and wf.suffix.lower() in {".yml", ".yaml"}:
                low = wf.name.lower()
                if "formal" in low or "verify" in low:
                    assets["verification_workflows"].append(_to_posix(wf, root))

    return assets


def _match_segments(path_segs: list[str], pat_segs: list[str]) -> bool:
    m, k = len(path_segs), len(pat_segs)
    dp = [False] * (k + 1)
    dp[0] = True
    for j in range(1, k + 1):
        if pat_segs[j - 1] == "**":
            dp[j] = dp[j - 1]
    for i in range(1, m + 1):
        nxt = [False] * (k + 1)
        p_seg = path_segs[i - 1]
        for j in range(1, k + 1):
            q_seg = pat_segs[j - 1]
            if q_seg == "**":
                nxt[j] = nxt[j - 1] or dp[j]
            elif dp[j - 1] and fnmatch.fnmatchcase(p_seg, q_seg):
                nxt[j] = True
        dp = nxt
    return dp[k]


def _match_glob(path: str, pattern: str, *, case_sensitive: bool = True) -> bool:
    if validate_do_not_edit_pattern(pattern) is not None:
        return False
    norm_path = _norm_rel(path)
    norm_pat = _norm_rel(pattern.strip())
    if not norm_pat:
        return False
    if norm_pat.endswith("/"):
        norm_pat += "**"
    if not case_sensitive:
        norm_path = norm_path.casefold()
        norm_pat = norm_pat.casefold()
    path_segs = [seg for seg in norm_path.split("/") if seg]
    pat_segs = [seg for seg in norm_pat.split("/") if seg]
    if not pat_segs:
        return False
    return _match_segments(path_segs, pat_segs)


def _matches_any(path: str, patterns: list[str], *, case_sensitive: bool = True) -> bool:
    """支持 `/**/` 零层折叠、保留前导点、按场景区分大小写；以 `/` 结尾表示整个目录。"""
    return any(_match_glob(path, pattern, case_sensitive=case_sensitive) for pattern in patterns)


def _run_git(root: Path, args: list[str]) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", "-c", "core.quotePath=false", *args],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except OSError as exc:
        return 1, "", str(exc)


def _count_stream_lines(read_chunk: Any) -> tuple[int, bool]:
    """流式统计文本行数，遇到 NUL 字节按二进制提前返回，兼容 LF / CRLF / CR 跨块边界。"""
    count = 0
    has_any = False
    prev_cr = False
    ended_with_eol = False
    while True:
        chunk = read_chunk(65_536)
        if not chunk:
            break
        if b"\x00" in chunk:
            return 0, True
        has_any = True
        start = 1 if (prev_cr and chunk[:1] == b"\n") else 0
        view = chunk[start:] if start else chunk
        if view:
            rn = view.count(b"\r\n")
            n_cnt = view.count(b"\n")
            r_cnt = view.count(b"\r")
            count += n_cnt + r_cnt - rn
            prev_cr = view[-1:] == b"\r"
            ended_with_eol = view[-1:] in (b"\n", b"\r")
        else:
            prev_cr = False
            ended_with_eol = True
    if has_any and not ended_with_eol:
        count += 1
    return count, False


def _count_lines(path: Path) -> int | None:
    try:
        with path.open("rb") as fh:
            count, _ = _count_stream_lines(fh.read)
            return count
    except OSError:
        return None


def _unquote_git_path(raw: str) -> str:
    """还原 Git 对含引号、反斜杠或控制字符路径做的 C 风格转义。"""
    raw = raw.rstrip("\t")
    if len(raw) < 2 or raw[0] != '"' or raw[-1] != '"':
        return raw
    body = raw[1:-1]
    out = bytearray()
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == "\\" and i + 1 < len(body):
            octal = body[i + 1 : i + 4]
            if len(octal) == 3 and all(c in "01234567" for c in octal):
                out.append(int(octal, 8) & 0xFF)
                i += 4
                continue
            code = GIT_ESCAPES.get(body[i + 1])
            if code is not None:
                out.append(code)
                i += 2
                continue
        out.extend(ch.encode("utf-8"))
        i += 1
    return out.decode("utf-8", errors="replace")


def _parse_hunks(diff_text: str) -> dict[str, list[str]]:
    """只从 unified diff 中解析新文件侧的改动行号区间。"""
    hunks: dict[str, list[str]] = {}
    current: str | None = None
    for raw_line in diff_text.splitlines():
        if raw_line.startswith("+++ "):
            target = _unquote_git_path(raw_line[4:])
            current = None if target == "/dev/null" else target.removeprefix("b/")
        elif current is not None and raw_line.startswith("@@ "):
            m = HUNK_HEADER_RE.match(raw_line)
            if m:
                start = int(m.group(1))
                count = int(m.group(2) or "1")
                hunks.setdefault(current, []).append(f"{start}-{start + max(0, count - 1)}")
    return hunks


def _parse_numstat_z(out: str) -> dict[str, dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}
    tokens = out.split("\0")
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if not token:
            i += 1
            continue
        parts = token.split("\t", 2)
        if len(parts) != 3:
            i += 1
            continue
        added, deleted, path = parts
        if path == "" and i + 2 < len(tokens):
            path = tokens[i + 2]
            i += 3
        else:
            i += 1
        binary = added == "-" or deleted == "-"
        stats[path] = {
            "added": 0 if binary else int(added or 0),
            "deleted": 0 if binary else int(deleted or 0),
            "binary": binary,
        }
    return stats


def _parse_name_status_z(out: str) -> dict[str, dict[str, Any]]:
    statuses: dict[str, dict[str, Any]] = {}
    tokens = out.split("\0")
    i = 0
    while i < len(tokens):
        code = tokens[i]
        if not code:
            i += 1
            continue
        letter = code[0]
        if letter in "RC" and i + 2 < len(tokens):
            statuses[tokens[i + 2]] = {"status": STATUS_NAMES[letter], "old_path": tokens[i + 1]}
            i += 3
        elif i + 1 < len(tokens):
            statuses[tokens[i + 1]] = {"status": STATUS_NAMES.get(letter, "modified")}
            i += 2
        else:
            i += 1
    return statuses


def _collect_diff(root: Path, range_args: list[str]) -> tuple[dict[str, dict[str, Any]], str | None]:
    rc_num, numstat_out, num_err = _run_git(root, ["diff", *DIFF_COMMON, "--numstat", "-z", *range_args, "--"])
    if rc_num != 0:
        return {}, f"Git diff (--numstat) 失败：{num_err.strip() or f'exit {rc_num}'}"
    rc_st, status_out, st_err = _run_git(root, ["diff", *DIFF_COMMON, "--name-status", "-z", *range_args, "--"])
    if rc_st != 0:
        return {}, f"Git diff (--name-status) 失败：{st_err.strip() or f'exit {rc_st}'}"
    rc_p, patch_out, p_err = _run_git(root, ["diff", *DIFF_COMMON, *PATCH_PREFIX, "--unified=0", *range_args, "--"])
    if rc_p != 0:
        return {}, f"Git diff (patch) 失败：{p_err.strip() or f'exit {rc_p}'}"

    stats = _parse_numstat_z(numstat_out)
    statuses = _parse_name_status_z(status_out)
    hunks = _parse_hunks(patch_out)

    files: dict[str, dict[str, Any]] = {}
    for path in sorted(set(stats) | set(statuses)):
        info: dict[str, Any] = {"added": 0, "deleted": 0, "hunks": hunks.get(path, [])}
        info.update(stats.get(path, {}))
        info.update(statuses.get(path, {"status": "modified"}))
        files[path] = info
    return files, None


def _resolve_commit_oid(root: Path, ref: str) -> str | None:
    """Validate ref cannot be interpreted as a Git option and resolve to a full commit OID."""
    if not ref or ref.startswith("-") or any(ch.isspace() or ch == "\x00" for ch in ref):
        return None
    rc, out, _ = _run_git(root, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
    if rc != 0:
        return None
    oid = out.strip()
    if len(oid) < 40 or not all(c in "0123456789abcdefABCDEF" for c in oid):
        return None
    return oid


def _resolve_diff(
    root: Path,
    base: str | None,
    staged: bool,
    include_untracked: bool,
) -> tuple[str | None, list[str], dict[str, dict[str, Any]], str | None, bool]:
    collect_untracked = False

    if staged:
        range_args = ["--cached"]
        scope = "staged"
    elif base is not None:
        if not base.strip() or base.startswith("-"):
            return None, [], {}, f"非法的基准分支或范围参数（禁止以 '-' 开头）：{base}", False
        if ".." in base:
            sep = "..." if "..." in base else ".."
            left_raw, right_raw = base.split(sep, 1)
            if ".." in left_raw or ".." in right_raw or (not left_raw and not right_raw):
                return None, [], {}, f"指定的基准范围语法无效：{base}", False
            if left_raw.startswith("-") or right_raw.startswith("-"):
                return None, [], {}, f"非法的基准范围端点（禁止以 '-' 开头）：{base}", False
            left_oid = _resolve_commit_oid(root, left_raw or "HEAD")
            right_oid = _resolve_commit_oid(root, right_raw or "HEAD")
            if not left_oid or not right_oid:
                return None, [], {}, f"指定的基准范围无效或提交不存在：{base}", False
            range_args = [f"{left_oid}{sep}{right_oid}"]
            scope = base
        else:
            base_oid = _resolve_commit_oid(root, base)
            if not base_oid:
                return None, [], {}, f"指定的基准分支或提交不存在：{base}", False
            head_oid = _resolve_commit_oid(root, "HEAD")
            if not head_oid:
                return None, [], {}, "当前仓库缺少可解析的 HEAD 提交", False
            if base.startswith(("HEAD~", "HEAD^")):
                range_args = [f"{base_oid}..{head_oid}"]
                scope = f"{base}..HEAD"
            else:
                _, cur_branch, _ = _run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
                rc_mb, mb_out, _ = _run_git(root, ["merge-base", base_oid, head_oid])
                merge_base = mb_out.strip() if rc_mb == 0 else ""
                if cur_branch.strip() != base and merge_base:
                    range_args = [merge_base]
                    scope = f"{base}..working-tree"
                    collect_untracked = include_untracked
                else:
                    range_args = [f"{base_oid}...{head_oid}"]
                    scope = f"{base}...HEAD"
    else:
        rc_head, _, _ = _run_git(root, ["rev-parse", "--verify", "--quiet", "HEAD"])
        range_args = ["HEAD"] if rc_head == 0 else ["--cached"]
        scope = "working-tree"
        collect_untracked = include_untracked

    parsed, diff_err = _collect_diff(root, range_args)
    if diff_err:
        return None, [], {}, diff_err, False

    if collect_untracked:
        rc_untracked, untracked_out, untracked_err = _run_git(
            root, ["ls-files", "-z", "--others", "--exclude-standard"]
        )
        if rc_untracked != 0:
            return None, [], {}, f"Git ls-files 失败：{untracked_err.strip() or f'exit {rc_untracked}'}", False
        for rel in (p for p in untracked_out.split("\0") if p):
            full = root / rel
            if full.is_file() and not full.is_symlink():
                n = _count_lines(full) or 0
                parsed.setdefault(
                    rel,
                    {
                        "added": n,
                        "deleted": 0,
                        "hunks": [f"1-{max(1, n)}"] if n else [],
                        "status": "untracked",
                        "untracked": True,
                    },
                )

    auto_fallback = False
    if not parsed and not staged and not base:
        for main_name in ("main", "master"):
            if _run_git(root, ["rev-parse", "--verify", "--quiet", main_name])[0] == 0:
                rc_cnt, cnt_out, _ = _run_git(root, ["rev-list", "--count", f"{main_name}..HEAD"])
                if rc_cnt == 0 and int(cnt_out.strip() or "0") > 0:
                    range_args = [f"{main_name}...HEAD"]
                    parsed, fb_err = _collect_diff(root, range_args)
                    if fb_err:
                        return None, [], {}, fb_err, False
                    scope = f"auto:{main_name}...HEAD"
                    auto_fallback = bool(parsed)
                    break
        if not parsed and _run_git(root, ["rev-parse", "--verify", "--quiet", "HEAD~1"])[0] == 0:
            range_args = ["HEAD~1..HEAD"]
            parsed, fb_err = _collect_diff(root, range_args)
            if fb_err:
                return None, [], {}, fb_err, False
            if parsed:
                scope = "auto:HEAD~1..HEAD"
                auto_fallback = True

    return scope, range_args, parsed, None, auto_fallback


def _detect_line_ending_flips(
    root: Path,
    range_args: list[str],
    files: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """精准识别整文件因 CRLF/LF 换行翻写造成的虚假大 Diff。"""
    # _detect_line_ending_flips uses f['total_lines']; default None safely in filter
    candidates = [
        f
        for f in files
        if f["status"] == "modified"
        and not f.get("binary")
        and f["total_lines"] is not None
        and f["total_lines"] >= LINE_ENDING_FLIP_MIN_LINES
        and f["added"] == f["deleted"]
        and f["added"] >= f["total_lines"] - 1
    ]
    if not candidates or not range_args:
        return []

    paths = [f["path"] for f in candidates]
    rc, ws_out, _ = _run_git(root, ["diff", *DIFF_COMMON, "-w", "--numstat", "-z", *range_args, "--", *paths])
    if rc != 0:
        return []
    ws_stats = _parse_numstat_z(ws_out)

    flips: list[dict[str, Any]] = []
    for f in candidates:
        real = ws_stats.get(f["path"], {"added": 0, "deleted": 0})
        real_changes = real.get("added", 0) + real.get("deleted", 0)
        raw_changes = f["added"] + f["deleted"]
        if real_changes * 4 < raw_changes:
            flips.append(
                {
                    "path": f["path"],
                    "raw_added": f["added"],
                    "raw_deleted": f["deleted"],
                    "non_whitespace_added": real.get("added", 0),
                    "non_whitespace_deleted": real.get("deleted", 0),
                }
            )
    return flips


def _resolve_file_limits_with_diagnostics(profile: dict[str, Any] | None) -> tuple[int, int, list[str]]:
    diagnostics: list[str] = []
    if profile:
        for raw in profile.get("file_limit", []):
            text = str(raw).strip()
            match = FILE_LIMIT_VALUE_RE.fullmatch(text)
            if match and len(match.group(1)) <= 6:
                val = int(match.group(1))
                if 50 <= val <= 100_000:
                    return val, val, diagnostics
            snippet = text[:32] + ("..." if len(text) > 32 else "")
            diagnostics.append(f"invalid_file_limit:{snippet}")
    return DEFAULT_FILE_LINE_LIMIT, DEFAULT_NEW_FILE_LINE_LIMIT, diagnostics


def _resolve_target_tree_ref(staged: bool, scope: str, range_args: list[str]) -> str | None:
    if staged or scope == "working-tree" or scope.endswith("..working-tree"):
        return None
    if range_args:
        rng = range_args[0]
        if "..." in rng:
            return rng.split("...", 1)[1] or "HEAD"
        if ".." in rng:
            return rng.split("..", 1)[1] or "HEAD"
    return None


def _count_git_object_lines(root: Path, obj_spec: str) -> int | None:
    try:
        proc = subprocess.Popen(
            ["git", "-c", "core.quotePath=false", "cat-file", "-p", obj_spec],
            cwd=str(root),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError:
        return None
    assert proc.stdout is not None and proc.stderr is not None
    try:
        count, is_binary = _count_stream_lines(proc.stdout.read)
        if is_binary:
            proc.stdout.close()
            proc.stderr.close()
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            return 0
        proc.stdout.close()
        proc.stderr.read()
        proc.stderr.close()
        rc = proc.wait()
        return count if rc == 0 else None
    except OSError:
        proc.kill()
        proc.wait()
        return None


def _count_lines_for_reviewed_file(
    root: Path,
    rel: str,
    status: str,
    *,
    staged: bool,
    target_tree_ref: str | None,
) -> int | None:
    if status == "deleted":
        return 0
    if staged:
        return _count_git_object_lines(root, f":{rel}")
    if target_tree_ref:
        return _count_git_object_lines(root, f"{target_tree_ref}:{rel}")
    full = root / rel
    if not full.is_file() or full.is_symlink():
        return None
    return _count_lines(full)


def _resolve_file_limits(profile: dict[str, Any] | None) -> tuple[int, int]:
    existing, new, _ = _resolve_file_limits_with_diagnostics(profile)
    return existing, new


def _resolve_trusted_ref(root: Path, base: str | None, staged: bool, scope: str, auto_fallback: bool) -> str | None:
    candidates: list[str] = []
    if staged:
        candidates.append("HEAD")
    elif auto_fallback and scope.startswith("auto:"):
        raw = scope.removeprefix("auto:")
        left = raw.split("...", 1)[0] if "..." in raw else raw.split("..", 1)[0]
        if left:
            candidates.append(left)
    elif base:
        if "..." in base:
            candidates.append(base.split("...", 1)[0] or "HEAD")
        elif ".." in base:
            candidates.append(base.split("..", 1)[0] or "HEAD")
        else:
            candidates.append(base)
    else:
        candidates.append("HEAD")

    for ref in candidates:
        if _resolve_commit_oid(root, ref):
            return ref
    return None


def collect_review_context(
    workspace: Path,
    base: str | None = None,
    staged: bool = False,
    include_untracked: bool = True,
    allowed: list[str] | None = None,
) -> dict[str, Any]:
    root = workspace.expanduser().resolve()
    if not root.is_dir():
        return {"contract_version": CONTRACT_VERSION, "status": "ERROR", "error": f"找不到目录：{workspace}"}

    if shutil.which("git") is None:
        return {
            "contract_version": CONTRACT_VERSION,
            "status": "ERROR",
            "error": "未检测到 git 命令，请先安装 Git 并确保其位于 PATH 中。",
        }

    rc, _, err = _run_git(root, ["rev-parse", "--is-inside-work-tree"])
    if rc != 0:
        return {"contract_version": CONTRACT_VERSION, "status": "ERROR", "error": f"不是 Git 仓库：{err.strip() or root}"}

    scope, range_args, parsed, diff_err, auto_fallback = _resolve_diff(root, base, staged, include_untracked)
    if diff_err or scope is None:
        return {"contract_version": CONTRACT_VERSION, "status": "ERROR", "error": diff_err or "无法读取 Git 改动"}

    target_tree_ref = _resolve_target_tree_ref(staged, scope, range_args)
    unknown_line_count_files: list[str] = []
    files: list[dict[str, Any]] = []
    for rel in sorted(parsed):
        info = parsed[rel]
        status = info.get("status", "modified")
        total_lines = _count_lines_for_reviewed_file(
            root, rel, status, staged=staged, target_tree_ref=target_tree_ref
        )
        if total_lines is None:
            unknown_line_count_files.append(rel)
        entry: dict[str, Any] = {
            "path": rel,
            "status": status,
            "added": info["added"],
            "deleted": info["deleted"],
            "hunks": info["hunks"][:JSON_HUNK_LIMIT],
            "hunks_total": len(info["hunks"]),
            "total_lines": total_lines,
        }
        if info.get("old_path"):
            entry["old_path"] = info["old_path"]
        if info.get("binary"):
            entry["binary"] = True
        if info.get("untracked"):
            entry["untracked"] = True
        files.append(entry)

    rule_files = [
        {"path": name, "lines": _count_lines(root / name)}
        for name in RULE_CANDIDATES
        if (root / name).is_file()
    ]

    verification_assets = _discover_verification_assets(root)

    report: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "status": "OK",
        "workspace": str(root),
        "scope": scope,
        "auto_fallback": auto_fallback,
        "summary": {
            "changed_files": len(files),
            "deleted_files": sum(1 for f in files if f["status"] == "deleted"),
            "total_added": sum(f["added"] for f in files),
            "total_deleted": sum(f["deleted"] for f in files),
        },
        "rule_files": rule_files,
        "verification_assets": verification_assets,
        "files": files,
    }

    trusted_ref = _resolve_trusted_ref(root, base, staged, scope, auto_fallback)
    profile, profile_trust, profile_conflicts, profile_meta = _load_dev_profile_with_meta(root, trusted_ref)
    profile_diagnostics: list[str] = list(profile_meta.get("diagnostics", []))
    invalid_do_not_edit: list[dict[str, str]] = list(profile_meta.get("invalid_do_not_edit", []))
    if profile_trust in {"trusted_base_ref", "trusted_base_ref_incomplete"} and any(
        f["path"] in DEV_PROFILE_FILES for f in files
    ):
        if "working_tree_profile_modified" not in profile_diagnostics:
            profile_diagnostics.append("working_tree_profile_modified")

    existing_limit, new_limit, fl_diags = _resolve_file_limits_with_diagnostics(profile)
    for diag in fl_diags:
        if diag not in profile_diagnostics:
            profile_diagnostics.append(diag)

    report["dev_profile"] = profile
    report["profile_trust"] = profile_trust
    report["profile_conflicts"] = profile_conflicts
    report["profile_diagnostics"] = profile_diagnostics
    report["invalid_do_not_edit"] = invalid_do_not_edit
    do_not_edit_set: set[str] = set()

    def touched(patterns: list[str], *, case_sensitive: bool = True) -> list[str]:
        if not patterns:
            return []
        return [
            f["path"]
            for f in files
            if _matches_any(f["path"], patterns, case_sensitive=case_sensitive)
            or (f.get("old_path") and _matches_any(f["old_path"], patterns, case_sensitive=case_sensitive))
        ]

    if profile:
        report["high_risk_files"] = touched(profile.get("high_risk", []), case_sensitive=True)
        report["do_not_edit_files"] = touched(profile.get("do_not_edit", []), case_sensitive=False)
        do_not_edit_set = set(report["do_not_edit_files"])
        if profile.get("heavy_build"):
            report["heavy_build_files"] = touched(profile.get("heavy_build", []), case_sensitive=True)

    verify_patterns = list(BUILTIN_VERIFICATION_PATTERNS)
    if profile and profile.get("formal_watch"):
        verify_patterns.extend(profile["formal_watch"])
    report["verification_touched_files"] = touched(verify_patterns, case_sensitive=True)

    oversized_growth: list[dict[str, Any]] = []
    for f in files:
        if f["status"] == "deleted" or f.get("binary") or f["path"] in do_not_edit_set or f["total_lines"] is None:
            continue
        ext = Path(f["path"]).suffix.lower()
        if not ext or ext in DATA_OR_DOC_EXTS:
            continue
        net_added = f["added"] - f["deleted"]
        if f["status"] in {"added", "untracked"} and f["total_lines"] > new_limit:
            oversized_growth.append(
                {
                    "path": f["path"],
                    "total_lines": f["total_lines"],
                    "net_added": net_added,
                    "limit": new_limit,
                    "reason": "new_file_over_limit",
                }
            )
        elif f["total_lines"] > existing_limit and net_added > GROWTH_NET_LINES_THRESHOLD:
            oversized_growth.append(
                {
                    "path": f["path"],
                    "total_lines": f["total_lines"],
                    "net_added": net_added,
                    "limit": existing_limit,
                    "reason": "existing_file_growing",
                }
            )
    report["unknown_line_count_files"] = unknown_line_count_files
    report["file_line_limit"] = existing_limit
    report["oversized_growth_files"] = oversized_growth
    report["line_ending_flip_files"] = _detect_line_ending_flips(root, range_args, files)

    if allowed:
        report["allowed_patterns"] = allowed
        out_of_scope: list[str] = []
        for f in files:
            if not _matches_any(f["path"], allowed, case_sensitive=True):
                out_of_scope.append(f["path"])
            elif f.get("status") == "renamed" and f.get("old_path") and not _matches_any(f["old_path"], allowed, case_sensitive=True):
                out_of_scope.append(f["path"])
        report["out_of_scope_files"] = out_of_scope
    return report


def _print_human(report: dict[str, Any]) -> None:
    if report.get("status") != "OK":
        print(f"[ERROR] {report.get('error')}")
        return
    s = report["summary"]
    print(f"# 待审改动清单（范围：{report['scope']}）")
    if report.get("auto_fallback"):
        print("- 注意：工作区没有未提交改动，已自动改为审查上面这个已提交范围；如需其他范围请显式传 `--base`。")
    deleted_note = f"，其中删除 {s['deleted_files']} 个" if s.get("deleted_files") else ""
    print(f"- 共 {s['changed_files']} 个文件{deleted_note}，+{s['total_added']} / -{s['total_deleted']} 行")
    if report["rule_files"]:
        rules_str = ", ".join(f"`{r['path']}` ({r['lines']} 行)" for r in report["rule_files"])
        print(f"- 仓库规范文件：{rules_str}")

    va = report.get("verification_assets") or {}
    va_parts: list[str] = []
    if va.get("ocr_rule_file"):
        va_parts.append(f"OCR 规则 `{va['ocr_rule_file']}`")
    if va.get("verification_skills"):
        va_parts.append(f"验证技能 {', '.join(f'`{p}`' for p in va['verification_skills'][:5])}")
    if va.get("formal_models"):
        va_parts.append(f"TLA+ 模型 {', '.join(f'`{p}`' for p in va['formal_models'][:5])}")
    if va.get("verification_workflows"):
        va_parts.append(f"验证 CI {', '.join(f'`{p}`' for p in va['verification_workflows'][:5])}")
    if va_parts:
        print(f"- 探测到项目审查/验证资产：{'；'.join(va_parts)}")

    profile = report.get("dev_profile")
    if profile:
        quick = profile.get("quick_test")
        quick_note = f"，快测 `{quick[0]}`" if quick else ""
        trust_note = f"（{report.get('profile_trust', 'none')}）"
        print(f"- 项目开发约定：`{profile['source']}`{trust_note}{quick_note}")
        if report.get("profile_conflicts"):
            print(f"- [开发约定冲突] {', '.join(report['profile_conflicts'])}")
        if report.get("invalid_do_not_edit"):
            inv_desc = ", ".join(f"`{i['pattern'] or '<empty>'}`({i['reason']})" for i in report["invalid_do_not_edit"])
            print(f"- [无效禁改规则] 存在不可判定 `do-not-edit` 规则（Git 侧将 Fail-Closed 阻断）：{inv_desc}")
        if report.get("profile_diagnostics"):
            print(f"- [配置诊断] {', '.join(report['profile_diagnostics'])}")
        if report.get("high_risk_files"):
            risky = report["high_risk_files"]
            print(f"- [高风险目录] {len(risky)} 个文件，按独立深审处理：{', '.join(f'`{p}`' for p in risky[:20])}")
        if report.get("do_not_edit_files"):
            locked = report["do_not_edit_files"]
            print(f"- [禁改目录] {len(locked)} 个文件，必须确认是否允许修改：{', '.join(f'`{p}`' for p in locked[:20])}")
        if profile.get("heavy_build"):
            heavy = report.get("heavy_build_files", [])
            if heavy:
                print(f"- [重构建触发] {len(heavy)} 个文件命中重构建目录：{', '.join(f'`{p}`' for p in heavy[:20])}")
            else:
                print("- [重构建] 未改到重构建触发目录，可复用既有重型构建产物")
    else:
        trust = report.get("profile_trust", "none")
        if trust in {"trusted_base_ref_incomplete", "untrusted_working_tree_incomplete"}:
            diags = ", ".join(report.get("profile_diagnostics") or [])
            print(f"- [开发约定不完整] Profile 读取超限或异常（{trust}）：{diags}")
        else:
            print("- 未找到项目开发约定（AGENTS.md/CLAUDE.md 中标题含 otto-dev 或 oil-dev 的小节），高风险范围按 Skill 默认清单判断")

    if report.get("verification_touched_files"):
        vt = report["verification_touched_files"]
        print(f"- [触及形式化/验证资产] {len(vt)} 个文件，按独立深审并同步核验双层测试：{', '.join(f'`{p}`' for p in vt[:20])}")

    flips = report.get("line_ending_flip_files") or []
    flip_paths = {item["path"] for item in flips}
    if flips:
        desc = ", ".join(
            f"`{item['path']}` (原始 +{item['raw_added']}/-{item['raw_deleted']}，忽略空白 +{item['non_whitespace_added']}/-{item['non_whitespace_deleted']})"
            for item in flips[:10]
        )
        print(f"- [疑似换行符整文件翻写] {len(flips)} 个文件，建议先用 `git diff -w` 确认真实改动：{desc}")

    growth = report.get("oversized_growth_files") or []
    growth_paths = {item["path"] for item in growth}
    if growth:
        desc = ", ".join(
            f"`{item['path']}` ({item['total_lines']} 行, 净增 +{item['net_added']})"
            for item in growth[:15]
        )
        print(f"- [文件膨胀告警] {len(growth)} 个代码文件超上限（{report.get('file_line_limit', DEFAULT_FILE_LINE_LIMIT)} 行）：{desc}")

    if "out_of_scope_files" in report:
        outside = report["out_of_scope_files"]
        if outside:
            print(f"- [超出方案允许范围] {len(outside)} 个文件：{', '.join(f'`{p}`' for p in outside[:20])}")
        else:
            print("- 全部改动都在方案允许的文件范围内")

    if report["files"]:
        print("\n## 改动文件与行号范围")
        tags = {"deleted": " [已删除]", "added": " [新增]", "untracked": " [未跟踪新文件]"}
        for f in report["files"][:60]:
            if f["status"] == "deleted":
                print(f"- `{f['path']}` (-{f['deleted']}){tags['deleted']}")
                continue
            hunks = ", ".join(f["hunks"][:HUMAN_HUNK_LIMIT]) or "-"
            if f["hunks_total"] > HUMAN_HUNK_LIMIT:
                hunks += f" …共 {f['hunks_total']} 处"
            tag = tags.get(f["status"], "")
            if f.get("old_path"):
                tag += f" [由 `{f['old_path']}` 重命名]"
            if f.get("binary"):
                tag += " [二进制]"
            if f["path"] in flip_paths:
                tag += " [疑似换行翻写]"
            if f["path"] in growth_paths:
                tag += " [文件膨胀]"
            lines_label = f"全文件 {f['total_lines']} 行" if f["total_lines"] is not None else "行数未知"
            print(
                f"- `{f['path']}` (+{f['added']}/-{f['deleted']}，{lines_label}，改动块：{hunks}){tag}"
            )
        if len(report["files"]) > 60:
            print(f"- ... 其余 {len(report['files']) - 60} 个文件见 `--json` 输出")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="采集待审代码的 Git 改动统计、改动行号区间、规范与验证资产清单")
    parser.add_argument("--workspace", default=".", help="Git 仓库根目录")
    parser.add_argument("--base", help="对比基准分支或提交（如 main、HEAD~1）")
    parser.add_argument("--staged", action="store_true", help="仅采集暂存区改动")
    parser.add_argument("--no-untracked", action="store_true", help="不包含未跟踪的新文件")
    parser.add_argument(
        "--allow",
        action="append",
        default=[],
        metavar="GLOB",
        help="方案允许修改的文件或通配符（可重复，如 'src/export/**'）；列出不在范围内的改动",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="输出结构化 JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "collect":
        argv = argv[1:]
    args = build_parser().parse_args(argv)
    report = collect_review_context(
        Path(args.workspace),
        base=args.base,
        staged=args.staged,
        include_untracked=not args.no_untracked,
        allowed=args.allow or None,
    )
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_human(report)
    return 0 if report.get("status") == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
