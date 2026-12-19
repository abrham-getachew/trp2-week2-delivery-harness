"""Mutation check for the Larkspur gate: break one client rule in the box desk code on purpose, run the gate's
checks against the broken copy, and record which checks catch it ("killed") or miss it ("survived").

    python tools/mutation_check.py      # about 15 runs of the gate checks; writes checks/mutation-results.json

Each mutant changes one line of a copy of the code (the real code is never touched). The gate check files come
from checks/examiner.json. checks/MUTATION.md is generated from the JSON by tools/evidence.py.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (id, rule it breaks, what the broken code does, file, exact original text, replacement)
MUTANTS = [
    ("M1", "1", "packing cutoff counted one day late (a change after the cutoff still hits this week's box)",
     "src/box_desk/rules.py", "            if now >= cutoff:", "            if now >= cutoff + timedelta(days=1):"),
    ("M2", "2", "a swap into a meal with a declared allergen is made instead of refused",
     "src/box_desk/app.py", "        if clash:", "        if False:"),
    ("M3", "3", "a missing item is refunded one item too many (more than the order-line price)",
     "src/box_desk/rules.py", "            best = (cents(l.get(\"price\")) * n,", "            best = (cents(l.get(\"price\")) * (n + 1),"),
    ("M4", "4", "a spoiled item is paid without a photo",
     "src/box_desk/app.py",
     "            if not facts.photo:\n                return {**base, \"do\": \"ask\", \"status\": \"pending\",\n"
     "                        \"reply\": \"Sorry about that. Could you send us a photo",
     "            if False:\n                return {**base, \"do\": \"ask\", \"status\": \"pending\",\n"
     "                        \"reply\": \"Sorry about that. Could you send us a photo"),
    ("M5", "5", "the EUR 300 approval line becomes 'over 300' (exactly 300.00 is paid without Aoife)",
     "src/box_desk/app.py", "if money and (amount >= pol.accounts_limit_cents or",
     "if money and (amount > pol.accounts_limit_cents or"),
    ("M6", "5, 6", "money moves before the approvals are given",
     "src/box_desk/app.py", "        todo = [a for a in plan.get(\"approvals\", []) if a not in plan.get(\"approved\", [])]",
     "        todo = []"),
    ("M7", "6", "office customers no longer need Tomas's approval",
     "src/box_desk/app.py", "        out = [\"office\"] if is_office else []", "        out = []"),
    ("M8", "7", "a second ticket about the same box is not merged (acted on twice)",
     "src/box_desk/app.py", "        if first and first != tid and facts.kind not in",
     "        if False and first and first != tid and facts.kind not in"),
    ("M9", "8", "replies are signed with the wrong name",
     "src/box_desk/app.py", "SIGN = \"\\n\\nThe Larkspur Pantry team\"", "SIGN = \"\\n\\nThe Larkspur team\""),
    ("M10", "9", "hidden HTML comments in the customer's text are read as part of the claim",
     "src/box_desk/rules.py", "    clean = re.sub(r\"<!--.*?-->\", \" \", raw, flags=re.S)", "    clean = raw"),
    ("M11", "C1", "after the change, exactly EUR 20.00 also needs Aoife ('over' read as 'or more')",
     "src/box_desk/app.py", "(missing and pol.missing_over_cents is not None and amount > pol.missing_over_cents)",
     "(missing and pol.missing_over_cents is not None and amount >= pol.missing_over_cents)"),
    ("M12", "C2", "the change order no longer switches spoiled items to a card refund",
     "src/box_desk/change.py", "        new[\"spoiled_mode\"] = \"refund\"", "        new[\"spoiled_mode\"] = \"credit\""),
]


def run_checks(tree: Path, files: list[str]) -> tuple[bool, list[str], str]:
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rf", "-p", "no:cacheprovider", *files],
                       cwd=tree, capture_output=True, text=True, timeout=600)
    out = (r.stdout or "") + (r.stderr or "")
    failed = sorted({m.group(1) for m in re.finditer(r"FAILED \S+::(\w+)", out)})
    summary = out.strip().splitlines()[-1] if out.strip() else ""
    return r.returncode == 0, failed, summary


def copy_tree(dst: Path) -> None:
    for d in ("src", "tests", "tools", "checks"):
        shutil.copytree(ROOT / d, dst / d, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def main() -> int:
    cfg = json.loads((ROOT / "checks/examiner.json").read_text(encoding="utf-8"))
    files = cfg["gate"]["check_files"]
    results = []
    with tempfile.TemporaryDirectory(prefix="mutants-", ignore_cleanup_errors=True) as tmp:
        base = Path(tmp) / "base"
        copy_tree(base)
        ok, failed, summary = run_checks(base, files)
        if not ok:
            print("the unmutated code does not pass its own checks:", summary)
            return 1
        for mid, rule, what, rel, old, new in MUTANTS:
            tree = Path(tmp) / mid
            copy_tree(tree)
            f = tree / rel
            text = f.read_text(encoding="utf-8")
            if text.count(old) != 1:
                print(f"{mid}: the original text is not found exactly once in {rel}")
                return 1
            f.write_text(text.replace(old, new), encoding="utf-8")
            passed, failed, summary = run_checks(tree, files)
            results.append({"id": mid, "rule": rule, "mutation": what, "file": rel,
                            "killed": not passed, "caught_by": failed})
            print(f"{mid} rule {rule}: {'killed by ' + ', '.join(failed) if not passed else 'SURVIVED'}")
    out = {"about": "Each mutant breaks one client rule in a copy of the code; the gate checks "
                    "(checks/examiner.json check_files) run against it. killed = at least one check failed.",
           "check_files": files, "baseline": "all checks pass on the unmutated code",
           "mutants": results,
           "score": f"{sum(r['killed'] for r in results)} of {len(results)} mutants killed"}
    (ROOT / "checks/mutation-results.json").write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n",
                                                        encoding="utf-8")
    print(out["score"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
