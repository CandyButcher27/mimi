import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "skills" / "mimi" / "memlayer.py"


def test_cp1252_file_fails_clearly(tmp_path):
    (tmp_path / "mimi").mkdir()
    bad = tmp_path / "mimi" / "MIMI.md"
    bad.write_bytes(b"caf\x97 notes\n")
    r = subprocess.run([sys.executable, str(SCRIPT), "check", str(tmp_path)], capture_output=True, text=True)
    out = r.stdout + r.stderr
    assert r.returncode != 0
    assert "MIMI.md" in out and "re-save it as UTF-8" in out
    assert "Traceback" not in out
