#!/usr/bin/env python3
"""Deterministic pre-PR gates for the current branch (`make verify`).

Detects which components the branch touches (vs. --base, default origin/main, plus
uncommitted and untracked files), then runs only the gates that apply:

  ruff check / ruff format --check   (repo-wide, mirrors pr-lint.yml)
  frontend typecheck                 (per touched npm workspace, mirrors pr-typecheck.yml)
  make test-unit                     (per touched backend/worker)
  make test-e2e                      (per touched backend/worker; needs Postgres/ClickHouse)
  migration heads                    (static single-head check when migrations change)

A change to a shared lib (libs/<x>) puts every backend/worker that depends on it in scope;
a change to libs/ui, libs/react-hooks or the root package files puts every frontend in scope.

Prints a PASS / FAIL / SKIPPED / BLOCKED table and writes each gate's full output to a log
directory. Exit code 1 if any gate FAILED, else 0 (SKIPPED/BLOCKED are reported, not failed).
Standard library only.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import socket
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = "libs/persistence/ai_trust_persistence/migrations/versions"
FRONTEND_SHARED = ("libs/ui/", "libs/react-hooks/", "package.json", "package-lock.json")
# Non-lib paths that are runtime inputs of a specific service's tests.
EXTRA_DEPS = {"context/": ["ai-system-registry/backend"]}
LIB_RE = re.compile(r"libs/([a-z_-]+)")


@dataclass
class Result:
    gate: str
    status: str  # PASS | FAIL | SKIPPED | BLOCKED
    detail: str = ""
    log: Path | None = None


def git(*args: str) -> list[str]:
    out = subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=False
    )
    return [line for line in out.stdout.splitlines() if line.strip()]


def changed_files(base: str) -> list[str]:
    files = set(git("diff", "--name-only", f"{base}...HEAD"))
    files |= set(git("diff", "--name-only", "HEAD"))
    files |= set(git("ls-files", "--others", "--exclude-standard"))
    return sorted(files)


def make_targets(makefile: Path) -> set[str]:
    return set(re.findall(r"^([a-zA-Z][\w-]*):", makefile.read_text(), flags=re.M))


def python_units() -> dict[str, set[str]]:
    """Backends/workers with a `test-unit` target → the shared libs they depend on."""
    units: dict[str, set[str]] = {}
    for mk in [
        *ROOT.glob("*/Makefile"),
        *ROOT.glob("*/backend/Makefile"),
        *ROOT.glob("consumers/*/Makefile"),
    ]:
        unit = mk.parent
        if unit == ROOT or "test-unit" not in make_targets(mk):
            continue
        deps: set[str] = set()
        for f in [mk, *unit.glob("requirements*.txt")]:
            deps |= set(LIB_RE.findall(f.read_text()))
        units[str(unit.relative_to(ROOT))] = deps
    return units


def frontends() -> list[str]:
    workspaces = json.loads((ROOT / "package.json").read_text()).get("workspaces", [])
    return [w for w in workspaces if not w.startswith("libs/")]


def scope(files: list[str]) -> tuple[list[str], list[str]]:
    units = python_units()
    in_scope: set[str] = set()
    for f in files:
        for unit, deps in units.items():
            if f.startswith(unit + "/"):
                in_scope.add(unit)
            m = re.match(r"libs/([a-z_-]+)/", f)
            if m and m.group(1) in deps:
                in_scope.add(unit)
        for prefix, targets in EXTRA_DEPS.items():
            if f.startswith(prefix):
                in_scope.update(t for t in targets if t in units)
    fes = frontends()
    if any(f.startswith(FRONTEND_SHARED) for f in files):
        fe_scope = fes
    else:
        fe_scope = [fe for fe in fes if any(f.startswith(fe + "/") for f in files)]
    return sorted(in_scope), fe_scope


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("localhost", port)) == 0


def run(gate: str, cmd: list[str], cwd: Path, logdir: Path) -> Result:
    log = logdir / (re.sub(r"[^\w.-]+", "_", gate) + ".log")
    print(f"==> {gate}: {' '.join(cmd)}", flush=True)
    with log.open("w") as fh:
        rc = subprocess.run(
            cmd, cwd=cwd, stdout=fh, stderr=subprocess.STDOUT, check=False
        ).returncode
    tail = log.read_text().splitlines()
    summary = next(
        (
            ln.strip("= ")
            for ln in reversed(tail)
            if re.search(r"\d+ (passed|failed|error)", ln)
        ),
        "",
    )
    return Result(gate, "PASS" if rc == 0 else "FAIL", summary or f"exit {rc}", log)


def migration_heads() -> Result:
    revisions: dict[str, set[str]] = {}
    for path in (ROOT / MIGRATIONS_DIR).glob("*.py"):
        values: dict[str, object] = {}
        for node in ast.parse(path.read_text()).body:
            target = (
                node.targets[0]
                if isinstance(node, ast.Assign)
                else getattr(node, "target", None)
            )
            if (
                isinstance(target, ast.Name)
                and target.id in ("revision", "down_revision")
                and node.value
            ):
                values[target.id] = ast.literal_eval(node.value)
        rev = values.get("revision")
        if not rev:
            continue
        if rev in revisions:
            return Result("migrations", "FAIL", f"duplicate revision id {rev!r}")
        down = values.get("down_revision") or ()
        revisions[str(rev)] = set(down if isinstance(down, (tuple, list)) else [down])
    referenced = set().union(*revisions.values()) if revisions else set()
    heads = sorted(set(revisions) - referenced)
    if len(heads) == 1:
        return Result("migrations", "PASS", f"single head {heads[0]}")
    return Result("migrations", "FAIL", f"{len(heads)} heads: {', '.join(heads)}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--base",
        default="origin/main",
        help="ref to diff against (default origin/main)",
    )
    ap.add_argument("--no-e2e", action="store_true", help="skip e2e suites")
    ap.add_argument(
        "--plan", action="store_true", help="print scope and planned gates, run nothing"
    )
    args = ap.parse_args()

    if args.base.startswith("origin/"):
        subprocess.run(
            ["git", "fetch", "-q", "origin", args.base.removeprefix("origin/")],
            cwd=ROOT,
            check=False,
        )
    files = changed_files(args.base)
    units, fes = scope(files)
    migrations_changed = any(f.startswith(MIGRATIONS_DIR + "/") for f in files)

    print(f"Base: {args.base} · {len(files)} changed file(s)")
    print(f"Backends/workers in scope: {', '.join(units) or 'none'}")
    print(f"Frontends in scope: {', '.join(fes) or 'none'}")
    print(f"Migrations changed: {'yes' if migrations_changed else 'no'}\n")
    if args.plan:
        return 0

    logdir = Path(tempfile.mkdtemp(prefix="verify-"))
    results = [
        run("ruff check", [sys.executable, "-m", "ruff", "check", "."], ROOT, logdir),
        run(
            "ruff format --check",
            [sys.executable, "-m", "ruff", "format", "--check", "."],
            ROOT,
            logdir,
        ),
    ]

    for fe in fes:
        if not (ROOT / "node_modules").is_dir():
            results.append(
                Result(
                    f"typecheck {fe}",
                    "BLOCKED",
                    "root node_modules missing — run `npm ci`",
                )
            )
        else:
            results.append(
                run(
                    f"typecheck {fe}",
                    ["npm", "-w", fe, "run", "typecheck"],
                    ROOT,
                    logdir,
                )
            )

    pg, ch = port_open(5432), port_open(8123)
    for unit in units:
        udir = ROOT / unit
        if not (udir / ".venv").is_dir():
            setup = run(f"setup {unit}", ["make", "setup"], udir, logdir)
            if setup.status == "FAIL":
                results.append(
                    Result(f"unit {unit}", "BLOCKED", "make setup failed", setup.log)
                )
                continue
        results.append(run(f"unit {unit}", ["make", "test-unit"], udir, logdir))

        if "test-e2e" not in make_targets(udir / "Makefile"):
            continue
        conftest = udir / "tests/e2e/conftest.py"
        text = conftest.read_text().lower() if conftest.exists() else ""
        missing = [
            name
            for name, needed, up in (
                ("Postgres :5432", "postgres", pg),
                ("ClickHouse :8123", "clickhouse", ch),
            )
            if needed in text and not up
        ]
        if args.no_e2e:
            results.append(Result(f"e2e {unit}", "SKIPPED", "--no-e2e"))
        elif missing:
            results.append(
                Result(
                    f"e2e {unit}",
                    "SKIPPED",
                    f"{', '.join(missing)} not reachable (make up / make forward-ports)",
                )
            )
        else:
            results.append(run(f"e2e {unit}", ["make", "test-e2e"], udir, logdir))

    if migrations_changed:
        results.append(migration_heads())

    width = max(len(r.gate) for r in results)
    print()
    print("Gate".ljust(width), f"{'Status':<7}", "Detail")
    for r in results:
        print(r.gate.ljust(width), f"{r.status:<7}", r.detail)
    failed = [r for r in results if r.status == "FAIL"]
    for r in failed:
        if r.log:
            print(f"  log: {r.log}")
    print(f"\nLogs: {logdir}")
    verdict = (
        "FAIL"
        if failed
        else ("PARTIAL" if any(r.status != "PASS" for r in results) else "PASS")
    )
    print(f"VERDICT: {verdict}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
