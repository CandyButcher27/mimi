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
