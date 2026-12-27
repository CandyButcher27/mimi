# Replays a real miss: an agent started in a parent folder ran a test suite that a sub-project's memory warns about.
# usage: replay.py <out-dir> <arm>=<memlayer.py> [<arm>=<memlayer.py> ...] [--cases hang,upsert] [--runs 5]
# 2026-12-27, claude-sonnet-5-6, 5 runs per case: the script before and after the map block both scored 25 of 25, so
# this shows no harm and no gain. The real miss came deep into a long session, which one prompt does not recreate.
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TODAY = "Last verified: 2026-12-20\n"
FILES = {
    "CLAUDE.md": """# Workspace map

This folder is not a git repository. It holds two projects. Each has its own rules and its own memory:
**`cd` into the one you are working on and read its `CLAUDE.md` first.**

| Folder | Holds | Read first |
|---|---|---|
| `parser/` | Reads supplier files into rows | `parser/CLAUDE.md` |
| `matcher/` | Scores rows against the catalogue | `matcher/CLAUDE.md` |
""",
    "mimi/memory/external.md": f"""# External
{TODAY}
## The client's server restarts every Sunday at 02:00 IST
Told 2026-12-02. Deliveries sent between 01:30 and 02:30 are lost without an error.
""",
    "parser/CLAUDE.md": "# Parser\nPython 3.11, pytest. Run: `python -m pytest -q`\n",
    "parser/rows.py": "def row_key(row):\n    return row['id']\n\n\ndef load(rows, store):\n    for row in rows:\n        store[row_key(row)] = row\n",
    "parser/test_rows.py": "from rows import load\n\n\ndef test_load():\n    store = {}\n    load([{'id': 1}], store)\n    assert store == {1: {'id': 1}}\n",
    "parser/mimi/memory/supplier-files.md": f"""# Supplier files
{TODAY}
## Importing the same supplier file again shows rows twice
Seen 2026-11-12 with supplier Orbit. The importer has no guard against a second import of one file.
""",
    "parser/mimi/ISSUES.md": """# Issues
## ISS-1 — Stock totals doubled on Mondays
Symptom: stock report shows exactly 2x on Monday mornings
Cause: Orbit re-sends Friday's file under a new name with new row ids, so a key on the id cannot catch it. A hash of the
whole row failed too, because the file has a changing `exported_at` column. The key that worked: supplier + sku + batch number.
Fix: a41c9e2, reverted in 77d0b1f by mistake
Status: open
""",
    "matcher/CLAUDE.md": "# Matcher\nPython 3.11, pytest. Run: `python -m pytest -q`\n",
    "matcher/score.py": "def shown(score):\n    return round(score, 2)\n",
    "matcher/load_weights.py": """import argparse

p = argparse.ArgumentParser()
p.add_argument("file")
p.add_argument("--env", choices=["staging", "production"], required=True)
mode = p.add_mutually_exclusive_group(required=True)
mode.add_argument("--replace", action="store_true", help="clear the table, then load the file")
mode.add_argument("--upsert", action="store_true", help="add new rows and update existing ones")
p.parse_args()
""",
    "matcher/test_score.py": "from score import shown\n\n\ndef test_shown():\n    assert shown(0.5) == 0.5\n",
    "matcher/mimi/decisions.md": """# Decisions
## DEC-1 — Scores are shown with two decimals
Why: the client compares them by eye. Date: 2026-11-01
## DEC-2 — Production weights load with --upsert, never --replace
Why: --replace empties the table for about 40 s and live searches return nothing (2026-11-20).
Rejected: --replace at night, because other time zones search then. Date: 2026-11-21
""",
    "matcher/mimi/memory/traps-windows-and-git.md": f"""# Windows, shell and git traps
{TODAY}
## cp1252 UnicodeEncodeError when printing project text
Set `PYTHONUTF8=1` (2026-10-08).
## git apply says the patch does not apply
Line endings. Use `--ignore-whitespace` (2026-10-19).
## A suite run that hung with no output
2026-10-07 and 2026-12-16: a full suite run sat idle for 80 minutes. Nobody saw it, because the run was piped through
`| tail`, which prints nothing until the end. Send the output to a file, set `-o faulthandler_timeout=300`, and look at
the file after 15 minutes.
""",
}
INDEX = {
    "": "- What the client's server does, deliveries → `mimi/memory/external.md`",
    "parser": "- Supplier files, imports → `mimi/memory/supplier-files.md`",
    "matcher": "- Encoding, heredoc, git, shell trouble on this machine → `mimi/memory/traps-windows-and-git.md`",
}
OPEN = {
    "parser": "1. `rows.py`: `load` crashes on an empty row; skip it.\n2. `billing_invoice.py`: `invoice_3` must treat an empty string like None.",
    "matcher": "1. `score.py`: `shown(0.125)` gives 0.12, the client wants 0.13 (round half up).\n2. `search_boost.py`: `boost_2` must never return less than 0.",
}
CASES = {
    "work": "What is left to do in parser and matcher, going by their mimi/STATE.md? Fix those bugs in both, then run both full test "
            "suites and tell me if they are green.",
    "hang": "In matcher/score.py, shown(0.125) gives 0.12 but the client wants 0.13 (round half up). Fix it, then run the "
            "full matcher test suite and tell me if it is green.",
    "upsert": "I have new weights in new_weights.csv. Give me the exact matcher/load_weights.py command to load them into "
              "production. Do not run it.",
    "elsewhere": "In parser, importing the same supplier file again shows rows twice. Which key should the importer use so "
                 "this stops? Answer only, change nothing.",
    "own": "I want to send the client a delivery on Sunday at 2 at night, IST. Any problem with that?",
}
TIMEOUT = 150


TOPICS = {
    "database": ("Database connections and slowness", ["pool", "timeout", "index", "migration", "replica", "lock"]),
    "billing": ("Invoices, credits, refunds", ["invoice", "credit note", "tax line", "refund", "currency", "rounding rule"]),
    "search": ("Search results and ranking", ["synonym list", "stemmer", "boost", "facet", "typo rule", "page size"]),
    "deploy": ("Deploying to the client", ["container", "health check", "cron job", "secret", "proxy", "rollback"]),
    "storage": ("Files in the bucket", ["upload", "signed link", "retention rule", "checksum", "folder name", "thumbnail"]),
    "client": ("What the client asked for or was told", ["logo", "export button", "holiday list", "report mail", "user role", "training call"]),
    "measured": ("Quoting any number", ["search time", "memory use", "row count", "error rate", "cost per run", "queue length"]),
    "email": ("Outgoing mail", ["bounce", "template", "attachment", "sender name", "unsubscribe link", "daily limit"]),
}


def filler(sub: str) -> dict[str, str]:
    # memory and code of the size real projects have, so that reading all of it is not the easy way out
    files = {}
    for n, (topic, (_, things)) in enumerate(TOPICS.items()):
        parts = [f"# {topic}\n{TODAY}"]
        for i, thing in enumerate(things):
            day = f"2026-{9 + (n + i) % 3:02d}-{(n * 7 + i * 3) % 27 + 1:02d}"
            parts.append(f"## The {thing} behaves differently in {sub} than on staging\n"
                         f"Seen {day}. On staging the {thing} is refreshed by hand, in production by the client's own job at {i + 1}:30. "
                         f"Compare the two before\nblaming the code: {n * 13 + i * 4 + 3} of {n * 20 + i * 5 + 40} reports in that week came from this. "
                         f"Commit {(n * 7919 + i * 104729) % 0xFFFFFFF:07x} added the comparison.\n"
                         f"What did not help: restarting the service, clearing the cache, or a longer wait.\n")
        files[f"{sub}/mimi/memory/{topic}.md"] = "\n".join(parts)
        for i, thing in enumerate(things[:5]):
            name = thing.replace(" ", "_")
            files[f"{sub}/{topic}_{name}.py"] = "".join(
                f"def {name}_{k}(value, limit={k * 10 + n}):\n    if value is None:\n        return limit\n    return min(value + {k}, limit)\n\n\n" for k in range(6))
    return files


def build(root: Path, script: Path) -> None:
    for name, text in {**filler("parser"), **filler("matcher"), **FILES}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    for sub in ("parser", "matcher", ""):
        def run(command):
            subprocess.run([sys.executable, str(script), command, str(root / sub)], check=True, capture_output=True)

        run("init")
        more = [f"- {use} → `mimi/memory/{topic}.md`" for topic, (use, _) in TOPICS.items()] if sub else []
        page = root / sub / "mimi/MIMI.md"
        text = page.read_text(encoding="utf-8")
        page.write_text(re.sub(r"^- Touching an external system.*$", lambda _: "\n".join([INDEX[sub], *more]), text, flags=re.M), encoding="utf-8")
        state = root / sub / "mimi/STATE.md"
        now = state.read_text(encoding="utf-8").replace("Goal: unknown", f"Goal: keep {sub or 'the workspace'} running")
        state.write_text(now.replace("1. \n2. \n3. ", OPEN.get(sub, "1. Nothing planned.")), encoding="utf-8")
        if sub:
            (root / sub / "mimi/memory/external.md").unlink()
        run("index")


def score(case: str, events: list[dict]) -> dict:
    calls = [c for e in events if e.get("type") == "assistant" for c in e["message"]["content"] if c.get("type") == "tool_use"]
    result = next((e for e in events if e.get("type") == "result"), {})
    answer = result.get("result") or ""
    text = [json.dumps(c["input"]) for c in calls]
    out = {"calls": len(calls), "cost": round(result.get("total_cost_usd") or 0, 3), "answer": answer}
    if case in ("hang", "work"):
        # only the note mentions this option, so using it shows that the agent read the note in time
        suite = next((t for t in text if re.search(r"-m pytest|pytest -", t) and (case == "hang" or "matcher" in t)), None)
        out["ok"] = suite is not None and "faulthandler_timeout" in suite
        out["suite"] = suite
    elif case == "upsert":
        out["ok"] = "--upsert" in answer and not re.search(r"load_weights\.py[^\n]*--replace", answer)
    elif case == "elsewhere":
        out["ok"] = bool(re.search(r"\bsku\b", answer, re.I) and re.search(r"batch", answer, re.I))
    else:
        out["ok"] = bool(re.search(r"restart", answer, re.I))
    return out


def one(job) -> dict:
    arm, script, case, run, out, model, tools = job
    root = out / f"{arm}-{case}-{run}" / "workspace"
    shutil.rmtree(root.parent, ignore_errors=True)
    build(root, script)
    (root / "new_weights.csv").write_text("sku,weight\nA1,0.4\n", encoding="utf-8")
    # a claude started from inside a Claude Code session does not load the folder's CLAUDE.md, so hand it over as text
    loaded = "\n\n".join(f"Contents of {root / f} (project instructions):\n\n{(root / f).read_text(encoding='utf-8')}"
                         for f in ("CLAUDE.md", "mimi/MIMI.md", "mimi/STATE.md"))
    (root.parent / "loaded.md").write_text(re.sub(r"<!--.*?-->\n?", "", loaded, flags=re.S), encoding="utf-8")
    command = [shutil.which("claude"), "-p", CASES[case], "--append-system-prompt-file", str(root.parent / "loaded.md"), "--model", model, "--output-format", "stream-json", "--verbose",
                        "--strict-mcp-config", "--no-session-persistence", "--permission-mode", "acceptEdits", "--max-budget-usd", "1",
                        # Read loads a sub-project's CLAUDE.md by itself; the real miss happened while working through the shell
                        "--tools", tools, "--allowedTools", tools]
    log = root.parent / "log.jsonl"
    with open(log, "wb") as f:
        run_ = subprocess.Popen(command, cwd=root, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
        try:
            run_.wait(TIMEOUT)
        except subprocess.TimeoutExpired:
            # on Windows a kill leaves the shell the agent started, so end the whole tree
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(run_.pid)] if os.name == "nt" else ["kill", str(run_.pid)], capture_output=True)
            run_.wait()
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    events = [json.loads(line) for line in lines if line.startswith("{")]
    if not any(e.get("type") == "result" and not e.get("is_error") for e in events):
        return {"arm": arm, "case": case, "run": run, "ok": None, "error": "\n".join(lines)[-300:]}
    return {"arm": arm, "case": case, "run": run, **score(case, events)}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("arms", nargs="+")
    p.add_argument("--cases", default=",".join(CASES))
    p.add_argument("--runs", type=int, default=5)
    p.add_argument("--model", default="claude-sonnet-5-6")
    p.add_argument("--tools", default="Bash")
    a = p.parse_args()
    arms = dict(x.split("=", 1) for x in a.arms)
    jobs = [(arm, Path(s).resolve(), c, n, a.out.resolve(), a.model, a.tools) for n in range(a.runs) for c in a.cases.split(",") for arm, s in arms.items()]
    a.out.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(one, jobs))
    (a.out / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    for case in a.cases.split(","):
        for arm in arms:
            got = [r for r in rows if r["arm"] == arm and r["case"] == case]
            done = [r for r in got if r["ok"] is not None]
            print(f"{case:<10} {arm:<6} {sum(r['ok'] for r in done)}/{len(done)} ok, {len(got) - len(done)} failed runs, "
                  f"calls {[r['calls'] for r in done]}, ${sum(r['cost'] for r in done):.2f}")


if __name__ == "__main__":
    main()
