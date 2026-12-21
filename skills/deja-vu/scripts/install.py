#!/usr/bin/env python3
"""Install Déjà Vu for one or more AI coding agents.

    python install.py --agent codex                 # this project (current folder)
    python install.py --agent cursor,copilot --project ~/code/app
    python install.py --agent all --scope user      # every agent, for all your projects
    python install.py --agent claude --dry-run      # show what would change

Agents: claude, codex, gemini, antigravity, cursor, copilot, devin, cline, opencode, aider, all

What it does, per agent:
  1. copies the skill (skills/deja-vu) into that agent's skills folder;
  2. registers the hooks in that agent's hook config, pointing at the copied hook.py with the absolute path
     of the Python running this installer (so `python` vs `python3` never matters). Existing config is
     merged, never replaced, and backed up first. Re-running replaces Déjà Vu's own entries only.
Then run `deja-vu setup` (or ask the agent to "set up deja-vu") inside the agent to create the memory files.

Claude's project config is portable (uses $CLAUDE_PROJECT_DIR). The other agents' hook configs hold absolute,
machine-specific paths: in a shared repo, each teammate runs the installer once. Per-machine files
(.deja-vu/logs, .deja-vu/backups, *.bak-*) are added to .gitignore.
"""
import argparse
import filecmp
import json
import os
import re
import shlex
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_SRC = os.path.dirname(HERE)  # skills/deja-vu (this script lives in its scripts/ folder)
HOME = os.path.expanduser("~")
ALL = ["claude", "codex", "gemini", "antigravity", "cursor", "copilot", "devin", "cline", "opencode", "aider"]

# Where each agent looks for skills: (project-relative, user-absolute)
SKILL_DIRS = {
    "claude": (".claude/skills", f"{HOME}/.claude/skills"),
    "codex": (".agents/skills", f"{HOME}/.agents/skills"),
    "gemini": (".agents/skills", f"{HOME}/.agents/skills"),
    "antigravity": (".agents/skills", f"{HOME}/.gemini/config/skills"),
    "cursor": (".agents/skills", f"{HOME}/.agents/skills"),
    "copilot": (".agents/skills", f"{HOME}/.agents/skills"),
    "devin": (".agents/skills", f"{HOME}/.agents/skills"),
    "opencode": (".agents/skills", f"{HOME}/.agents/skills"),
    "cline": (".cline/skills", f"{HOME}/.cline/skills"),
}
NO_HOOKS = {
    "cline": "Cline's hooks are TypeScript SDK plugins only. Déjà Vu works there through AGENTS.md: the agent runs "
             "`deja_vu.py recall` / `check-cmd` itself (see the skill's 'Agents without hooks' section).",
    "opencode": "OpenCode's hooks are JS/TS plugins only. Déjà Vu works there through AGENTS.md: the agent runs "
                "`deja_vu.py recall` / `check-cmd` itself.",
    "aider": "Aider has no hooks or skills. Add to .aider.conf.yml:  read: [AGENTS.md, MISTAKES.md, .deja-vu/lessons.md]  "
             "(lessons are then always loaded, not matched).",
}


def fwd(p):
    return p.replace("\\", "/")


class ConfigError(Exception):
    """A config file we must not touch (unparseable, wrong shape, unwritable). The agent is skipped."""


# Only entries whose command runs our hook.py with an agent name count as ours. A user's own hook that merely
# mentions "deja-vu" or "hook.py" is left alone.
OURS_RE = re.compile(r"""[\\/]deja-vu[\\/]scripts[\\/]hook\.py['"]?\s+(?:""" + "|".join(
    ["claude", "codex", "gemini", "antigravity", "cursor", "copilot", "devin", "agent-plugins"]) + r")\b")


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def ours(entry):
    return any(OURS_RE.search(s) for s in _strings(entry))


# Finds a Python that really runs: on stock Windows `python3` is often the Microsoft Store stub.
PY_PROBE = 'for P in python3 python; do "$P" -c "" 2>/dev/null && break; done; '


def quote(path):
    """Quote a path for the shell the agent will use to run the hook command."""
    if os.name == "nt":
        return '"' + path.replace('"', '\\"') + '"'  # cmd and Git Bash both accept double quotes
    return shlex.quote(path)


def same_tree(a, b):
    """True if two folders hold the same files with the same bytes (pycache ignored)."""
    def listing(root):
        out = {}
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for f in filenames:
                if not f.endswith(".pyc"):
                    full = os.path.join(dirpath, f)
                    out[os.path.relpath(full, root)] = full
        return out
    la, lb = listing(a), listing(b)
    return la.keys() == lb.keys() and all(filecmp.cmp(la[k], lb[k], shallow=False) for k in la)


class Installer:
    def __init__(self, project, scope, dry):
        self.project, self.scope, self.dry = project, scope, dry
        self.py = fwd(sys.executable)
        self.stamp = time.strftime("%Y-%m-%d-%H%M%S")
        self.copied = {}
        self.failed = []

    def log(self, msg):
        print(("[dry-run] " if self.dry else "") + msg)

    def p(self, rel, user):
        return os.path.join(self.project, rel) if self.scope == "project" else user

    # -------------------------------------------------- files
    def skill_dest(self, agent):
        project_rel, user_abs = SKILL_DIRS[agent]
        base = os.path.join(self.project, project_rel) if self.scope == "project" else user_abs
        return os.path.join(base, "deja-vu")

    def check_skill_dest(self, dest):
        src, d = os.path.normcase(os.path.abspath(SKILL_SRC)), os.path.normcase(os.path.abspath(dest))
        if d != src and (d.startswith(src + os.sep) or src.startswith(d + os.sep)):
            raise ConfigError(f"refusing to install into {fwd(dest)}: it is inside (or contains) the skill's own source folder")

    def unique_backup(self, path):
        candidate, n = f"{path}.bak-{self.stamp}", 1
        while os.path.exists(candidate):
            n += 1
            candidate = f"{path}.bak-{self.stamp}-{n}"
        return candidate

    def copy_skill(self, agent):
        dest = self.skill_dest(agent)
        if dest in self.copied:
            return dest
        self.copied[dest] = True
        if os.path.normcase(os.path.abspath(dest)) == os.path.normcase(os.path.abspath(SKILL_SRC)):
            return dest  # running from the installed copy: nothing to copy
        if os.path.isdir(dest) and same_tree(SKILL_SRC, dest):
            self.log(f"skill already up to date -> {fwd(dest)}")
            return dest
        self.log(f"skill -> {fwd(dest)}")
        if not self.dry:
            if os.path.isdir(dest):
                # Never delete: the old copy may hold the user's edits. Keep it outside any skills folder,
                # so agents don't load it as a second "deja-vu" skill.
                root = os.path.join(self.project, ".deja-vu") if self.scope == "project" else os.path.join(HOME, ".deja-vu")
                backup = self.unique_backup(os.path.join(root, "backups", f"skill-{agent}"))
                os.makedirs(os.path.dirname(backup), exist_ok=True)
                shutil.move(dest, backup)
                self.log(f"previous skill copy backed up -> {fwd(backup)}")
            shutil.copytree(SKILL_SRC, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        return dest

    def hook_path(self, agent):
        return fwd(os.path.join(self.skill_dest(agent), "scripts", "hook.py"))

    def cmd(self, agent, *extra):
        return " ".join([quote(self.py), quote(self.hook_path(agent)), agent, *extra])

    def load_json(self, path):
        """Parse a config strictly. Anything we can't safely round-trip raises ConfigError (file left untouched)."""
        if os.path.isdir(path):
            raise ConfigError(f"{fwd(path)} is a folder, expected a JSON file")
        if not os.path.exists(path):
            return {}
        try:
            with open(path, encoding="utf-8-sig") as f:
                text = f.read().strip()
        except (OSError, UnicodeDecodeError) as e:
            raise ConfigError(f"cannot read {fwd(path)} as UTF-8 ({e.__class__.__name__}); fix or move it, then re-run")
        if not text:
            return {}
        try:
            data = json.loads(text)
        except ValueError as e:
            raise ConfigError(f"{fwd(path)} is not plain JSON ({e}). Comments and trailing commas can't be kept "
                              "safely; remove them or add the hooks by hand (see the skill's setup step), then re-run")
        if not isinstance(data, dict):
            raise ConfigError(f"{fwd(path)} holds a {type(data).__name__}, expected a JSON object")
        if os.path.exists(path) and not os.access(path, os.W_OK):
            raise ConfigError(f"{fwd(path)} is read-only")
        return data

    @staticmethod
    def events_of(container, key, path):
        hooks = container.setdefault(key, {}) if key else container
        if not isinstance(hooks, dict):
            raise ConfigError(f"'{key}' in {fwd(path)} is a {type(hooks).__name__}, expected an object")
        return hooks

    @staticmethod
    def merge_events(hooks, new, path):
        """hooks: {event: [entries]}; drop only our old entries, append the new ones."""
        for ev, entries in new.items():
            current = hooks.get(ev, [])
            if current is None:
                current = []
            if not isinstance(current, list):
                raise ConfigError(f"event '{ev}' in {fwd(path)} is a {type(current).__name__}, expected a list")
            hooks[ev] = [e for e in current if not ours(e)] + entries

    # -------------------------------------------------- plan: build every change before writing anything
    def plan(self, agent):
        """Return [(path, new_data)] for this agent, or raise ConfigError. Nothing is written here."""
        p = self.p
        claude_like = lambda c, matchers, timeout=10: {  # noqa: E731
            ev: [dict(({"matcher": m} if m else {}), hooks=[{"type": "command", "command": c, "timeout": timeout}])]
            for ev, m in matchers.items()}
        four = {"UserPromptSubmit": None, "SessionStart": None, "PostToolUse": None, "PreToolUse": None}
        writes = []

        def merged(path, key, new):
            data = self.load_json(path)
            self.merge_events(self.events_of(data, key, path), new, path)
            writes.append((path, data))

        if agent == "claude":
            # Project scope: no machine paths, so .claude/settings.json can be committed and work for teammates.
            # Claude runs hook commands in bash (Git Bash on Windows) and sets CLAUDE_PROJECT_DIR.
            c = (PY_PROBE + '"$P" "$CLAUDE_PROJECT_DIR/.claude/skills/deja-vu/scripts/hook.py" claude'
                 if self.scope == "project" else self.cmd("claude"))
            merged(p(".claude/settings.json", f"{HOME}/.claude/settings.json"), "hooks", claude_like(c, {
                "UserPromptSubmit": None, "SessionStart": "startup|clear|compact",
                "PostToolUse": "Read|Edit|Write|MultiEdit|Bash|PowerShell",
                "PreToolUse": "Bash|PowerShell|Read|Edit|Write|MultiEdit|Grep"}))
            # Devin reads Claude's settings too: drop any Déjà Vu entries from Devin's own config so hooks don't fire twice.
            for devin_path, key in ((p(".devin/hooks.v1.json", f"{HOME}/.config/devin/hooks.v1.json"), None),
                                    (p(".devin/config.json", f"{HOME}/.config/devin/config.json"), "hooks")):
                if os.path.exists(devin_path):
                    data = self.load_json(devin_path)
                    hooks = self.events_of(data, key, devin_path) if key is None or key in data else {}
                    if any(isinstance(v, list) and any(ours(e) for e in v) for v in hooks.values()):
                        for ev in list(hooks):
                            if isinstance(hooks[ev], list):
                                hooks[ev] = [e for e in hooks[ev] if not ours(e)]
                        writes.append((devin_path, data))
                        self.log(f"devin: removed Déjà Vu entries from {fwd(devin_path)} (Devin runs the Claude hooks)")
        elif agent == "codex":
            merged(p(".codex/hooks.json", f"{HOME}/.codex/hooks.json"), "hooks", claude_like(self.cmd("codex"), four))
        elif agent == "devin":
            claude_cfg = p(".claude/settings.json", f"{HOME}/.claude/settings.json")
            try:
                claude_hooks = self.load_json(claude_cfg).get("hooks", {})
            except ConfigError:
                claude_hooks = {}
            if isinstance(claude_hooks, dict) and any(
                    isinstance(v, list) and any(ours(e) for e in v) for v in claude_hooks.values()):
                self.log("devin: skipped hook config; Devin already runs the Claude hooks in "
                         f"{fwd(claude_cfg)} (it reads Claude settings), and a second copy would fire twice.")
                return writes
            if self.scope == "project":
                merged(p(".devin/hooks.v1.json", ""), None, claude_like(self.cmd("devin"), four))
            else:
                merged(f"{HOME}/.config/devin/config.json", "hooks", claude_like(self.cmd("devin"), four))
        elif agent == "gemini":
            merged(p(".gemini/settings.json", f"{HOME}/.gemini/settings.json"), "hooks", claude_like(
                self.cmd("gemini"), {"BeforeAgent": None, "SessionStart": None, "AfterTool": None, "BeforeTool": None},
                timeout=10000))
        elif agent == "antigravity":
            path = p(".agents/hooks.json", f"{HOME}/.gemini/config/hooks.json")
            data = self.load_json(path)
            group = data.setdefault("deja-vu", {})
            if not isinstance(group, dict):
                raise ConfigError(f"'deja-vu' in {fwd(path)} is a {type(group).__name__}, expected an object")
            group.setdefault("enabled", True)  # keep the user's choice if they disabled it
            entry = [{"hooks": [{"type": "command", "command": self.cmd("antigravity"), "timeout": 10}]}]
            self.merge_events(group, {ev: [dict(e) for e in entry] for ev in ("SessionStart", "PreInvocation", "PreToolUse")}, path)
            writes.append((path, data))
        elif agent == "cursor":
            path = p(".cursor/hooks.json", f"{HOME}/.cursor/hooks.json")
            data = self.load_json(path)
            data.setdefault("version", 1)
            c = self.cmd("cursor")
            self.merge_events(self.events_of(data, "hooks", path), {
                ev: [{"command": c, "timeout": 10}]
                for ev in ("sessionStart", "preToolUse", "postToolUse", "beforeShellExecution", "beforeReadFile")}, path)
            writes.append((path, data))
        elif agent == "copilot":
            path = p(".github/hooks/deja-vu.json", f"{HOME}/.copilot/hooks/deja-vu.json")
            data = self.load_json(path)
            data.setdefault("version", 1)
            hook = self.hook_path("copilot")
            ps = lambda s: "'" + s.replace("'", "''") + "'"  # noqa: E731  PowerShell single-quote escaping
            self.merge_events(self.events_of(data, "hooks", path), {ev: [{
                "type": "command", "timeoutSec": 10,
                "bash": f"{quote(self.py)} {quote(hook)} copilot {ev}",
                "powershell": f"& {ps(self.py)} {ps(hook)} copilot {ev}"}]
                for ev in ("sessionStart", "preToolUse", "postToolUse")}, path)
            writes.append((path, data))
        return writes

    def save_json(self, path, data):
        self.log(f"hooks -> {fwd(path)}")
        if self.dry:
            return
        if os.path.exists(path):
            shutil.copy2(path, self.unique_backup(path))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")

    GITIGNORE = [".deja-vu/logs/", ".deja-vu/backups/", "*.bak-20*"]

    def gitignore(self):
        """Keep per-machine files (logs, backups) out of git. Appends only missing lines; never rewrites."""
        if self.scope != "project":
            return
        path = os.path.join(self.project, ".gitignore")
        try:
            have = open(path, encoding="utf-8-sig").read() if os.path.exists(path) else ""
        except (OSError, UnicodeDecodeError) as e:
            self.log(f".gitignore not updated ({e}); add these yourself: {' '.join(self.GITIGNORE)}")
            return
        missing = [x for x in self.GITIGNORE if x not in have.splitlines()]
        if not missing:
            return
        self.log(f".gitignore += {' '.join(missing)}")
        if not self.dry:
            with open(path, "a", encoding="utf-8") as f:
                f.write(("" if not have or have.endswith("\n") else "\n") + "# Déjà Vu (per-machine)\n" + "\n".join(missing) + "\n")

    def install(self, agent):
        try:
            if agent in SKILL_DIRS:
                self.check_skill_dest(self.skill_dest(agent))
            writes = [] if agent in NO_HOOKS else self.plan(agent)  # validate everything first
        except ConfigError as e:
            self.failed.append(agent)
            self.log(f"{agent}: SKIPPED, nothing changed. {e}")
            return
        if agent in SKILL_DIRS:
            self.copy_skill(agent)
        if agent in NO_HOOKS:
            self.log(f"{agent}: {NO_HOOKS[agent]}")
        for path, data in writes:
            self.save_json(path, data)


def parse_agents(raw):
    out = []
    for x in raw.split(","):
        x = x.strip().lower()
        if not x:
            continue
        for a in (ALL if x == "all" else [x]):
            if a not in out:
                out.append(a)
    return out


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Install Déjà Vu for AI coding agents.")
    ap.add_argument("--agent", required=True, help="comma list, or 'all': " + ", ".join(ALL))
    ap.add_argument("--scope", choices=["project", "user"], type=str.lower, default="project")
    ap.add_argument("--project", default=os.getcwd())
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    agents = parse_agents(a.agent)
    if not agents:
        ap.error("no agent given; use e.g. --agent codex, or --agent all")
    bad = [x for x in agents if x not in ALL]
    if bad:
        ap.error(f"unknown agent(s): {', '.join(bad)}")
    project = os.path.abspath(os.path.expanduser(a.project))
    if os.path.exists(project) and not os.path.isdir(project):
        ap.error(f"--project must be a folder: {project}")
    inst = Installer(project, a.scope, a.dry_run)
    for agent in agents:
        print(f"\n== {agent}")
        inst.install(agent)
    inst.gitignore()
    machine = [x for x in agents if x not in NO_HOOKS and x != "claude" and x not in inst.failed]
    if a.scope == "project" and machine:
        print(f"\nNote: the hook configs for {', '.join(machine)} contain paths on this machine. In a shared repo,"
              " each teammate should run this installer once (Claude's config is portable and safe to commit).")
    if inst.failed:
        print(f"\nDone, but skipped: {', '.join(inst.failed)} (see messages above; their files were not changed).")
        sys.exit(1)
    print("\nDone. Next: open your agent in the project and say \"set up deja-vu\" (or /deja-vu setup in Claude).")


if __name__ == "__main__":
    main()
