import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills" / "mimi"))
import memlayer as m


@pytest.fixture
def root(tmp_path):
    m.init(tmp_path)
    return tmp_path


def map_line(root, name):
    return next(line for line in m.read(root / m.MAP).splitlines() if f"`mimi/{name}`" in line)


def test_block_without_import_is_flagged_and_repaired(root):
    m.save(root / "CLAUDE.md", f"# Mine\n{m.START}\nkeep this line\n{m.END}\n")
    m.save(root / "AGENTS.md", f"{m.START}\n")
    assert [p.split(":")[0] for p in m.check(root)] == ["CLAUDE.md", "AGENTS.md"]
    m.init(root)
    assert m.check(root) == []
    assert "# Mine\n" in m.read(root / "CLAUDE.md") and "keep this line\n" in m.read(root / "CLAUDE.md")
    assert m.read(root / "AGENTS.md") == m.POINTER


def test_map_that_lost_the_state_import_is_flagged(root):
    m.save(root / m.MAP, m.read(root / m.MAP).replace("@STATE.md\n", ""))
    assert any("does not import @STATE.md" in p for p in m.check(root))


def test_empty_state_is_flagged(root):
    m.save(root / m.STATE, "# State\n")
    assert m.check(root) == [f"{m.STATE}: empty, so a session starts without the current state"]


def test_deleted_stores_are_flagged(root):
    (root / m.ISSUES).unlink()
    (root / m.DECISIONS).unlink()
    m.index(root)
    assert m.check(root) == [f"{m.ISSUES}: missing, run init", f"{m.DECISIONS}: missing, run init"]


def test_file_holding_only_a_code_block_is_not_empty(root):
    m.save(root / "mimi/memory/external.md", "# External\nLast verified: 2026-01-01\n```\nport=5433\n```\n")
    m.index(root)
    assert "empty" not in map_line(root, "memory/external.md")


def test_index_leaves_fenced_examples_alone(root):
    example = "```\n- Example → `mimi/memory/external.md` — contains: x\n```\n"
    m.save(root / m.MAP, m.read(root / m.MAP) + example)
    m.index(root)
    assert m.read(root / m.MAP).endswith(example)


def test_ignore_file_without_final_newline_is_fine(root):
    (root / "mimi/.ignore").write_text("!*")
    assert m.check(root) == []


def test_issue_may_have_sub_headings(root):
    m.save(root / m.ISSUES, "# Issues\n## ISS-1 — x\nSymptom: a\n### Root cause\nCause: b\n## Notes\nCause: c\n## ISS-2 — y\nSymptom: d\n")
    m.index(root)
    assert m.check(root) == [f"{m.ISSUES}: 'ISS-2 — y' needs Symptom: and Cause:"]


def opened(root, command, cwd=None):
    return sorted(m.shell_reads(command, str(cwd or root), root))


def test_shell_reads_are_counted(root):
    issues, note = m.ISSUES, "mimi/memory/external.md"
    assert opened(root, f"cat {issues} 2>/dev/null | head -5; grep -n x '{note}'") == [issues, note]
    assert opened(root, f'sed -n 1,40p "{(root / note).as_posix()}"') == [note]
    assert opened(root, "cd mimi && cat ISSUES.md") == [issues]
    assert opened(root, "cat mimi/ISSUES.md", root / "docs") == []
    assert opened(root, "cat ../mimi/ISSUES.md", root / "docs") == [issues]
    assert opened(root, "grep -rn boom mimi/") == [m.SEARCHED]
    assert opened(root, "Get-Content mimi\\ISSUES.md") == [issues]


def test_shell_writes_and_mentions_are_not_reads(root):
    assert opened(root, "echo done >> mimi/ISSUES.md") == []
    assert opened(root, "sed -i 's/a/b/' mimi/ISSUES.md") == []
    assert opened(root, "cat > mimi/ISSUES.md <<'E'\ncat mimi/decisions.md\nE") == []
    assert opened(root, "ls mimi/ISSUES.md") == []
    assert opened(root, "cat sub/mimi/ISSUES.md") == []


def test_failed_reads_and_reads_while_closing_do_not_count(root, tmp_path_factory):
    def use(i, name, **args):
        return {"type": "assistant", "cwd": str(root), "message": {"id": f"m{i}", "content": [{"type": "tool_use", "id": f"t{i}", "name": name, "input": args}]}}

    def user(content):
        return {"type": "user", "timestamp": "2026-01-01T00:00:00Z", "message": {"content": content}}

    issues, decisions = str(root / m.ISSUES), str(root / m.DECISIONS)
    log = tmp_path_factory.mktemp("log") / "s.jsonl"
    log.write_text("\n".join(json.dumps(e) for e in [
        user("fix it"),
        use(1, "Read", file_path=issues),
        user([{"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": "no such file"}]),
        use(2, "Bash", command="cat mimi/decisions.md"),
        use(3, "Skill", skill="mimi-close"),
        use(4, "Read", file_path=issues),
        user("one more thing"),
        use(5, "Grep", pattern="x", path=str(root / "mimi")),
    ]), encoding="utf-8")
    assert dict(m.session(log, root)["reads"]) == {m.DECISIONS: 1, m.SEARCHED: 1}
