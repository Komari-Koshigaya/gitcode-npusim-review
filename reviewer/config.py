"""运行时配置：环境变量 + 命令行参数。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_REPO = "cann/npu-simulator"
DEFAULT_LLM_BASE_URL = "https://api.deepseek.com"
DEFAULT_LLM_MODEL = "deepseek-chat"


def _env_str(name: str, default: str = "") -> str:
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value or default


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on", "y"}


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None or not str(value).strip():
        return default
    try:
        return int(str(value).strip())
    except ValueError:
        return default


@dataclass
class LLMConfig:
    api_key: str = ""
    base_url: str = DEFAULT_LLM_BASE_URL
    model: str = DEFAULT_LLM_MODEL
    timeout: int = 120
    max_diff_chars: int = 60000
    max_prs: int = 20

    @property
    def enabled(self) -> bool:
        """是否具备调用 LLM 的最小条件。"""
        return bool(self.api_key)


@dataclass
class Config:
    repo: str = DEFAULT_REPO
    report_dir: Path = Path("report")
    state_file: Path = Path("state/reviews.json")
    include_drafts: bool = False
    max_prs: int = 100
    tz_offset_hours: int = 8
    dry_run: bool = False
    force_review: bool = False
    large_file_lines: int = 800
    long_line_chars: int = 200
    max_findings_in_comment: int = 30
    # 只有最高严重度达到该阈值时才提交评论；"any" 表示即使无发现也提交。
    # 默认 medium：只提中等/严重的高价值问题，低风险（low/info）只记录不评论。
    min_severity_to_post: str = "medium"
    inline_comments: bool = True
    max_inline_comments: int = 3
    # 默认不提交汇总评论：完整报告只写本地 HTML，GitCode 上只发行内意见。
    summary_comment: bool = False
    # 自动把已修复（对应代码有改动）或有回复的行内意见标记为已解决。
    resolve_comments: bool = True
    # 单个 PR 最多保留的检视评论总数；达到后直接跳过检视、仅记录。
    max_comments_per_pr: int = 3
    # 一个 PR 只检视一次：已经检视过（任意提交）后续运行直接跳过，仍保留自动解决。
    review_once_per_pr: bool = True
    llm: LLMConfig = field(default_factory=LLMConfig)

    @property
    def repo_url(self) -> str:
        return f"https://gitcode.com/{self.repo}/pulls"

    @classmethod
    def from_args(cls, args: Any) -> "Config":
        """由 argparse.Namespace（或任意带同名属性的对象）构建配置。"""

        def opt(name: str, default):
            value = getattr(args, name, None)
            return default if value is None else value

        repo = (opt("repo", "") or _env_str("GITCODE_REPO", DEFAULT_REPO)).strip()
        report_dir = Path(opt("report_dir", "") or _env_str("REPORT_DIR", "report"))
        state_file = Path(opt("state_file", "") or _env_str("STATE_FILE", "state/reviews.json"))
        min_severity = (opt("min_severity", "") or _env_str("MIN_SEVERITY_TO_POST", "medium")).strip().lower()
        if min_severity not in {"any", "high", "medium", "low", "info"}:
            min_severity = "medium"

        inline_comments = _env_bool("INLINE_COMMENTS", True)
        if opt("no_inline_comments", False):
            inline_comments = False
        max_inline_comments = int(opt("max_inline_comments", 0) or _env_int("MAX_INLINE_COMMENTS", 3))
        summary_comment = _env_bool("POST_SUMMARY_COMMENT", False) or bool(opt("summary_comment", False))
        resolve_comments = _env_bool("RESOLVE_COMMENTS", True)
        if opt("no_resolve_comments", False):
            resolve_comments = False
        max_comments_per_pr = int(
            opt("max_comments_per_pr", 0) or _env_int("MAX_COMMENTS_PER_PR", 3)
        )
        if max_comments_per_pr <= 0:
            max_comments_per_pr = 3
        review_once_per_pr = _env_bool("REVIEW_ONCE_PER_PR", True)
        if opt("review_every_commit", False):
            review_once_per_pr = False

        return cls(
            repo=repo,
            report_dir=report_dir,
            state_file=state_file,
            include_drafts=bool(opt("include_drafts", False) or _env_bool("INCLUDE_DRAFTS", False)),
            max_prs=int(opt("max_prs", 0) or _env_int("MAX_PRS", 100)),
            tz_offset_hours=_env_int("REPORT_TZ_OFFSET_HOURS", 8),
            dry_run=bool(opt("dry_run", False) or _env_bool("DRY_RUN", False)),
            force_review=bool(opt("force_review", False)),
            large_file_lines=_env_int("LARGE_FILE_LINES", 800),
            long_line_chars=_env_int("LONG_LINE_CHARS", 200),
            max_findings_in_comment=_env_int("MAX_FINDINGS_IN_COMMENT", 30),
            min_severity_to_post=min_severity,
            inline_comments=inline_comments,
            max_inline_comments=max_inline_comments,
            summary_comment=summary_comment,
            resolve_comments=resolve_comments,
            max_comments_per_pr=max_comments_per_pr,
            review_once_per_pr=review_once_per_pr,
            llm=LLMConfig(
                api_key=_env_str("LLM_API_KEY", ""),
                base_url=_env_str("LLM_BASE_URL", DEFAULT_LLM_BASE_URL),
                model=_env_str("LLM_MODEL", DEFAULT_LLM_MODEL),
                timeout=_env_int("LLM_TIMEOUT", 120),
                max_diff_chars=_env_int("LLM_MAX_DIFF_CHARS", 60000),
                max_prs=_env_int("LLM_MAX_PRS", 20),
            ),
        )
