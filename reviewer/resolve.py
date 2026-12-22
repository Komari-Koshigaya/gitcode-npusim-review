"""自动把已修复或有回复的行内检视意见标记为已解决。

规则：
- 某条讨论（discussion）里，我们之前发的行内评论（带 npu-review-inline 标记）
  如果：
    1) 讨论中出现了其他用户的回复；或
    2) 后续提交（compare marker_sha...head_sha）的 patch 改动了该评论所在行/附近
  则调用 `gitcode pr comment resolve <pr> <discussion_id>` 标记为已解决。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

_INLINE_MARKER_RE = re.compile(
    r"<!--\s*npu-review-inline sha=([0-9a-fA-F]+)\s+file=(.+?)\s+line=(\d+)\s*-->"
)
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)
_SEVERITY_MAP = {"严重": "high", "中等": "medium", "较低": "low", "提示": "info"}


def _comment_meta(body: Any) -> Dict[str, Any]:
    """从我们发的行内评论正文中提取严重度、来源与问题摘要。"""
    text = str(body or "")
    severity = ""
    sev_match = re.search(r"自动检视 · (严重|中等|较低|提示)", text)
    if sev_match:
        severity = _SEVERITY_MAP.get(sev_match.group(1), "")

    engine = ""
    rule = ""
    sub_match = re.search(r"<sub>([^<]+)</sub>", text)
    if sub_match:
        parts = [part.strip() for part in sub_match.group(1).split("·") if part.strip()]
        if parts:
            first = parts[0]
            engine = "AI" if "AI" in first else ("规则" if "规则" in first else first)
            rule = parts[-1] if len(parts) > 1 else ""

    message_lines: List[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            if message_lines:
                break
            continue
        if line.startswith("🤖") or line.startswith("**自动检视"):
            continue
        if line.startswith("建议：") or line.startswith("<sub>") or line.startswith("<!--"):
            break
        message_lines.append(line)
    summary = " ".join(message_lines).strip()
    if len(summary) > 200:
        summary = summary[:200] + "…"

    return {"severity": severity, "engine": engine, "rule": rule, "summary": summary}


def parse_inline_marker(body: Any) -> Optional[Dict[str, Any]]:
    match = _INLINE_MARKER_RE.search(str(body or ""))
    if not match:
        return None
    return {
        "sha": match.group(1),
        "file": match.group(2).strip(),
        "line": int(match.group(3)),
    }


def patch_touches_line(patch: str, line: int) -> bool:
    """判断 unified diff 的 hunk 是否覆盖新侧/旧侧的第 line 行（含上下文行）。"""
    if not patch:
        return True
    for match in _HUNK_RE.finditer(patch):
        old_start = int(match.group(1))
        old_count = int(match.group(2)) if match.group(2) is not None else 1
        new_start = int(match.group(3))
        new_count = int(match.group(4)) if match.group(4) is not None else 1
        if old_count > 0 and old_start <= line <= old_start + old_count - 1:
            return True
        if new_count > 0 and new_start <= line <= new_start + new_count - 1:
            return True
    return False


def compare_file_changed(compare_data: Dict[str, Any], path: str, line: int) -> bool:
    """根据 compare API 返回的 files，判断 path 的第 line 行是否被改动。"""
    files = compare_data.get("files") if isinstance(compare_data, dict) else None
    for file_info in files or []:
        if not isinstance(file_info, dict):
            continue
        names = {
            file_info.get("filename"),
            file_info.get("previous_filename"),
            file_info.get("new_path"),
            file_info.get("old_path"),
            file_info.get("path"),
        }
        if path not in names:
            continue
        status = str(file_info.get("status") or "").lower()
        if status in {"removed", "deleted"}:
            return True
        if file_info.get("truncated"):
            return True
        patch = str(file_info.get("patch") or "")
        if patch:
            return patch_touches_line(patch, line)
        if status == "renamed" and not file_info.get("changes"):
            return False
        return True
    return False


def _login(comment: Dict[str, Any]) -> str:
    user = comment.get("user") if isinstance(comment.get("user"), dict) else {}
    return str(user.get("login") or "")


def resolve_stale_comments(
    client: Any,
    number: int,
    head_sha: str,
    comments: List[Dict[str, Any]],
    compare_cache: Dict[Tuple[str, str], Any],
    dry_run: bool = False,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """返回 (已解决列表, 告警列表)。dry_run=True 时只计算不调用 resolve。"""
    resolved: List[Dict[str, Any]] = []
    warnings: List[str] = []

    groups: Dict[str, List[Dict[str, Any]]] = {}
    for comment in comments or []:
        if not isinstance(comment, dict):
            continue
        discussion_id = str(comment.get("discussion_id") or "")
        if discussion_id:
            groups.setdefault(discussion_id, []).append(comment)

    for discussion_id, group in groups.items():
        inline = []
        for comment in group:
            marker = parse_inline_marker(comment.get("body"))
            if marker:
                inline.append((comment, marker))
        if not inline:
            continue
        if any(bool(comment.get("resolved")) for comment in group):
            continue

        inline_ids = {comment.get("id") for comment, _ in inline}
        bot_logins = {_login(comment) for comment, _ in inline if _login(comment)}

        reason = ""
        # 1) 有其他用户回复
        for comment in group:
            if comment.get("id") in inline_ids:
                continue
            login = _login(comment)
            if login and login not in bot_logins:
                reason = "reply"
                break

        # 2) 对应行在后续提交中被改动
        if not reason and head_sha:
            for _, marker in inline:
                old_sha = marker["sha"]
                if not old_sha or old_sha == head_sha:
                    continue
                cache_key = (old_sha, head_sha)
                compare = compare_cache.get(cache_key)
                if compare is None:
                    try:
                        compare = client.get_compare(old_sha, head_sha)
                    except Exception as exc:  # noqa: BLE001
                        warnings.append(
                            f"比较 {old_sha[:8]}...{head_sha[:8]} 失败"
                            f"（{marker['file']}:{marker['line']}）：{exc}"
                        )
                        continue
                    compare_cache[cache_key] = compare
                if compare_file_changed(compare, marker["file"], marker["line"]):
                    reason = "code-changed"
                    break

        if not reason:
            continue

        marker0 = inline[0][1]
        comment0 = inline[0][0]
        meta = _comment_meta(comment0.get("body"))
        entry = {
            "discussion_id": discussion_id,
            "comment_id": comment0.get("id"),
            "file": marker0["file"],
            "line": marker0["line"],
            "reason": reason,
            **meta,
        }
        if dry_run:
            resolved.append(entry)
            continue

        try:
            result = client.resolve_comment(number, discussion_id)
        except Exception as exc:  # noqa: BLE001
            warnings.append(
                f"标记已解决失败（{marker0['file']}:{marker0['line']}）：{exc}"
            )
            continue
        if getattr(result, "ok", False):
            resolved.append(entry)
        else:
            warnings.append(
                f"标记已解决失败（{marker0['file']}:{marker0['line']}）："
                f"{getattr(result, 'error_summary', str(result))}"
            )

    return resolved, warnings
