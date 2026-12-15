"""验证“已检视过就跳过、不重复评论”的双层幂等。"""

import pytest

from reviewer.cli import FixtureClient, run_once
from reviewer.comment import inline_marker
from reviewer.config import Config, LLMConfig
from reviewer.state import ReviewState
from tests.support import (
    REPO,
    SHA_A,
    SHA_B,
    SHA_C,
    SHA_D,
    make_payload,
    make_pr,
    write_fixture,
)


def _config(tmp_path, dry_run=False, min_severity="medium"):
    return Config(
        repo=REPO,
        report_dir=tmp_path,
        state_file=tmp_path / "state.json",
        dry_run=dry_run,
        min_severity_to_post=min_severity,
        llm=LLMConfig(),  # 无 key -> 仅规则
    )


def _payload_with_secret():
    return make_payload(
        [{"type": "new", "new_line": 3, "line_content": 'password = "hunter2secret";'}]
    )


def test_layer1_skips_same_head_sha(tmp_path):
    fixture = write_fixture(
        tmp_path / "f.json",
        [make_pr(101, SHA_A, files_payload=_payload_with_secret())],
    )
    state = ReviewState(tmp_path / "state.json")
    state.mark(REPO, 101, SHA_A)
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert run["prs"][0]["status"] == "unchanged"
    assert client.posted == []
    assert run["posted_count"] == 0
    assert run["skipped_count"] == 1


def test_layer2_existing_marker_prevents_duplicate(tmp_path):
    marker_comment = {"body": "历史评论\n<!-- npu-review sha=" + SHA_B + " -->\n"}
    fixture = write_fixture(
        tmp_path / "f.json",
        [
            make_pr(
                102,
                SHA_B,
                files_payload=_payload_with_secret(),
                comments=[marker_comment],
            )
        ],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert run["prs"][0]["status"] == "skipped_existing"
    assert client.posted == []
    assert state.get(REPO, 102)["source"] == "comment-marker"


def test_fresh_pr_posts_inline_once_then_skips_on_rerun(tmp_path):
    fixture = write_fixture(
        tmp_path / "f.json",
        [make_pr(103, SHA_C, files_payload=_payload_with_secret())],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)
    config = _config(tmp_path)

    first = run_once(config, client, state)
    assert first["prs"][0]["status"] == "reviewed"
    assert client.posted == []  # 默认不发汇总评论
    assert len(client.inline) == 1
    assert f"npu-review-inline sha={SHA_C}" in client.inline[0]["body"]
    state.save()

    # 第二次运行：状态已持久化，同一 SHA 直接跳过
    client2 = FixtureClient(fixture)
    state2 = ReviewState(tmp_path / "state.json")
    second = run_once(config, client2, state2)
    assert second["prs"][0]["status"] == "unchanged"
    assert client2.inline == []
    assert second["posted_count"] == 0


def test_review_once_skips_new_sha_by_default(tmp_path):
    state = ReviewState(tmp_path / "state.json")
    state.mark(REPO, 104, SHA_C)
    fixture = write_fixture(
        tmp_path / "f.json",
        [make_pr(104, SHA_D, files_payload=_payload_with_secret())],
    )
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert run["prs"][0]["status"] == "skipped_existing"
    assert client.inline == []
    assert client.posted == []


def test_review_every_commit_reviews_new_sha(tmp_path):
    state = ReviewState(tmp_path / "state.json")
    state.mark(REPO, 104, SHA_C)
    fixture = write_fixture(
        tmp_path / "f.json",
        [make_pr(104, SHA_D, files_payload=_payload_with_secret())],
    )
    client = FixtureClient(fixture)
    config = _config(tmp_path)
    config.review_once_per_pr = False

    run = run_once(config, client, state)

    assert run["prs"][0]["status"] == "reviewed"
    assert len(client.inline) == 1
    assert client.posted == []


def test_dry_run_does_not_post_or_mark(tmp_path):
    fixture = write_fixture(
        tmp_path / "f.json",
        [make_pr(105, SHA_D, files_payload=_payload_with_secret())],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path, dry_run=True), client, state)

    assert run["prs"][0]["status"] == "dry_run"
    assert client.posted == []
    assert state.get(REPO, 105) is None


def test_dry_run_respects_marker_without_marking_state(tmp_path):
    marker_comment = {"body": "<!-- npu-review sha=" + SHA_B + " -->"}
    fixture = write_fixture(
        tmp_path / "f.json",
        [
            make_pr(
                107,
                SHA_B,
                files_payload=_payload_with_secret(),
                comments=[marker_comment],
            )
        ],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path, dry_run=True), client, state)

    assert run["prs"][0]["status"] == "skipped_existing"
    assert client.posted == []
    assert state.get(REPO, 107) is None


def test_docs_only_pr_is_report_only(tmp_path):
    payload = make_payload(
        [{"type": "new", "new_line": 1, "line_content": "hello doc"}],
        path="docs/guide.md",
    )
    fixture = write_fixture(tmp_path / "f.json", [make_pr(108, SHA_A, files_payload=payload)])
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert run["prs"][0]["status"] == "report_only"
    assert run["report_only_count"] == 1
    assert client.posted == []
    assert state.get(REPO, 108) is not None  # 只检视一次：仅记录也要落状态


def test_info_only_report_only_by_default(tmp_path):
    payload = make_payload(
        [{"type": "new", "new_line": 1, "line_content": "int x = 1;"}],
        path="src/a.c",
    )
    fixture = write_fixture(tmp_path / "f.json", [make_pr(109, SHA_A, files_payload=payload)])
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)  # 默认 min_severity=medium：info 不评论

    assert run["prs"][0]["status"] == "report_only"
    assert run["report_only_count"] == 1
    assert client.posted == []
    assert state.get(REPO, 109) is not None


def test_info_only_summary_posted_when_enabled(tmp_path):
    payload = make_payload(
        [{"type": "new", "new_line": 1, "line_content": "int x = 1;"}],
        path="src/a.c",
    )
    fixture = write_fixture(tmp_path / "f.json", [make_pr(110, SHA_A, files_payload=payload)])
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)
    config = _config(tmp_path, min_severity="info")
    config.summary_comment = True

    run = run_once(config, client, state)

    assert run["prs"][0]["status"] == "reviewed"
    assert len(client.posted) == 1  # 汇总评论（info 全局发现无行内位置）


def _medium_payload():
    return make_payload(
        [{"type": "new", "new_line": 7, "line_content": "except: pass"}],
        path="src/a.c",
    )


def test_low_finding_is_report_only_by_default(tmp_path):
    payload = make_payload(
        [{"type": "new", "new_line": 1, "line_content": 'printf("debug");'}],
        path="src/a.c",
    )
    fixture = write_fixture(tmp_path / "f.json", [make_pr(111, SHA_A, files_payload=payload)])
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)  # 默认 medium：low 不评论

    assert run["prs"][0]["status"] == "report_only"
    assert client.inline == []
    assert client.posted == []


def test_low_finding_posts_when_threshold_low(tmp_path):
    payload = make_payload(
        [{"type": "new", "new_line": 1, "line_content": 'printf("debug");'}],
        path="src/a.c",
    )
    fixture = write_fixture(tmp_path / "f.json", [make_pr(111, SHA_A, files_payload=payload)])
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path, min_severity="low"), client, state)

    assert run["prs"][0]["status"] == "reviewed"
    assert len(client.inline) == 1
    assert client.posted == []


def test_medium_finding_posts_inline_comment(tmp_path):
    fixture = write_fixture(
        tmp_path / "f.json", [make_pr(112, SHA_A, files_payload=_medium_payload())]
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert run["prs"][0]["status"] == "reviewed"
    assert client.posted == []  # 汇总只写报告，不提交
    assert len(client.inline) == 1  # 行内评论
    assert client.inline[0]["path"] == "src/a.c"
    assert client.inline[0]["position"] == 7
    assert "npu-review-inline sha=" in client.inline[0]["body"]
    assert "行内意见" in run["prs"][0]["comment"]
    assert run["inline_total"] == 1


def test_inline_disabled_and_summary_off_is_report_only(tmp_path):
    fixture = write_fixture(
        tmp_path / "f.json", [make_pr(113, SHA_A, files_payload=_medium_payload())]
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)
    config = _config(tmp_path)
    config.inline_comments = False

    run = run_once(config, client, state)

    assert run["prs"][0]["status"] == "report_only"
    assert client.posted == []
    assert client.inline == []
    assert run["inline_total"] == 0


def test_summary_comment_enabled_posts_summary(tmp_path):
    fixture = write_fixture(
        tmp_path / "f.json", [make_pr(116, SHA_A, files_payload=_medium_payload())]
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)
    config = _config(tmp_path)
    config.summary_comment = True

    run = run_once(config, client, state)

    assert run["prs"][0]["status"] == "reviewed"
    assert len(client.posted) == 1  # 汇总评论
    assert len(client.inline) == 1  # 行内评论仍会发


def test_layer2_inline_marker_prevents_duplicate(tmp_path):
    inline_comment = {
        "body": f"历史行内\n<!-- npu-review-inline sha={SHA_B} file=src/a.c line=3 -->\n"
    }
    fixture = write_fixture(
        tmp_path / "f.json",
        [
            make_pr(
                115,
                SHA_B,
                files_payload=_payload_with_secret(),
                comments=[inline_comment],
            )
        ],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert run["prs"][0]["status"] == "skipped_existing"
    assert client.posted == []
    assert client.inline == []


def test_info_only_has_no_inline_comment(tmp_path):
    payload = make_payload(
        [{"type": "new", "new_line": 1, "line_content": "int x = 1;"}],
        path="src/a.c",
    )
    fixture = write_fixture(tmp_path / "f.json", [make_pr(114, SHA_A, files_payload=payload)])
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert run["prs"][0]["status"] == "report_only"
    assert client.posted == []
    assert client.inline == []
    assert run["inline_total"] == 0


def test_draft_pr_is_skipped_by_default(tmp_path):
    fixture = write_fixture(
        tmp_path / "f.json",
        [make_pr(106, SHA_A, draft=True, files_payload=_payload_with_secret())],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert run["prs"][0]["status"] == "draft_skipped"
    assert run["draft_count"] == 1
    assert client.posted == []


def _inline_comment(sha, file="src/a.c", line=3, disc="d1", user="bot", resolved=False, cid=1):
    return {
        "id": cid,
        "discussion_id": disc,
        "resolved": resolved,
        "comment_type": "diff_comment",
        "user": {"login": user},
        "body": f"自动检视\n{inline_marker(sha, file, line)}",
    }


@pytest.mark.parametrize(
    "title",
    [
        "[WIP] do not review",
        "(WIP) do not review",
        "WIP: do not review",
        "[Draft] do not review",
    ],
)
def test_draft_title_is_skipped_without_draft_flag(tmp_path, title):
    fixture = write_fixture(
        tmp_path / "f.json",
        [make_pr(120, SHA_A, title=title, files_payload=_payload_with_secret())],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert run["prs"][0]["status"] == "draft_skipped"
    assert run["draft_count"] == 1
    assert client.posted == []
    assert client.inline == []


def test_resolves_inline_comment_on_reply(tmp_path):
    our = _inline_comment(SHA_A, disc="d1", cid=1)
    reply = {
        "id": 2,
        "discussion_id": "d1",
        "resolved": False,
        "comment_type": "diff_comment",
        "user": {"login": "alice"},
        "body": "已修复",
    }
    fixture = write_fixture(
        tmp_path / "f.json",
        [make_pr(121, SHA_A, files_payload=_payload_with_secret(), comments=[our, reply])],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert client.resolved == [{"number": 121, "discussion_id": "d1"}]
    assert run["resolved_total"] == 1
    assert run["prs"][0]["resolved_count"] == 1
    assert run["prs"][0]["resolved"][0]["reason"] == "reply"


def test_resolves_inline_comment_when_code_changed(tmp_path):
    old, new = SHA_A, SHA_B
    our = _inline_comment(old, line=3, disc="d2", cid=1)
    compare = {
        "files": [
            {
                "filename": "src/a.c",
                "status": "modified",
                "patch": "@@ -1,5 +1,5 @@\n-x\n+y",
            }
        ]
    }
    fixture = write_fixture(
        tmp_path / "f.json",
        [
            make_pr(
                122,
                new,
                files_payload=_payload_with_secret(),
                comments=[our],
                compares={f"{old}...{new}": compare},
            )
        ],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert client.resolved == [{"number": 122, "discussion_id": "d2"}]
    assert run["resolved_total"] == 1
    assert run["prs"][0]["resolved"][0]["reason"] == "code-changed"


def test_does_not_resolve_when_code_unchanged(tmp_path):
    old, new = SHA_A, SHA_B
    our = _inline_comment(old, line=3, disc="d3", cid=1)
    compare = {
        "files": [
            {
                "filename": "src/a.c",
                "status": "modified",
                "patch": "@@ -100,3 +100,3 @@\n-x\n+y",
            }
        ]
    }
    fixture = write_fixture(
        tmp_path / "f.json",
        [
            make_pr(
                123,
                new,
                files_payload=_payload_with_secret(),
                comments=[our],
                compares={f"{old}...{new}": compare},
            )
        ],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert client.resolved == []
    assert run["resolved_total"] == 0


def test_already_resolved_comment_is_not_resolved_again(tmp_path):
    our = _inline_comment(SHA_A, disc="d4", resolved=True, cid=1)
    reply = {
        "id": 2,
        "discussion_id": "d4",
        "resolved": False,
        "user": {"login": "alice"},
        "body": "ok",
    }
    fixture = write_fixture(
        tmp_path / "f.json",
        [make_pr(124, SHA_A, files_payload=_payload_with_secret(), comments=[our, reply])],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert client.resolved == []
    assert run["resolved_total"] == 0


def test_draft_pr_does_not_resolve_comments(tmp_path):
    our = _inline_comment(SHA_A, disc="d5", cid=1)
    reply = {
        "id": 2,
        "discussion_id": "d5",
        "resolved": False,
        "user": {"login": "alice"},
        "body": "ok",
    }
    fixture = write_fixture(
        tmp_path / "f.json",
        [
            make_pr(
                125,
                SHA_A,
                title="[WIP] draft",
                files_payload=_payload_with_secret(),
                comments=[our, reply],
            )
        ],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert run["prs"][0]["status"] == "draft_skipped"
    assert client.resolved == []


def test_resolve_can_be_disabled(tmp_path):
    our = _inline_comment(SHA_A, disc="d6", cid=1)
    reply = {
        "id": 2,
        "discussion_id": "d6",
        "resolved": False,
        "user": {"login": "alice"},
        "body": "ok",
    }
    fixture = write_fixture(
        tmp_path / "f.json",
        [make_pr(126, SHA_A, files_payload=_payload_with_secret(), comments=[our, reply])],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)
    config = _config(tmp_path)
    config.resolve_comments = False

    run = run_once(config, client, state)

    assert client.resolved == []
    assert run["resolved_total"] == 0


def _existing_inline_comments(count, sha=SHA_C):
    return [
        _inline_comment(sha, file="src/a.c", line=3, disc=f"disc{i}", cid=i + 1)
        for i in range(count)
    ]


def test_pr_at_comment_limit_is_skipped(tmp_path):
    comments = _existing_inline_comments(3, sha=SHA_C)
    fixture = write_fixture(
        tmp_path / "f.json",
        [
            make_pr(
                130,
                SHA_A,
                files_payload=_payload_with_secret(),
                comments=comments,
                compares={f"{SHA_C}...{SHA_A}": {"files": []}},
            )
        ],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert run["prs"][0]["status"] == "comment_limit"
    assert run["comment_limit_count"] == 1
    assert client.inline == []
    assert client.posted == []
    assert state.get(REPO, 130) is None


def test_new_comments_limited_to_remaining_budget(tmp_path):
    comments = _existing_inline_comments(2, sha=SHA_C)
    payload = make_payload(
        [
            {"type": "new", "new_line": 2, "line_content": 'password = "hunter2secret";'},
            {"type": "new", "new_line": 3, "line_content": 'secret = "abcdef123456";'},
            {"type": "new", "new_line": 4, "line_content": 'printf("debug");'},
        ],
        path="src/a.c",
    )
    fixture = write_fixture(
        tmp_path / "f.json",
        [
            make_pr(
                131,
                SHA_A,
                files_payload=payload,
                comments=comments,
                compares={f"{SHA_C}...{SHA_A}": {"files": []}},
            )
        ],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)
    config = _config(tmp_path)
    config.review_once_per_pr = False  # 允许已有评论的 PR 继续检视以测试额度

    run = run_once(config, client, state)

    assert run["prs"][0]["status"] == "reviewed"
    assert len(client.inline) == 1  # 3 - 2 = 剩余 1 条额度
    assert run["inline_total"] == 1


def test_comment_limit_can_be_configured(tmp_path):
    comments = _existing_inline_comments(2, sha=SHA_C)
    fixture = write_fixture(
        tmp_path / "f.json",
        [
            make_pr(
                132,
                SHA_A,
                files_payload=_payload_with_secret(),
                comments=comments,
                compares={f"{SHA_C}...{SHA_A}": {"files": []}},
            )
        ],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)
    config = _config(tmp_path)
    config.max_comments_per_pr = 2

    run = run_once(config, client, state)

    assert run["prs"][0]["status"] == "comment_limit"
    assert client.inline == []


def test_comment_limit_still_resolves_replies(tmp_path):
    comments = _existing_inline_comments(3, sha=SHA_A)
    comments.append(
        {
            "id": 99,
            "discussion_id": "disc0",
            "resolved": False,
            "user": {"login": "alice"},
            "body": "fixed",
        }
    )
    fixture = write_fixture(
        tmp_path / "f.json",
        [make_pr(133, SHA_A, files_payload=_payload_with_secret(), comments=comments)],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert run["prs"][0]["status"] == "comment_limit"
    assert client.resolved == [{"number": 133, "discussion_id": "disc0"}]
    assert run["resolved_total"] == 1
    assert client.inline == []


def test_review_once_skips_pr_with_existing_comments_and_no_state(tmp_path):
    our = _inline_comment(SHA_A, disc="d7", cid=1)
    fixture = write_fixture(
        tmp_path / "f.json",
        [make_pr(134, SHA_A, files_payload=_payload_with_secret(), comments=[our])],
    )
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    run = run_once(_config(tmp_path), client, state)

    assert run["prs"][0]["status"] == "skipped_existing"
    assert client.inline == []
    assert state.has_reviewed(REPO, 134) is True  # 回填状态，后续不再重复检视


def test_report_only_marks_state_so_next_run_skips(tmp_path):
    payload = make_payload(
        [{"type": "new", "new_line": 1, "line_content": "int x = 1;"}],
        path="src/a.c",
    )
    fixture = write_fixture(tmp_path / "f.json", [make_pr(135, SHA_A, files_payload=payload)])
    state = ReviewState(tmp_path / "state.json")
    client = FixtureClient(fixture)

    first = run_once(_config(tmp_path), client, state)
    assert first["prs"][0]["status"] == "report_only"
    state.save()

    state2 = ReviewState(tmp_path / "state.json")
    client2 = FixtureClient(fixture)
    second = run_once(_config(tmp_path), client2, state2)
    assert second["prs"][0]["status"] == "unchanged"
    assert second["reviewed_count"] == 0
