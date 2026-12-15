"""CANN 社区官方 skill 的检视指导加载。

官方仓库：https://gitcode.com/cann/cannbot-skills
工作流在运行前会把相关官方 skill 文件下载到 `CANN_SKILLS_DIR`（默认 `skills/`），
本模块把它们与内置的精简检视准则组合成 LLM 的系统提示词；若文件不存在则只使用内置准则。

引用的官方 skill：
- ops/ascendc-code-review/core/methodology.md（证据/置信度方法论）
- ops/ops-simulator/SKILL.md（npusim 业务背景）
- community/ops/catlass-python-code-review/SKILL.md（Python 质量检查要点节选）
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import List, Optional

OFFICIAL_REPO = "https://gitcode.com/cann/cannbot-skills"
OFFICIAL_COMMIT = "6f34debffc2da57359271944a2e7fc723b6975c8"
OFFICIAL_FILES = [
    "ops/ops-simulator/SKILL.md",
    "ops/ascendc-code-review/core/methodology.md",
    "community/ops/catlass-python-code-review/SKILL.md",
]

CORE_GUIDE = """你是一名 CANN / npu-simulator 仓库的资深代码检视专家，遵循 CANN 社区官方 skill（cannbot-skills）的检视方法论与质量标准。

【证据与置信度（来自官方检视方法论）】
- 每条发现必须能对应到本次 diff 中具体 file:line 的代码证据；先检查当前作用域/上游是否存在判空、边界、校验、异常处理等防御，找不到证据不要臆测。
- 只报告置信度 >= 70 的问题（80+ 为确定违规，70-79 为需关注）；没有实质问题就返回空 findings。
- 只对 diff 中可见的代码报告问题；不要因为 diff 没展示导入、定义或调用方就断言「缺少导入/未定义/未被调用」。

【业务重点（npu-simulator / npusim）】
- 正确性缺陷、逻辑错误、边界条件、空值/除零/越界、异常处理与错误传播；
- 数据库/表结构/数据契约与版本兼容（report/prof 的 sqlite schema、contract version、迁移）；
- 报告与指标语义（CUBE/VECTOR/MEMORY SOL、时钟/毫秒单位换算、core/core_type 映射、任务/核归属、排序与确定性）；
- 资源与状态：内存、文件句柄、连接、缓存、临时目录的释放与清理；
- 并发/确定性：遍历顺序、未初始化数据、跨核调度假设、非确定性来源；
- 安全与性能退化。

【质量红线（宁缺毋滥）】
- 不报告纯风格、格式、命名、注释措辞、文档措辞、PR 描述、测试覆盖率或泛泛建议；
- 不要重复罗列同一问题；不要报告 low / info 级别的问题，只输出 high / medium；
- 如果只有上述低价值问题，findings 返回空数组，summary 说明未发现实质问题。

【严重度】
- high：会导致崩溃、数据损坏、安全漏洞或结果错误；
- medium：明显的缺陷或风险（有明确证据，但尚未达到 high）；
- 只输出 high / medium。

【输出格式】
只输出一个 JSON 对象，不要 Markdown 代码块或额外文字：
{"summary":"面向作者的简要总结（中文）","risk_level":"high|medium|low","findings":[{"severity":"high|medium","file":"相对路径","line":123,"issue":"问题描述（中文）","suggestion":"修改建议（中文）","confidence":0-100,"category":"bug|security|performance|maintainability|test|other"}]}
category 只使用 bug/security/performance/maintainability/test/other（不要使用 style/documentation）。"""


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _section(text: str, start_prefix: str, stop_prefixes: List[str]) -> str:
    if not text:
        return ""
    out: List[str] = []
    capturing = False
    for line in text.splitlines():
        if not capturing:
            if line.startswith(start_prefix):
                capturing = True
                out.append(line)
        else:
            if any(line.startswith(prefix) for prefix in stop_prefixes):
                break
            out.append(line)
    return "\n".join(out).strip()


def _truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    if limit > 0 and len(text) > limit:
        return text[:limit] + "\n…（节选）"
    return text


def _methodology_excerpt(text: str) -> str:
    parts = [
        _section(text, "## 假设检验流程", ["## "]),
        _section(text, "## 置信度分级标准", ["## "]),
    ]
    return _truncate("\n\n".join(p for p in parts if p), 4200)


def _simulator_excerpt(text: str) -> str:
    parts = [
        _section(text, "## 概述", ["## "]),
        _section(text, "## 性能分析", ["## "]),
    ]
    return _truncate("\n\n".join(p for p in parts if p), 3800)


def _python_excerpt(text: str) -> str:
    parts = [
        _section(text, "### B. ", ["### ", "## "]),
        _section(text, "### C. ", ["### ", "## "]),
        _section(text, "### F. ", ["#### ", "### ", "## "]),
    ]
    return _truncate("\n\n".join(p for p in parts if p), 3200)


@lru_cache(maxsize=4)
def build_review_guide(skills_dir: Optional[str] = None, max_chars: int = 12000) -> str:
    """组合内置准则与官方 skill 节选，作为 LLM 系统提示词的一部分。"""
    parts: List[str] = [CORE_GUIDE.strip()]
    base = Path(skills_dir or os.environ.get("CANN_SKILLS_DIR") or "skills")
    if base.is_dir():
        methodology = _methodology_excerpt(
            _read(base / "ops/ascendc-code-review/core/methodology.md")
        )
        if methodology:
            parts.append(
                "## 官方检视方法论节选（cannbot-skills · ops/ascendc-code-review）\n"
                + methodology
            )
        simulator = _simulator_excerpt(_read(base / "ops/ops-simulator/SKILL.md"))
        if simulator:
            parts.append(
                "## npu-simulator 业务背景节选（cannbot-skills · ops/ops-simulator）\n"
                + simulator
            )
        python_rules = _python_excerpt(
            _read(base / "community/ops/catlass-python-code-review/SKILL.md")
        )
        if python_rules:
            parts.append(
                "## Python 质量检查要点节选（cannbot-skills · catlass-python-code-review）\n"
                + python_rules
            )
    text = "\n\n".join(parts)
    if max_chars > 0 and len(text) > max_chars:
        text = text[:max_chars] + "\n…（检视指南已截断）"
    return text
