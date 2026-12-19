"""Discovery: every value in a new mold is marked ANSWER (with the conversation line) or DEFAULT (with why)."""
import json

from harness.box_build import DEFAULTS, write_mold


def test_mold_marks_every_default(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "conversations").mkdir()
    (tmp_path / "conversations" / "x.jsonl").write_text(
        json.dumps({"person": "Aoife", "question": "Which refunds need your approval?",
                    "answer": "Refunds of €300.00 or more need my approval in #accounts before money moves."}) + "\n",
        encoding="utf-8")
    text = write_mold("x", "v1", {}, "run-1").read_text(encoding="utf-8")
    assert "## Defaults, one by one" in text
    assert "| ANSWER | rule 5: Aoife, conversations line 1 |" in text        # answered in this run
    assert "| DEFAULT | rule 1's sentence not found in this run" in text   # cutoffs: no answer this run
    assert "missing_over_cents = None (v1) | DEFAULT | no answer sets it" in text
    assert text.count("| ANSWER |") + text.count("| DEFAULT |") == len(DEFAULTS)
