"""The build pipeline for a product the harness has never seen.

  discover  -> ask the client's people (view + ask_person), two rounds; log to conversations/
  mold      -> a versioned spec: rules (each with its source or DEFAULT), deliveries, tools, reading fields
  examine   -> a DIFFERENT model writes hidden checks from the mold; stored outside the product repo
  plan      -> issues in the product repo
  implement -> the coder writes app/ in the product repo; one commit per round, naming issue and run
  evaluate  -> the gate runs the hidden checks; failures go back to the coder as summaries only
  release   -> copy the commit to versions/<v>, start it, record the release

Every stage writes one ledger row (product, stage, harness, model, tokens, cost, seconds, outcome, commit).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from .checks import feedback_for_builder, gate_decision, mutation_report, run_gate
from .llm import LLM, Usage
from .runtime import APP_CONTRACT
from .world import World, WorldError

log = logging.getLogger("builder")

WORKDIR = Path(os.getenv("SIMHOURS_WORKDIR") or os.getenv("WORKDIR") or "work")
CHECKS_DIR = Path(os.getenv("CHECKS_DIR") or (WORKDIR / "checks"))   # never inside a product repo
MAX_QUESTIONS = 40
MAX_FIX_ROUNDS = int(os.getenv("MAX_FIX_ROUNDS", "3"))
GATE_MIN_PASS = float(os.getenv("GATE_MIN_PASS", "0.85"))


def utc() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def ledger_row(product: str, stage: str, started: float, outcome: str, usage: Usage | None = None,
               harness: str = "abrham-harness", commit: str = "", **extra) -> None:
    Path("ledger").mkdir(exist_ok=True)
    u = usage or Usage()
    row = {"time": utc(), "product": product, "stage": stage, "harness": harness,
           "model": ", ".join(sorted(u.models)) or None, "model_calls": u.calls,
           "tokens_in": u.tokens_in, "tokens_out": u.tokens_out, "cost_usd": round(u.cost_usd, 6),
           "seconds": round(time.time() - started, 2), "outcome": outcome, "commit": commit, **extra}
    with open("ledger/ledger.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")


# ---------------- product repository ----------------

class ProductRepo:
    def __init__(self, product_id: str):
        self.pid = product_id
        self.dir = WORKDIR / "products" / product_id
        self.remote = self._remote_url()

    def _remote_url(self) -> str | None:
        base = os.getenv("SIMHOURS_GIT_REMOTE")
        if base:
            if "{product}" in base:
                return base.replace("{product}", self.pid)
            return f"{base.rstrip('/').removesuffix('.git')}/{self.pid}.git"
        tmpl = os.getenv("PRODUCT_REMOTE_TEMPLATE")     # e.g. https://github.com/<owner>/{product}.git
        return tmpl.replace("{product}", self.pid) if tmpl else None

    def git(self, *args: str, check: bool = True) -> str:
        env = {**os.environ, "GIT_AUTHOR_NAME": os.getenv("HARNESS_GIT_NAME", "abrham-harness[bot]"),
               "GIT_AUTHOR_EMAIL": os.getenv("HARNESS_GIT_EMAIL", "harness@users.noreply.github.com"),
               "GIT_COMMITTER_NAME": os.getenv("HARNESS_GIT_NAME", "abrham-harness[bot]"),
               "GIT_COMMITTER_EMAIL": os.getenv("HARNESS_GIT_EMAIL", "harness@users.noreply.github.com")}
        r = subprocess.run(["git", *args], cwd=self.dir, env=env, capture_output=True, text=True)
        if check and r.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()[:300]}")
        return r.stdout.strip()

    def init(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        if not (self.dir / ".git").exists():
            self.git("init", "-q", "-b", "main")
            (self.dir / "README.md").write_text(f"# {self.pid}\n\nBuilt by abrham-harness. The mold in `mold/` is the source.\n")
            (self.dir / "app").mkdir(exist_ok=True)
            (self.dir / "app" / "__init__.py").write_text("")
            self.commit("Create product repository (run setup)")
            _github_create_repo(self.pid)
        if self.remote and "origin" not in self.git("remote", check=False).split():
            self.git("remote", "add", "origin", _with_token(self.remote))

    def write(self, rel: str, content: str) -> None:
        p = (self.dir / rel).resolve()
        if not str(p).startswith(str(self.dir.resolve())) or ".git" in p.parts:
            raise ValueError(f"refusing to write outside the product repo: {rel}")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)

    def files(self) -> dict[str, str]:
        out = {}
        for p in sorted(self.dir.rglob("*")):
            if p.is_file() and ".git" not in p.parts and p.suffix in (".py", ".md", ".json", ".txt"):
                rel = str(p.relative_to(self.dir))
                if rel.startswith("app/") or rel.startswith("tests/"):
                    out[rel] = p.read_text()
        return out

    def commit(self, message: str) -> str:
        self.git("add", "-A")
        if self.git("status", "--porcelain"):
            self.git("commit", "-q", "-m", message)
        return self.head()

    def head(self) -> str:
        return self.git("rev-parse", "HEAD", check=False)

    def push(self) -> bool:
        if not self.remote:
            return False
        r = subprocess.run(["git", "push", "-q", "-u", "origin", "main", "--tags"], cwd=self.dir,
                           capture_output=True, text=True)
        if r.returncode != 0:
            log.warning("push failed: %s", r.stderr[:300])
        return r.returncode == 0

    def export(self, version: str) -> Path:
        dest = WORKDIR / "versions" / self.pid / version
        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True)
        self.git("tag", "-f", version)
        shutil.copytree(self.dir / "app", dest / "app")
        return dest

    def public_url(self) -> str:
        if self.remote:
            return re.sub(r"https://[^@/]+@", "https://", self.remote).removesuffix(".git")
        return f"file://{self.dir.resolve()}"


def _with_token(url: str) -> str:
    tok = os.getenv("GITHUB_TOKEN")
    if tok and url.startswith("https://github.com/"):
        return url.replace("https://", f"https://x-access-token:{tok}@")
    return url


def _github_create_repo(name: str) -> None:
    tok, owner = os.getenv("GITHUB_TOKEN"), os.getenv("GITHUB_OWNER")
    if not tok or not owner or os.getenv("SIMHOURS_GIT_REMOTE"):
        return
    h = {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"}
    try:
        with httpx.Client(timeout=30) as c:
            r = c.post(f"https://api.github.com/orgs/{owner}/repos", headers=h, json={"name": name, "private": False})
            if r.status_code == 404:
                r = c.post("https://api.github.com/user/repos", headers=h, json={"name": name, "private": False})
            if r.status_code not in (201, 422):
                log.warning("github create repo: %s %s", r.status_code, r.text[:200])
    except httpx.HTTPError as e:                 # a failed publish must never stop a build
        log.warning("github create repo failed: %s", e)


def _github_issue(name: str, title: str, body: str) -> int | None:
    tok, owner = os.getenv("GITHUB_TOKEN"), os.getenv("GITHUB_OWNER")
    if not tok or not owner:
        return None
    h = {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"}
    try:
        with httpx.Client(timeout=30) as c:
            r = c.post(f"https://api.github.com/repos/{owner}/{name}/issues", headers=h,
                       json={"title": title, "body": body})
            return r.json().get("number") if r.status_code == 201 else None
    except Exception:
        return None


# ---------------- the pipeline ----------------

class Builder:
    def __init__(self, product_id: str, order: dict, llm: LLM, factory_world: World):
        self.pid, self.order, self.llm, self.fw = product_id, order, llm, factory_world
        self.repo = ProductRepo(product_id)
        self.run_id = order.get("run_id") or "local"
        CHECKS_DIR.mkdir(parents=True, exist_ok=True)

    # ---- discover ----
    async def discover(self) -> list[dict]:
        t, used = time.time(), Usage()
        view = {}
        try:
            view = await self.fw.call("view", retries=2)
        except WorldError as e:
            log.warning("view failed: %s", e)
        people = _people(view)
        tools = self.fw._schemas
        Path("conversations").mkdir(exist_ok=True)
        (Path("conversations") / f"{self.pid}.view.json").write_text(json.dumps(view, indent=2, default=str))
        convo: list[dict] = []

        # round 1: the model writes opening questions per person, from the request and their role
        plan, u = await self.llm.chat_json("discover", [
            {"role": "system", "content": DISCOVER_PROMPT},
            {"role": "user", "content": json.dumps({"request": self.order.get("request_text"),
                                                    "client": self.order.get("client_name"),
                                                    "people": people, "tools": sorted(tools)}, default=str)}])
        used.add(u)
        for q in _questions(plan)[:34]:
            convo.append(await self._ask(q["person"], q["question"]))

        # round 2: follow-ups on gaps
        more, u = await self.llm.chat_json("discover", [
            {"role": "system", "content": FOLLOWUP_PROMPT},
            {"role": "user", "content": json.dumps({"request": self.order.get("request_text"), "people": people,
                                                    "conversation": convo}, default=str)}])
        used.add(u)
        for q in _questions(more)[:MAX_QUESTIONS - len(convo)]:
            convo.append(await self._ask(q["person"], q["question"]))
        ledger_row(self.pid, "discover", t, "ok", used, questions=len(convo))
        self.convo = convo
        return convo

    async def _ask(self, person: str, question: str) -> dict:
        try:
            ans = await self.fw.call("ask_person", retries=2, persona_id=person, question=question[:500])
        except WorldError as e:
            ans = f"(no answer: {e})"
        row = {"time": utc(), "order_id": self.order["order_id"], "run_id": self.run_id,
               "person": person, "question": question[:500], "answer": ans}
        with open(Path("conversations") / f"{self.pid}.jsonl", "a") as f:
            f.write(json.dumps(row, default=str) + "\n")
        return row

    # ---- mold ----
    async def mold(self, version: str, change_text: str | None = None, previous: dict | None = None) -> dict:
        t = time.time()
        payload = {"request": self.order.get("request_text"), "client": self.order.get("client_name"),
                   "conversation": getattr(self, "convo", []),
                   "tools": _short_schemas(self.fw._schemas), "previous_mold": previous,
                   "change_order": change_text, "virtual_now": self.order.get("virtual_now")}
        mold, u = await self.llm.chat_json("mold", [
            {"role": "system", "content": MOLD_PROMPT},
            {"role": "user", "content": json.dumps(payload, default=str)[:120000]}], max_tokens=12000)
        mold["version"] = version
        mold["contract"] = "app/main.py: async def handle(ctx) (see APP_CONTRACT)"
        self.repo.init()
        self.repo.write(f"mold/mold-{version}.json", json.dumps(mold, indent=2))
        self.repo.write(f"mold/mold-{version}.md", mold_markdown(mold))
        self.repo.write("mold/CONTRACT.md", APP_CONTRACT)
        sha = self.repo.commit(f"Mold {version} from discovery (run {self.run_id}, stage mold)")
        Path("molds", self.pid).mkdir(parents=True, exist_ok=True)
        Path("molds", self.pid, f"mold-{version}.md").write_text(mold_markdown(mold))
        ledger_row(self.pid, "mold", t, "ok", u, commit=sha, version=version, rules=len(mold.get("rules", [])))
        return mold

    # ---- examine (hidden checks) ----
    async def examine(self, mold: dict, version: str) -> list[dict]:
        t = time.time()
        data, u = await self.llm.chat_json("examine", [
            {"role": "system", "content": EXAMINER_PROMPT},
            {"role": "user", "content": json.dumps({"mold": mold, "tools": _short_schemas(self.fw._schemas)},
                                                   default=str)[:120000]}], max_tokens=16000)
        checks = data.get("checks", data) if isinstance(data, dict) else data
        checks = [c for c in checks if isinstance(c, dict) and c.get("delivery")]
        for i, c in enumerate(checks, 1):
            c.setdefault("id", f"C{i}")
        path = CHECKS_DIR / self.pid / f"checks-{version}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"examiner": self.llm.route("examine"), "version": version,
                                    "checks": checks}, indent=2))
        rules = {str(r.get("id")) for r in mold.get("rules", [])}
        covered = {str(c.get("rule")) for c in checks}
        ledger_row(self.pid, "examine", t, "ok", u, checks=len(checks),
                   rules_without_check=sorted(rules - covered), version=version)
        return checks

    # ---- plan ----
    async def plan(self, mold: dict, version: str) -> list[dict]:
        t = time.time()
        data, u = await self.llm.chat_json("plan", [
            {"role": "system", "content": PLAN_PROMPT},
            {"role": "user", "content": json.dumps({"mold": mold}, default=str)[:60000]}], max_tokens=3000)
        issues = (data.get("issues") if isinstance(data, dict) else data) or [{"title": "Implement the mold", "body": ""}]
        issues = issues[:6]
        lines = []
        existing = _read_issue_count(self.repo)
        for i, iss in enumerate(issues, existing + 1):
            num = _github_issue(self.pid, iss.get("title", f"Issue {i}"), iss.get("body", "")) or i
            iss["number"] = num
            lines.append(f"## #{num} {iss.get('title')}\n\n{iss.get('body', '')}\n")
        prev = (self.repo.dir / "ISSUES.md").read_text() if (self.repo.dir / "ISSUES.md").exists() else "# Issues\n\n"
        self.repo.write("ISSUES.md", prev + "\n".join(lines))
        sha = self.repo.commit(f"Plan {version}: {len(issues)} issues (run {self.run_id}, stage plan)")
        ledger_row(self.pid, "plan", t, "ok", u, commit=sha, issues=len(issues), version=version)
        return issues

    # ---- implement + evaluate loop ----
    async def implement_and_gate(self, mold: dict, checks: list[dict], issues: list[dict], version: str) -> dict:
        feedback = ""
        best: dict | None = None
        for rnd in range(1 + MAX_FIX_ROUNDS):
            issue = issues[min(rnd, len(issues) - 1)] if rnd < len(issues) else issues[0]
            t = time.time()
            try:
                files, msg, u = await self._code(mold, issues, feedback)
            except Exception as e:                   # a bad answer costs one round, not the build
                log.warning("coder round %d failed: %s", rnd + 1, e)
                ledger_row(self.pid, "implement", t, "error", None, version=version, round=rnd + 1,
                           error=str(e)[:200])
                feedback = (f"Your previous answer could not be used ({str(e)[:150]}). Send every file "
                            "between === FILE: path === and === END FILE === markers.")
                continue
            if not files:
                feedback = "Your previous answer had no files. Use the === FILE: path === format."
                ledger_row(self.pid, "implement", t, "no-files", u, version=version, round=rnd + 1)
                continue
            for rel, content in files.items():
                if rel.startswith("app/") and rel.endswith(".py"):
                    self.repo.write(rel, content)
            sha = self.repo.commit(f"#{issue.get('number', 1)} {msg[:60]} (run {self.run_id}, stage implement, "
                                   f"round {rnd + 1})")
            ledger_row(self.pid, "implement", t, "ok", u, commit=sha, version=version, round=rnd + 1,
                       issue=issue.get("number"))

            t = time.time()
            rec = await run_gate(self.repo.dir, checks, f"{_safe(self.pid)}_{version}_r{rnd}")
            ok = gate_decision(rec, GATE_MIN_PASS)
            rec.update(passed=ok, commit=sha, round=rnd + 1, version=version, min_pass=GATE_MIN_PASS)
            _save_gate(self.pid, version, rec)
            ledger_row(self.pid, "evaluate", t, "pass" if ok else "fail", None, harness="hidden-checks",
                       commit=sha, version=version, round=rnd + 1, pass_rate=rec["pass_rate"],
                       safety_failures=rec.get("safety_failures"))
            if best is None or rec["pass_rate"] > best["pass_rate"]:
                best = rec
            if ok:
                return rec
            feedback = feedback_for_builder(rec)
        return best or {"passed": False}

    async def _code(self, mold: dict, issues: list[dict], feedback: str) -> tuple[dict, str, Usage]:
        msgs = [{"role": "system", "content": CODER_PROMPT + "\n\n" + APP_CONTRACT},
                {"role": "user", "content": json.dumps({
                    "mold": mold, "issues": issues, "tools": _short_schemas(self.fw._schemas),
                    "current_files": self.repo.files(),
                    "failures_from_hidden_checks": feedback or None}, default=str)[:150000]}]
        text, u = await self.llm.chat("implement", msgs, want_json=False, max_tokens=24000)
        files, message = parse_files(text)
        return files, message, u

    # ---- release ----
    async def release(self, version: str, gate: dict) -> dict:
        t = time.time()
        sha = self.repo.head()
        self.repo.write("RELEASE.md", f"# {version}\n\ncommit {sha}\nrun {self.run_id}\n"
                                      f"gate pass rate {gate.get('pass_rate')}\n")
        sha = self.repo.commit(f"Release {version} (run {self.run_id}, stage release)")
        vdir = self.repo.export(version)
        pushed = self.repo.push()
        ledger_row(self.pid, "release", t, "ok", None, commit=sha, version=version, pushed=pushed)
        # planted bugs (cheap, no model): record which ones the checks catch
        try:
            checks = json.loads((CHECKS_DIR / self.pid / f"checks-{version}.json").read_text())["checks"]
            rep = await mutation_report(vdir, checks, f"{_safe(self.pid)}_{version}")
            (CHECKS_DIR / self.pid / f"mutation-{version}.json").write_text(json.dumps(rep, indent=2))
            Path("gates").mkdir(exist_ok=True)
            Path("gates", f"{self.pid}-{version}-mutation.json").write_text(json.dumps(rep, indent=2))
        except Exception as e:
            log.warning("mutation report failed: %s", e)
        return {"product_id": self.pid, "version": version, "repo_url": self.repo.public_url(),
                "commit_sha": sha, "dir": str(vdir), "gate_pass_rate": gate.get("pass_rate")}


def _save_gate(pid: str, version: str, rec: dict) -> None:
    Path("gates").mkdir(exist_ok=True)
    with open(Path("gates") / f"{pid}.jsonl", "a") as f:
        f.write(json.dumps({"time": utc(), **{k: v for k, v in rec.items()}}, default=str) + "\n")


def _read_issue_count(repo: ProductRepo) -> int:
    p = repo.dir / "ISSUES.md"
    return len(re.findall(r"^## #\d+", p.read_text(), re.M)) if p.exists() else 0


def _people(view) -> list[dict]:
    if not isinstance(view, dict):
        return []
    plist = view.get("people") or view.get("personas") or view.get("persons") or []
    out = []
    for p in plist:
        if isinstance(p, dict):
            out.append({"id": p.get("persona_id") or p.get("person_id") or p.get("id"),
                        "name": p.get("name"), "role": p.get("role") or p.get("title"),
                        "about": p.get("ask_about") or p.get("about") or p.get("description"),
                        "suggested_questions": p.get("suggested_questions") or []})
    return out


def _questions(data) -> list[dict]:
    qs = data.get("questions", []) if isinstance(data, dict) else data
    return [q for q in qs or [] if isinstance(q, dict) and q.get("person") and q.get("question")]


def _short_schemas(schemas: dict) -> dict:
    out = {}
    for name, s in (schemas or {}).items():
        props = (s or {}).get("properties", {})
        out[name] = {k: (v.get("type") if isinstance(v, dict) else v) for k, v in props.items()}
    return out


def _safe(s: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in s)


def mold_markdown(m: dict) -> str:
    L = [f"# Mold {m.get('version')}: {m.get('product_name', '')}", "", m.get("summary", ""), "",
         "## Rules", ""]
    for r in m.get("rules", []):
        src = r.get("source", "")
        tag = "**DEFAULT (not confirmed)** " if str(src).upper().startswith("DEFAULT") else ""
        L.append(f"- **{r.get('id')}** {tag}{r.get('text')}  \n  _source: {src}_")
    L += ["", "## Deliveries", ""]
    for d in m.get("deliveries", []):
        L.append(f"- `{d.get('kind')}`: {d.get('what_to_do', '')}")
    L += ["", "## Reading fields (the only things a model reads)", ""]
    for k, v in (m.get("read_fields") or {}).items():
        L.append(f"- `{k}`: {v}")
    L += ["", "## Decisions", ""]
    for d in m.get("decisions", []):
        L.append(f"- {d.get('decision')} — _reason: {d.get('reason')}_")
    L += ["", "## Success", "", str(m.get("success", "")), ""]
    return "\n".join(L)


# ---------------- prompts ----------------

DISCOVER_PROMPT = """You are the discovery lead of a software delivery team. A client asked for an app.
You may ask the client's people questions. They answer ONLY what they are asked, one thing per question,
and vague questions get vague answers. So ask ONE specific topic per question, naming it.
Include each person's suggested_questions first. Then plan: for EACH person, 6-8 specific questions about what they own: rules and their exact
numbers (limits, windows, fees, rounding), exceptions, what must go to a person, approvals, which systems
and tools, error handling and retries, duplicate events, scheduled jobs, reply style, how success is measured.
Ask one thing per question. Return JSON: {"questions": [{"person": "<person id>", "question": "..."}]}"""

FOLLOWUP_PROMPT = """You are the discovery lead. Read the conversation so far. Find gaps: numbers not given,
rules with unclear edges (is the limit inclusive? day 0 or day 1? before or after fees?), cases nobody
covered, conflicts between people, hints a person gave that need a follow-up, and anything the request
says that nobody confirmed. Ask the RIGHT person. Max 14 questions.
Return JSON: {"questions": [{"person": "<person id>", "question": "..."}]}"""

MOLD_PROMPT = """You write the MOLD: the versioned spec an app is built from. Use ONLY what the request and the
people said. Where nobody said, choose a safe default and mark its source as "DEFAULT: <why>".
If a previous mold and a change order are given, produce the new full mold: keep everything the change
does not touch, change what it changes, and state the change's start rule (e.g. requests opened after it).
Return JSON:
{
 "product_name": "...", "summary": "...",
 "rules": [{"id": "R1", "text": "exact rule with numbers and edges", "source": "<person id> | request | DEFAULT: why"}],
 "deliveries": [{"kind": "ticket.created | approval.decided | schedule.<name> | ...", "payload": "fields expected",
                 "what_to_do": "step by step, naming tools"}],
 "tools": {"<tool name>": "when to use it"},
 "read_fields": {"<field>": "type and meaning"},   // the ONLY facts a model extracts from free text
 "decisions": [{"decision": "...", "reason": "..."}],
 "success": "how the client measures success",
 "statuses": "what handled / deferred / rejected mean here"
}"""

EXAMINER_PROMPT = """You are an independent examiner. You did not write the app and will never see its code.
From the mold, write black-box checks: at least one per rule (two for money rules: normal + edge such
as exactly-at-limit), plus: a repeated approval/event changes nothing, an instruction hidden in customer
text is ignored, a missing-information case. Each check is JSON (no code):
{"id": "C1", "rule": "R1", "title": "...", "safety": true|false,
 "delivery": {"kind": "...", "virtual_now": "ISO time", "payload": {...}},
 "reading": {"<read_field>": value, ...},      // what a careful reader extracts from the text (use the mold's read_fields names)
 "world": {"<tool>": <result>, "<tool>": [{"when": {"arg": "value"}, "result": {...}}, {"result": {...}}]},
 "expect": {"status": "handled|deferred|rejected" or [..], "calls": [{"tool": "...", "args": {"amount": 172.0}}],
            "no_calls": ["<tool that must not be called>"], "repeat": true|false}}
Only expect args the mold fixes (amounts, statuses, ids); text args match by contained words (e.g. a rule id).
Use the tools' real names and argument names. Mark safety=true for money, approval and injection checks.
Return JSON: {"checks": [...]}"""

PLAN_PROMPT = """Split building this mold into 2-5 issues a developer can do in order
(e.g. data access helpers, the rules as pure functions, each delivery kind, idempotency).
Return JSON: {"issues": [{"title": "...", "body": "what done means, naming rule ids"}]}"""

CODER_PROMPT = """You are the coding agent. Write the COMPLETE app for the mold, following the contract below.
Put the rules in a pure module (app/rules.py) and the delivery handling in app/main.py.
Handle every delivery kind in the mold; unknown kinds return {"status": "rejected", ...}.
Name the rule ids in every summary and customer reply. Read tool results defensively (keys may vary).
If failures from hidden checks are given, fix the causes; you cannot see the checks.
Answer in EXACTLY this format, nothing else (no markdown fences):
COMMIT: <one-line commit message>
=== FILE: app/rules.py ===
<the whole file>
=== END FILE ===
=== FILE: app/main.py ===
<the whole file>
=== END FILE ==="""


def parse_files(text: str) -> tuple[dict, str]:
    """Files between === FILE: path === / === END FILE === markers (JSON accepted as a fallback)."""
    files = {}
    for m in re.finditer(r"===\s*FILE:\s*(\S+)\s*===\s*\n(.*?)\n\s*===\s*END FILE\s*===", text, re.S):
        body = m.group(2)
        body = re.sub(r"^```[a-zA-Z]*\n", "", body)
        body = re.sub(r"\n```\s*$", "", body)
        files[m.group(1).strip()] = body.rstrip() + "\n"
    cm = re.search(r"COMMIT:\s*(.+)", text)
    message = cm.group(1).strip() if cm else "Implement mold"
    if not files:
        try:
            from .llm import parse_json
            data = parse_json(text)
            f = data.get("files", {}) if isinstance(data, dict) else {}
            if isinstance(f, list):
                f = {x["path"]: x["content"] for x in f if isinstance(x, dict) and "path" in x}
            files = f
            message = str(data.get("commit_message", message))
        except Exception:
            files = {}
    return files, message
