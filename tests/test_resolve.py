from reviewer.comment import inline_marker
from reviewer.gitcode import CommandResult
from reviewer.resolve import (
    compare_file_changed,
    parse_inline_marker,
    patch_touches_line,
    resolve_stale_comments,
)

OLD = "a" * 40
NEW = "b" * 40


class FakeClient:
    def __init__(self, compare=None, resolve_ok=True):
        self.compare = compare or {}
        self.resolve_ok = resolve_ok
        self.compare_calls = []
        self.resolve_calls = []

    def get_compare(self, base_sha, head_sha):
        self.compare_calls.append((base_sha, head_sha))
        data = self.compare.get((base_sha, head_sha))
        if data is None:
            raise RuntimeError("compare failed")
        return data

    def resolve_comment(self, number, discussion_id):
        self.resolve_calls.append((number, discussion_id))
        if self.resolve_ok:
            return CommandResult(ok=True, stdout="ok", stderr="", returncode=0)
        return CommandResult(ok=False, stdout="", stderr="boom", returncode=1)


def our_comment(sha=OLD, file="src/a.c", line=3, disc="d1", user="bot", resolved=False, cid=1):
    return {
        "id": cid,
        "discussion_id": disc,
        "resolved": resolved,
        "comment_type": "diff_comment",
        "user": {"login": user},
        "body": (
            "🤖 **自动检视 · 中等**\n\n"
            "发现了一个空指针风险\n\n"
            "建议：增加判空\n\n"
            "<sub>AI · llm-review</sub>\n"
            f"{inline_marker(sha, file, line)}"
        ),
    }


def test_parse_inline_marker():
    marker = parse_inline_marker(our_comment()["body"])
    assert marker == {"sha": OLD, "file": "src/a.c", "line": 3}
    assert parse_inline_marker("no marker") is None


def test_patch_touches_line():
    patch = "@@ -291,7 +291,7 @@ class Foo\n context\n-old\n+new\n"
    assert patch_touches_line(patch, 294) is True
    assert patch_touches_line(patch, 297) is True  # 上下文行
    assert patch_touches_line(patch, 100) is False
    assert patch_touches_line("@@ -10,3 +10,0 @@\n-a\n-b\n-c\n", 11) is True
    assert patch_touches_line("", 5) is True


def test_compare_file_changed():
    data = {
        "files": [
            {
                "filename": "src/a.c",
                "status": "modified",
                "patch": "@@ -1,5 +1,5 @@\n-x\n+y",
            }
        ]
    }
    assert compare_file_changed(data, "src/a.c", 3) is True
    assert compare_file_changed(data, "src/a.c", 50) is False
    assert compare_file_changed(data, "src/other.c", 3) is False
    removed = {"files": [{"filename": "src/a.c", "status": "removed"}]}
    assert compare_file_changed(removed, "src/a.c", 3) is True


def test_resolve_on_reply():
    comments = [
        our_comment(disc="d1"),
        {
            "id": 2,
            "discussion_id": "d1",
            "user": {"login": "alice"},
            "body": "已修复",
            "resolved": False,
        },
    ]
    client = FakeClient()
    resolved, warnings = resolve_stale_comments(client, 10, OLD, comments, {})
    assert len(resolved) == 1
    assert resolved[0]["reason"] == "reply"
    assert resolved[0]["summary"] == "发现了一个空指针风险"
    assert resolved[0]["severity"] == "medium"
    assert resolved[0]["engine"] == "AI"
    assert resolved[0]["rule"] == "llm-review"
    assert resolved[0]["comment_id"] == 1
    assert resolved[0]["file"] == "src/a.c"
    assert resolved[0]["line"] == 3
    assert client.resolve_calls == [(10, "d1")]
    assert warnings == []


def test_resolve_on_code_change():
    compare = {
        (OLD, NEW): {
            "files": [
                {
                    "filename": "src/a.c",
                    "status": "modified",
                    "patch": "@@ -1,6 +1,6 @@\n-a\n+b",
                }
            ]
        }
    }
    client = FakeClient(compare=compare)
    resolved, warnings = resolve_stale_comments(client, 10, NEW, [our_comment()], {})
    assert len(resolved) == 1
    assert resolved[0]["reason"] == "code-changed"
    assert client.resolve_calls == [(10, "d1")]
    assert client.compare_calls == [(OLD, NEW)]


def test_no_resolve_when_code_not_touched():
    compare = {
        (OLD, NEW): {
            "files": [
                {
                    "filename": "src/a.c",
                    "status": "modified",
                    "patch": "@@ -100,3 +100,3 @@\n-a\n+b",
                }
            ]
        }
    }
    client = FakeClient(compare=compare)
    resolved, warnings = resolve_stale_comments(client, 10, NEW, [our_comment()], {})
    assert resolved == []
    assert client.resolve_calls == []
    assert warnings == []


def test_already_resolved_is_skipped():
    comments = [
        our_comment(resolved=True),
        {"id": 2, "discussion_id": "d1", "user": {"login": "alice"}, "body": "ok"},
    ]
    client = FakeClient()
    resolved, warnings = resolve_stale_comments(client, 10, OLD, comments, {})
    assert resolved == []
    assert client.resolve_calls == []


def test_dry_run_does_not_call_resolve():
    comments = [
        our_comment(),
        {"id": 2, "discussion_id": "d1", "user": {"login": "alice"}, "body": "ok"},
    ]
    client = FakeClient()
    resolved, warnings = resolve_stale_comments(client, 10, OLD, comments, {}, dry_run=True)
    assert len(resolved) == 1
    assert client.resolve_calls == []


def test_resolve_failure_produces_warning():
    comments = [
        our_comment(),
        {"id": 2, "discussion_id": "d1", "user": {"login": "alice"}, "body": "ok"},
    ]
    client = FakeClient(resolve_ok=False)
    resolved, warnings = resolve_stale_comments(client, 10, OLD, comments, {})
    assert resolved == []
    assert warnings and "标记已解决失败" in warnings[0]


def test_compare_error_produces_warning():
    client = FakeClient()  # no compare data -> raises
    resolved, warnings = resolve_stale_comments(client, 10, NEW, [our_comment()], {})
    assert resolved == []
    assert warnings and "比较" in warnings[0]
