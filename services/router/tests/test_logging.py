import json

from router import logging_utils


def test_logs_rotate_and_old_files_are_dropped(tmp_path, monkeypatch):
    monkeypatch.setattr(logging_utils, "LOGS_DIR", tmp_path)
    monkeypatch.setattr(logging_utils, "LOG_MAX_BYTES", 1)  # rotate on every write
    monkeypatch.setattr(logging_utils, "LOG_KEEP_FILES", 2)
    for n in range(5):
        logging_utils.append_jsonl("x.jsonl", {"n": n})
    kept = {p.name: json.loads(p.read_text())["n"] for p in tmp_path.iterdir()}
    assert kept == {"x.jsonl": 4, "x.jsonl.1": 3, "x.jsonl.2": 2}
