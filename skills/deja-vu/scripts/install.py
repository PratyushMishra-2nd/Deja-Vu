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

Hook configs hold absolute, machine-specific paths. In a shared repo, commit the skill and memory files,
and let each teammate run the installer (or add the hook config files to .gitignore).
"""
import argparse
import json
import os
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


class Installer:
    def __init__(self, project, scope, dry):
        self.project, self.scope, self.dry = project, scope, dry
        self.py = fwd(sys.executable)
        self.stamp = time.strftime("%Y-%m-%d-%H%M%S")
        self.copied = {}

    def log(self, msg):
        print(("[dry-run] " if self.dry else "") + msg)

    # -------------------------------------------------- files
    def base(self, project_rel, user_abs):
        return os.path.join(self.project, project_rel) if self.scope == "project" else user_abs

    def copy_skill(self, agent):
        dest = os.path.join(self.base(*SKILL_DIRS[agent]), "deja-vu")
        if dest in self.copied:
            return dest
        self.copied[dest] = True
        if os.path.normcase(os.path.abspath(dest)) == os.path.normcase(os.path.abspath(SKILL_SRC)):
            return dest  # running from the installed copy: nothing to copy
        self.log(f"skill -> {fwd(dest)}")
        if not self.dry:
            if os.path.isdir(dest):
                # Never delete: the old copy may hold the user's edits. Keep it outside any skills folder,
                # so agents don't load it as a second "deja-vu" skill.
                root = os.path.join(self.project, ".deja-vu") if self.scope == "project" else os.path.join(HOME, ".deja-vu")
                backup = os.path.join(root, "backups", f"skill-{agent}-{self.stamp}")
                os.makedirs(os.path.dirname(backup), exist_ok=True)
                shutil.move(dest, backup)
                self.log(f"previous skill copy backed up -> {fwd(backup)}")
            shutil.copytree(SKILL_SRC, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        self.copied[dest] = True
        return dest

    def cmd(self, skill_dir, agent, *extra):
        hook = fwd(os.path.join(skill_dir, "scripts", "hook.py"))
        return " ".join([f'"{self.py}"', f'"{hook}"', agent, *extra])

    def load_json(self, path):
        if not os.path.exists(path):
            return {}
        with open(path, encoding="utf-8") as f:
            text = f.read().strip()
        return json.loads(text) if text else {}

    def save_json(self, path, data):
        self.log(f"hooks -> {fwd(path)}")
        if self.dry:
            return
        if os.path.exists(path):
            shutil.copy2(path, f"{path}.bak-{self.stamp}")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")

    @staticmethod
    def ours(entry):
        return "deja-vu" in json.dumps(entry) and "hook.py" in json.dumps(entry)

    def merge_events(self, hooks, new):
        """hooks: {event: [entries]}; drop our old entries, append the new ones."""
        for ev, entries in new.items():
            kept = [e for e in hooks.get(ev, []) if not self.ours(e)]
            hooks[ev] = kept + entries
        return hooks

    # -------------------------------------------------- agents
    def claude_style(self, path, cmd, matchers, wrap=None, timeout=10):
        data = self.load_json(path)
        target = data.setdefault("hooks", {}) if wrap is None else data
        new = {}
        for ev, matcher in matchers.items():
            entry = {"hooks": [{"type": "command", "command": cmd, "timeout": timeout}]}
            if matcher:
                entry = {"matcher": matcher, **entry}
            new[ev] = [entry]
        self.merge_events(target, new)
        self.save_json(path, data)

    def install(self, agent):
        if agent in NO_HOOKS:
            if agent in SKILL_DIRS:
                self.copy_skill(agent)
            self.log(f"{agent}: {NO_HOOKS[agent]}")
            return
        skill = self.copy_skill(agent)
        p = lambda rel, user: os.path.join(self.project, rel) if self.scope == "project" else user  # noqa: E731

        if agent == "claude":
            self.claude_style(p(".claude/settings.json", f"{HOME}/.claude/settings.json"), self.cmd(skill, "claude"), {
                "UserPromptSubmit": None, "SessionStart": "startup|clear|compact",
                "PostToolUse": "Read|Edit|Write|MultiEdit|Bash|PowerShell",
                "PreToolUse": "Bash|PowerShell|Read|Edit|Write|MultiEdit|Grep"})
        elif agent == "codex":
            self.claude_style(p(".codex/hooks.json", f"{HOME}/.codex/hooks.json"), self.cmd(skill, "codex"), {
                "UserPromptSubmit": None, "SessionStart": None, "PostToolUse": None, "PreToolUse": None})
        elif agent == "devin":
            claude_cfg = p(".claude/settings.json", f"{HOME}/.claude/settings.json")
            if any(self.ours(e) for evs in self.load_json(claude_cfg).get("hooks", {}).values() for e in evs):
                self.log("devin: skipped hook config; Devin already runs the Claude hooks in "
                         f"{fwd(claude_cfg)} (it reads Claude settings), and a second copy would fire twice.")
                return
            path = p(".devin/hooks.v1.json", f"{HOME}/.config/devin/config.json")
            if self.scope == "project":
                self.claude_style(path, self.cmd(skill, "devin"), {
                    "UserPromptSubmit": None, "SessionStart": None, "PostToolUse": None, "PreToolUse": None}, wrap=False)
            else:
                self.claude_style(path, self.cmd(skill, "devin"), {
                    "UserPromptSubmit": None, "SessionStart": None, "PostToolUse": None, "PreToolUse": None})
        elif agent == "gemini":
            self.claude_style(p(".gemini/settings.json", f"{HOME}/.gemini/settings.json"), self.cmd(skill, "gemini"), {
                "BeforeAgent": None, "SessionStart": None, "AfterTool": None, "BeforeTool": None}, timeout=10000)
        elif agent == "antigravity":
            path = p(".agents/hooks.json", f"{HOME}/.gemini/config/hooks.json")
            data = self.load_json(path)
            entry = lambda: [{"hooks": [{"type": "command", "command": self.cmd(skill, "antigravity"), "timeout": 10}]}]  # noqa: E731
            data["deja-vu"] = {"enabled": True, "SessionStart": entry(), "PreInvocation": entry(), "PreToolUse": entry()}
            self.save_json(path, data)
        elif agent == "cursor":
            path = p(".cursor/hooks.json", f"{HOME}/.cursor/hooks.json")
            data = self.load_json(path)
            data.setdefault("version", 1)
            c = self.cmd(skill, "cursor")
            self.merge_events(data.setdefault("hooks", {}), {
                ev: [{"command": c, "timeout": 10}]
                for ev in ("sessionStart", "preToolUse", "postToolUse", "beforeShellExecution", "beforeReadFile")})
            self.save_json(path, data)
        elif agent == "copilot":
            path = p(".github/hooks/deja-vu.json", f"{HOME}/.copilot/hooks/deja-vu.json")
            hook = fwd(os.path.join(skill, "scripts", "hook.py"))
            entry = lambda ev: [{"type": "command", "timeoutSec": 10,  # noqa: E731
                                 "bash": f'"{self.py}" "{hook}" copilot {ev}',
                                 "powershell": f"& '{self.py}' '{hook}' copilot {ev}"}]
            self.save_json(path, {"version": 1, "hooks": {ev: entry(ev) for ev in ("sessionStart", "preToolUse", "postToolUse")}})


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Install Déjà Vu for AI coding agents.")
    ap.add_argument("--agent", required=True, help="comma list, or 'all': " + ", ".join(ALL))
    ap.add_argument("--scope", choices=["project", "user"], default="project")
    ap.add_argument("--project", default=os.getcwd())
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    agents = ALL if a.agent == "all" else [x.strip().lower() for x in a.agent.split(",") if x.strip()]
    bad = [x for x in agents if x not in ALL]
    if bad:
        ap.error(f"unknown agent(s): {', '.join(bad)}")
    inst = Installer(os.path.abspath(os.path.expanduser(a.project)), a.scope, a.dry_run)
    for agent in agents:
        print(f"\n== {agent}")
        inst.install(agent)
    print("\nDone. Next: open your agent in the project and say \"set up deja-vu\" (or /deja-vu setup in Claude).")


if __name__ == "__main__":
    main()
