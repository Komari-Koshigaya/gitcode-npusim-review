from reviewer.skills import build_review_guide


def test_build_review_guide_builtin():
    guide = build_review_guide(None)
    assert "置信度" in guide
    assert "high" in guide and "medium" in guide
    assert "style" in guide
    assert "diff" in guide


def test_build_review_guide_with_official_excerpts(tmp_path):
    (tmp_path / "ops" / "ops-simulator").mkdir(parents=True)
    (tmp_path / "ops" / "ascendc-code-review" / "core").mkdir(parents=True)
    (tmp_path / "community" / "ops" / "catlass-python-code-review").mkdir(parents=True)
    (tmp_path / "ops" / "ops-simulator" / "SKILL.md").write_text(
        "# 概述\n## 概述\nnpusim record/report 业务说明。\n## 性能分析\nsummary.json 指标说明。\n",
        encoding="utf-8",
    )
    (tmp_path / "ops" / "ascendc-code-review" / "core" / "methodology.md").write_text(
        "## 假设检验流程\n证据驱动，置信度。\n## 置信度分级标准\nHIGH 80%+。\n",
        encoding="utf-8",
    )
    (tmp_path / "community" / "ops" / "catlass-python-code-review" / "SKILL.md").write_text(
        "### B. 调试残留\nB1 print 残留。\n### C. 死代码\nC1 未引用。\n### F. 资源与确定性\nF3 泄漏。\n",
        encoding="utf-8",
    )

    guide = build_review_guide(str(tmp_path))

    assert "npusim record/report 业务说明" in guide
    assert "证据驱动" in guide
    assert "B1 print 残留" in guide
    assert "F3 泄漏" in guide
