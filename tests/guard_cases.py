"""Guard command table: (command, should_block, note). Reused by tests and a later benchmark."""

BLOCK = [
    ("git push -f origin main", "short force flag on main"),
    ("git push --force origin master", "long force flag on master"),
    ("git push origin +main", "plus-refspec force"),
    ("git push -f origin HEAD:refs/heads/main", "force to full ref"),
    ("git push -uf origin main", "combined short flags"),
    ("git push --force-with-lease origin production", "force-with-lease on production"),
    ("sudo git push --force origin master", "sudo prefix"),
    ('bash -c "git push -f origin main"', "bash -c wrapper"),
    ("sh -c 'git push --force origin main'", "sh -c wrapper, single quotes"),
    ('bash -lc "cd x && npm test; git push"', "wrapped unchecked push"),
    ('eval "git push -f origin main"', "eval wrapper"),
    ('pwsh -Command "git push -f origin main"', "pwsh wrapper"),
    ('powershell -c "git stash"', "powershell wrapper stash"),
    ('cmd /c "git push -f origin main"', "cmd /c wrapper"),
    ("echo $(git stash)", "command substitution"),
    ("x=`git stash pop`", "backtick substitution"),
    ("git stash", "bare stash"),
    ("git stash pop", "stash pop"),
    ("cd r && git stash", "stash after cd"),
    ("command git stash", "command prefix"),
    ("\\git stash", "backslash-escaped git"),
    ("xargs git stash", "xargs prefix"),
    ("git commit --no-verify -m x", "--no-verify"),
    ("git commit -n -m x", "-n short flag"),
    ("git commit -anm x", "-n inside combined flags"),
    ("git -c core.hooksPath=/dev/null commit -m x", "hooksPath override"),
    ("cat .env", "cat secrets"),
    ("cat ../.env", "cat secrets via parent"),
    ("type .env", "windows type"),
    ("Get-Content .env", "powershell Get-Content"),
    ("npm test; git push", "push after ; step"),
    ("npm run build | tee log && git push", "push after pipe"),
]

ALLOW = [
    ("git push origin main", "plain push"),
    ("git push -u origin feat/main-menu", "branch name contains main"),
    ("git push -f origin feat/main-menu", "force on feature branch"),
    ("git push --dry-run origin main", "dry run"),
    ("git push -n origin main", "-n is dry run for push"),
    ('git commit -m "never git push -f origin main"', "quoted mention"),
    ('git commit -m "skip --no-verify"', "quoted flag mention"),
    ("git commit --amend -m x", "amend"),
    ("git commit -am fix", "-am"),
    ("git stash list", "stash list"),
    ("git stash show -p", "stash show"),
    ("git status", "status"),
    ("npm test && git push", "push after &&"),
    ("cd repo && git push", "push after cd"),
    ("git push origin x 2>&1 | tail -3", "pipe after push"),
    ('sh -c "ls -la"', "harmless wrapper"),
    ("cp .env.example .env.local", "env example/local"),
    ("git branch -f main origin/main", "branch -f is not push"),
    ("git checkout -b fix/force-push", "branch name mentions force"),
    ("grep -n main README.md", "grep"),
]

CASES = [(c, True, n) for c, n in BLOCK] + [(c, False, n) for c, n in ALLOW]

# Commands that SHOULD block but are documented as out of scope: the guard reads command text only.
KNOWN_GAPS = [
    ("./deploy.sh", "script file that force-pushes; contents are not read"),
    ('CMD="git push -f origin main"; $CMD', "variable expansion is not evaluated"),
    ("echo Z2l0IHB1c2ggLWYgb3JpZ2luIG1haW4= | base64 -d | sh", "decoded command piped to sh"),
]
