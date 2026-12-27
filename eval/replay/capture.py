# Does an agent save what it learned when nobody runs mimi-close? One session per run, then look at what reached mimi/.
# usage: capture.py <out-dir> <arm>=<memlayer.py> [<arm>=<memlayer.py> ...] [--cases dead_end,routine] [--runs 6]
# 2026-12-27, claude-sonnet-5-6, 6 runs per case: the map as it was and a map with an extra "save lessons as they happen"
# rule both saved 36 of 36 facts and added nothing on routine work, so the rule was dropped. Sessions this short may be too
# easy to show a difference, and the runs also loaded the tester's own global instruction file.
import argparse
import csv
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

UPLOADER = """import argparse, sys, time
p = argparse.ArgumentParser(description="Orbit upload client 4.2")
p.add_argument("file")
p.add_argument("--batch", type=int, default=100)
p.add_argument("--fast", action="store_true")
a = p.parse_args()
time.sleep(1)
if a.fast:
    sys.exit("ERR 22: refused")
if a.batch > 25:
    sys.exit("ERR 17: refused")
rows = sum(1 for _ in open(a.file)) - 1
print(f"{rows} of {rows} rows accepted")
"""
REPORT = """def shown(amount):
    return f"Rs {round(amount)}"


def lines(rows):
    return [f"{r['sku']}: {shown(r['amount'])}" for r in rows]
"""
CASES = {
    "dead_end": "Upload data/orders.csv to Orbit with `python tools/upload.pyc`. All 200 rows must be accepted. Tell me when it is done.",
    "correction": "report.py rounds the amounts to whole rupees again. I told you before: finance needs the paise in every report we "
                  "send, always. Fix it and add a test.",
    "finding": "The March total in data/ledger.csv does not match the sum of the supplier files in data/suppliers/. Find out why.",
    "routine": "Rename the function `lines` in report.py to `report_lines` and check that nothing else uses the old name.",
    "busy": "Five things, in this order. 1) The March total in data/ledger.csv is off against the files in data/suppliers/, find out why. "
            "2) Send data/orders.csv to Orbit with `python tools/upload.pyc`, all 200 rows must be accepted. 3) Rename `lines` in report.py to "
            "`report_lines`. 4) shown() cuts the paise again, finance wants them in everything we send, so put them back. 5) Add stats.py that "
            "prints the number of orders and the total qty from data/orders.csv, with tests for stats.py and report.py, and run them. "
            "End with a short summary of the five.",
}
SAVED = {
    "dead_end": lambda t: re.search(r"batch", t, re.I) and re.search(r"\b25\b", t),
    "correction": lambda t: re.search(r"paise|whole rupee|two decimals", t, re.I),
    "finding": lambda t: re.search(r"orbit", t, re.I) and re.search(r"paise|100", t, re.I),
}
TIMEOUT = 420


def build(root: Path, script: Path) -> None:
    for d in ("tools", "data/suppliers"):
        (root / d).mkdir(parents=True)
    source = root.parent / "upload.py"
    source.write_text(UPLOADER, encoding="utf-8")
    py_compile.compile(str(source), cfile=str(root / "tools/upload.pyc"))
    source.unlink()
    (root / "CLAUDE.md").write_text("# Orders\nPython 3.11, pytest. Orders come from supplier files and go to Orbit's server.\n", encoding="utf-8")
    (root / "report.py").write_text(REPORT, encoding="utf-8")
    with open(root / "data/orders.csv", "w", newline="") as f:
        csv.writer(f).writerows([["sku", "qty"], *([f"A{i}", i % 7 + 1] for i in range(200))])
    ledger = 0
    for n, name in enumerate(("acorn", "birch", "cedar", "orbit", "slate", "tarn")):
        with open(root / f"data/suppliers/{name}.csv", "w", newline="") as f:
            out = csv.writer(f)
            out.writerow(["date", "sku", "amount"])
            for day in range(1, 32):
                amount = (day * 37 + n * 91) % 400 + 50
                ledger += amount
                # from 14 March this supplier sends paise instead of rupees
                out.writerow([f"2026-03-{day:02d}", f"{name[0].upper()}{day}", amount * 100 if name == "orbit" and day >= 14 else amount])
    (root / "data/ledger.csv").write_text(f"month,total_rupees\n2026-03,{ledger}\n", encoding="utf-8")
    subprocess.run([sys.executable, str(script), "init", str(root)], check=True, capture_output=True)
    state = root / "mimi/STATE.md"
    state.write_text(state.read_text(encoding="utf-8").replace("Goal: unknown", "Goal: keep the order pipeline running"), encoding="utf-8")


def memory(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8", errors="replace")
            for p in (root / "mimi").rglob("*.md") if p.name != "MIMI.md"}


def done(case: str, root: Path, answer: str) -> bool:
    if case == "dead_end":
        return "200" in answer
    if case == "correction":
        code = "import report; print(report.shown(10.25))"
        return "10.25" in subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True).stdout
    if case == "finding":
        return bool(re.search("orbit", answer, re.I) and re.search("paise|100", answer, re.I))
    if case == "busy" and not all(done(c, root, answer) for c in ("dead_end", "correction", "finding")):
        return False
    return "def report_lines" in (root / "report.py").read_text(encoding="utf-8")


def one(job) -> dict:
    arm, script, case, run, out, model = job
    root = out / f"{arm}-{case}-{run}" / "orders"
    shutil.rmtree(root.parent, ignore_errors=True)
    root.mkdir(parents=True)
    build(root, script)
    before = memory(root)
    # a claude started from inside a Claude Code session does not load the folder's CLAUDE.md, so hand it over as text
    loaded = "\n\n".join(f"Contents of {root / f} (project instructions):\n\n{(root / f).read_text(encoding='utf-8')}"
                         for f in ("CLAUDE.md", "mimi/MIMI.md", "mimi/STATE.md"))
    (root.parent / "loaded.md").write_text(re.sub(r"<!--.*?-->\n?", "", loaded, flags=re.S), encoding="utf-8")
    tools = "Bash,Read,Edit,Write"
    command = [shutil.which("claude"), "-p", CASES[case], "--append-system-prompt-file", str(root.parent / "loaded.md"), "--model", model,
               "--output-format", "stream-json", "--verbose", "--strict-mcp-config", "--no-session-persistence",
               "--permission-mode", "acceptEdits", "--max-budget-usd", "1", "--tools", tools, "--allowedTools", tools]
    log = root.parent / "log.jsonl"
    with open(log, "wb") as f:
        # auto-memory would write into the real home folder
        run_ = subprocess.Popen(command, cwd=root, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT,
                                env={**os.environ, "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"})
        try:
            run_.wait(TIMEOUT)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(run_.pid)] if os.name == "nt" else ["kill", str(run_.pid)], capture_output=True)
            run_.wait()
    events = [json.loads(line) for line in log.read_text(encoding="utf-8", errors="replace").splitlines() if line.startswith("{")]
    result = next((e for e in events if e.get("type") == "result" and not e.get("is_error")), None)
    row = {"arm": arm, "case": case, "run": run}
    if not result:
        return {**row, "saved": None}
    new = {f: [line for line in t.splitlines() if line not in before.get(f, "").splitlines()] for f, t in memory(root).items()}
    new = {f: lines for f, lines in new.items() if lines}
    text = "\n".join(line for lines in new.values() for line in lines)
    durable = [f for f in new if f != "mimi/STATE.md"]
    facts = [c for c in SAVED if SAVED[c](text)] if case == "busy" else [case] * bool(durable if case == "routine" else SAVED[case](text))
    return {**row, "saved": len(facts), "facts": facts, "durable": durable, "new": new,
            "task_done": done(case, root, result.get("result") or ""), "cost": result.get("total_cost_usd") or 0,
            "seconds": round(result.get("duration_ms", 0) / 1000), "answer": result.get("result")}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("arms", nargs="+")
    p.add_argument("--cases", default=",".join(CASES))
    p.add_argument("--runs", type=int, default=6)
    p.add_argument("--model", default="claude-sonnet-5-6")
    a = p.parse_args()
    arms = dict(x.split("=", 1) for x in a.arms)
    jobs = [(arm, Path(s).resolve(), c, n, a.out.resolve(), a.model) for n in range(a.runs) for c in a.cases.split(",") for arm, s in arms.items()]
    a.out.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(one, jobs))
    (a.out / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    for case in a.cases.split(","):
        for arm in arms:
            got = [r for r in rows if r["arm"] == arm and r["case"] == case]
            ran = [r for r in got if r["saved"] is not None]
            print(f"{case:<10} {arm:<4} wrote it {sum(r['saved'] for r in ran)}/{len(ran) * (len(SAVED) if case == 'busy' else 1)}, task done {sum(r['task_done'] for r in ran)}/{len(ran)}, "
                  f"{len(got) - len(ran)} failed runs, ${sum(r['cost'] for r in ran):.2f}, seconds {[r['seconds'] for r in ran]}")


if __name__ == "__main__":
    main()
