"""Publish the product repositories the harness built (work/products/<product>) to GitHub.

The harness creates each product repository locally with its own git identity (abrham-harness[bot]) and one issue
per release in ISSUES.md (src/harness/box_build.py). When GITHUB_TOKEN and GITHUB_OWNER are set, this script:
  1. creates the GitHub repository <owner>/<product> (public) if it does not exist,
  2. opens the issues from ISSUES.md in the same order, so the numbers match the commit messages (#1, #2, ...),
  3. pushes main and the version tags,
  4. writes products/<product>/REPO.md in the harness repository with the URL, the issue links and the commits.

    python tools/publish_products.py
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import httpx

try:                      # use the Windows certificate store (needed behind company SSL inspection)
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass

ROOT = Path(__file__).resolve().parents[1]


def env() -> tuple[str, str]:
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines() if (ROOT / ".env").exists() else []:
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"'))
    tok, owner = os.getenv("GITHUB_TOKEN"), os.getenv("GITHUB_OWNER")
    if not tok or not owner:
        sys.exit("Put GITHUB_TOKEN=... and GITHUB_OWNER=... in .env first.")
    return tok, owner


def git(d: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=d, capture_output=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def main() -> None:
    tok, owner = env()
    h = {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"}
    c = httpx.Client(timeout=30, headers=h)
    me = c.get("https://api.github.com/user").json().get("login")
    for d in sorted((ROOT / "work" / "products").glob("*")):
        if not (d / ".git").exists() or "build-test" in d.name or "check-client" in d.name:
            continue
        name = d.name
        r = c.get(f"https://api.github.com/repos/{owner}/{name}")
        if r.status_code == 404:
            body = {"name": name, "private": False,
                    "description": f"Product repository built by abrham-harness (TRP2 Week 2): {name}"}
            r = c.post("https://api.github.com/user/repos" if owner == me else f"https://api.github.com/orgs/{owner}/repos",
                       json=body)
            r.raise_for_status()
            print("created", f"https://github.com/{owner}/{name}")
        # issues in the order of ISSUES.md, so #n on GitHub is #n in the commit messages
        existing = {i["title"]: i["number"] for i in
                    c.get(f"https://api.github.com/repos/{owner}/{name}/issues", params={"state": "all", "per_page": 100}).json()
                    if isinstance(i, dict)}
        text = (d / "ISSUES.md").read_text(encoding="utf-8") if (d / "ISSUES.md").exists() else ""
        links = []
        for m in re.finditer(r"^## #(\d+) (.+?)\n\n(.*?)(?=\n## #|\Z)", text, flags=re.M | re.S):
            num, title, body = int(m.group(1)), m.group(2).strip(), m.group(3).strip()
            if title in existing:
                got = existing[title]
            else:
                rr = c.post(f"https://api.github.com/repos/{owner}/{name}/issues", json={"title": title, "body": body})
                rr.raise_for_status()
                got = rr.json()["number"]
            links.append(f"- #{num} -> https://github.com/{owner}/{name}/issues/{got} : {title}"
                         + ("" if got == num else f"  (GitHub number {got})"))
        # push main and tags
        url = f"https://x-access-token:{tok}@github.com/{owner}/{name}.git"
        git(d, "push", "-q", url, "main", "--force")
        git(d, "push", "-q", url, "--tags", "--force")
        log = git(d, "log", "--format=%H | %an <%ae> | %ad | %s", "--date=iso")
        keep = ROOT / "products" / name
        keep.mkdir(parents=True, exist_ok=True)
        (keep / "REPO.md").write_text(
            f"# {name}\n\nRepository: https://github.com/{owner}/{name}\n\n"
            "Created by tools/publish_products.py from the harness-built local repository "
            f"(work/products/{name}); commits are by the harness's own git identity.\n\n## Issues\n\n"
            + "\n".join(links) + "\n\n## Commits (newest first)\n\n"
            + "\n".join(f"- {l}" for l in log.splitlines()) + "\n", encoding="utf-8")
        print("pushed", name, f"({len(links)} issues)")


if __name__ == "__main__":
    main()
