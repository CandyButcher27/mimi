import json
import shutil
import subprocess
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


def sub_project(root, rel):
    m.init(root / rel)


def test_index_lists_sub_projects_until_they_are_gone(root):
    for rel in ("web", "libs/core", "web/inner", "node_modules/dep", ".worktrees/web", "mimi-tool", "a/b/c/d"):
        sub_project(root, rel)
    assert f"{m.MAP}: index lines are stale, run index" in m.check(root)
    m.index(root)
    text = m.read(root / m.MAP)
    assert [line for line in text.splitlines() if line.startswith("- `") and line.endswith("/`")] == ["- `libs/core/`", "- `mimi-tool/`", "- `web/`"]
    assert m.check(root) == [] and not m.index(root)
    shutil.rmtree(root / "libs")
    m.index(root)
    assert "libs/core" not in m.read(root / m.MAP)


def test_project_folder_named_mimi_is_listed(root):
    sub_project(root, "tools/mimi")
    m.index(root)
    assert "- `tools/mimi/`" in m.read(root / m.MAP)


def test_index_adds_the_search_rule_to_an_older_map(root):
    older = m.AUTO.sub("", m.read(root / m.MAP)).replace("### What to write", "My own line.\n\n### What to write")
    m.save(root / m.MAP, older)
    assert m.index(root) and not m.index(root)
    text = m.read(root / m.MAP)
    assert m.AUTO.sub("", text) == older
    assert text.index("My own line.") < text.index("search all of memory") < text.index("### What to write")


def test_generated_text_does_not_count_against_the_cap(root):
    m.index(root)
    room = m.AUTOLOAD_CAP - m.autoload(root) + sum(len(b.encode()) for b in m.AUTO.findall(m.read(root / m.MAP)))
    m.save(root / "CLAUDE.md", m.read(root / "CLAUDE.md") + "x" * room)
    assert m.check(root) == []
    m.save(root / "CLAUDE.md", m.read(root / "CLAUDE.md") + "x" * 200)
    assert any("load into every session" in p for p in m.check(root))


def test_superseded_decisions_leave_the_map(root):
    m.save(root / m.DECISIONS, """# Decisions
## DEC-1 — Redis cache
Superseded by DEC-4.
Why: x
## DEC-2 — Superseded by DEC-4
## DEC-3 — Peek layout (superseded)
## DEC-4 — Postgres cache
Rejected: Redis, superseded by this entry
## DEC-5 — Keep both clients (results part superseded by DEC-6)
Superseded by DEC-6 for the saved copy only.
""")
    m.index(root)
    assert map_line(root, "decisions.md").endswith(
        "contains: DEC-4 — Postgres cache; DEC-5 — Keep both clients (results part superseded by DEC-6)")


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout


def test_local_init_keeps_the_import_out_of_git(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / "CLAUDE.md").write_text("# Public rules\n", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text("# Public rules\n", encoding="utf-8")
    m.init(tmp_path, local=True)
    assert m.read(tmp_path / "CLAUDE.md") == m.read(tmp_path / "AGENTS.md") == "# Public rules\n"
    assert m.read(tmp_path / m.LOCAL_FILE) == m.POINTER
    assert git(tmp_path, "status", "--short").split() == ["??", "AGENTS.md", "??", "CLAUDE.md"]
    assert m.check(tmp_path) == [] and m.init(tmp_path) == [] and m.init(tmp_path, local=True) == []
    assert m.autoload(tmp_path) >= len("# Public rules\n") + len(m.POINTER)


def test_local_init_works_outside_git(tmp_path):
    m.init(tmp_path, local=True)
    assert m.check(tmp_path) == [] and not (tmp_path / "CLAUDE.md").exists()


def test_profile_is_added_once_to_installed_agents_only(tmp_path, monkeypatch):
    monkeypatch.setattr(m.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".claude/CLAUDE.md").write_bytes(b"# Mine\r\nrule\r\n")
    assert len(m.profile()) == 3
    assert (tmp_path / ".claude/CLAUDE.md").read_bytes().startswith(b"# Mine\r\nrule\r\n\r\n<!-- mimi:profile:start -->\r\n")
    assert "@~/.mimi/PROFILE.md" in m.read(tmp_path / ".codex/AGENTS.md")
    assert not (tmp_path / ".gemini").exists()
    m.save(tmp_path / ".mimi/PROFILE.md", "# How I work\n- uv, never pip (told 2026-01-01)\n")
    assert m.profile() == [] and "uv, never pip" in m.read(tmp_path / ".mimi/PROFILE.md")


def test_long_profile_is_flagged(root, tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setattr(m.Path, "home", lambda: home)
    assert m.check(root) == []
    (home / ".mimi").mkdir()
    m.save(home / ".mimi/PROFILE.md", "x\n" * 41)
    assert m.check(root) == ["~/.mimi/PROFILE.md: 41 lines, cap 40"]


def test_block_without_end_marker_does_not_swallow_the_users_lines(root):
    text = m.read(root / m.MAP).replace(f"{m.AUTO_END}\n", "").replace("### What to write", "My own line.\n\n### What to write")
    m.save(root / m.MAP, text)
    m.index(root)
    m.index(root)
    assert "My own line." in m.read(root / m.MAP) and m.check(root) == []


def test_import_written_by_hand_in_the_local_file_counts(tmp_path):
    m.init(tmp_path, local=True)
    m.save(tmp_path / m.LOCAL_FILE, f"# Mine\n@{m.MAP}\n")
    m.save(tmp_path / "CLAUDE.md", "# Public rules\n")
    assert m.check(tmp_path) == [] and m.init(tmp_path) == []
    assert m.read(tmp_path / "CLAUDE.md") == "# Public rules\n"


def test_profile_keeps_the_opencode_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(m.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    (tmp_path / ".claude").mkdir()
    own = tmp_path / ".config/opencode/AGENTS.md"
    own.parent.mkdir(parents=True)
    m.profile()
    assert not own.exists()
    m.save(own, "# Mine\n")
    m.profile()
    assert m.PROFILE_START in m.read(own)


def test_sub_project_memory_is_in_time_late_or_not_seen(root, tmp_path_factory):
    for rel in ("web", "api", "cli"):
        sub_project(root, rel)

    def use(i, name, **args):
        return {"type": "assistant", "cwd": str(root), "message": {"id": f"m{i}", "content": [{"type": "tool_use", "id": f"t{i}", "name": name, "input": args}]}}

    def loaded(rel):
        return {"type": "attachment", "attachment": {"type": "nested_memory", "path": str(root / rel / m.MAP)}}

    log = tmp_path_factory.mktemp("log") / "s.jsonl"
    log.write_text("\n".join(json.dumps(e) for e in [
        {"type": "user", "timestamp": "2026-01-01T00:00:00Z", "message": {"content": "go"}},
        use(1, "Read", file_path=str(root / "web/a.py")),
        loaded("web"),
        use(2, "Bash", command="cd web && ls && pytest | tail"),
        use(3, "Edit", file_path=str(root / "web/a.py")),
        use(4, "Bash", command="cd api && ls"),
        use(5, "Bash", command="python api/run.py"),
        use(6, "Bash", command="cat api/mimi/MIMI.md"),
        use(7, "Bash", command="cd api; pytest"),
        use(20, "Bash", command="for d in cli api; do echo $d; done; which cli"),
        use(8, "Bash", command="cat cli/mimi/MIMI.md"),
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t8", "is_error": True, "content": "no"}]}},
        use(9, "Bash", command="ls cli/"),
        use(10, "Bash", command="cd cli && echo x > mimi/STATE.md"),
        use(11, "Write", file_path=str(root / "cli/b.py")),
        use(12, "Grep", pattern="x", path=str(root / "cli")),
    ]), encoding="utf-8")
    assert m.session(log, root, ["api", "cli", "web"])["subs"] == {"web": 1, "api": 2, "cli": None}


def write_rules(root, rules):
    m.save(root / "CLAUDE.md", rules + "\n" + m.POINTER)
    return [p for p in m.check(root) if p.startswith("CLAUDE.md")]


def test_rules_that_name_missing_files_or_scripts_are_flagged(root):
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "pkg/eval").mkdir(parents=True)
    m.save(root / "pkg/eval/run.py", "")
    m.save(root / "package.json", '{"scripts": {"test": "x"}}')
    good = "Run `python pkg/eval/run.py --out reports/a.md` and `npm run test`. `eval/run.py` is the entry. See https://x.com/a/b.md, ~/notes/a.md, data/<name>/b.py"
    assert write_rules(root, good) == []
    assert write_rules(root, "Use `pkg/gone.py`, then `npm run lint`.") == [
        "CLAUDE.md: names pkg/gone.py, which does not exist", "CLAUDE.md: names the script `lint`, which no package.json has"]


def test_long_rules_are_flagged_and_the_memory_block_does_not_count(root):
    assert write_rules(root, "rule\n\n" * m.RULES_CAP) == []
    assert "81 lines of rules" in write_rules(root, "rule\n" * (m.RULES_CAP + 1))[0]


def test_a_plugin_copy_writes_a_path_that_survives_updates(tmp_path, monkeypatch):
    home, plugin = tmp_path / "home", tmp_path / "home/.claude/plugins/cache/x/x/1.0.0/skills/mimi"
    shutil.copytree(m.HERE, plugin)
    monkeypatch.setattr(m.Path, "home", lambda: home)
    monkeypatch.setattr(m, "HERE", plugin)
    monkeypatch.setattr(m, "TEMPLATES", plugin / "templates")
    project = tmp_path / "project"
    project.mkdir()
    m.init(project)
    assert "$HOME/.mimi/bin/memlayer.py" in m.read(project / m.MAP) and "1.0.0" not in m.read(project / m.MAP)
    copy = home / ".mimi/bin/memlayer.py"
    assert subprocess.run([sys.executable, str(copy), "check", str(project)]).returncode in (0, 1)
    assert m.read(copy) == m.read(plugin / "memlayer.py")
