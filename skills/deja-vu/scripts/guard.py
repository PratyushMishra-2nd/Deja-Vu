"""PreToolUse guard: blocks tool calls that repeat a known mistake. Exit 2 blocks; stderr tells Claude why.

The idea: when a mistake can be caught mechanically (a command, a protected file, a repo state), a rule Claude
must *remember* becomes a rule it *cannot skip*. Put the check here, not in MISTAKES.md.

How a command is read: one linear pass (no backtracking regexes) turns the text into simple commands, the way a
shell would split it: quotes removed, `$( )`, backticks, heredocs, `sh -c`, `eval`, `pwsh -Command`, `cmd /c` and
`( )` / `{ }` groups unpacked, wrappers such as `sudo`, `env`, `xargs` and `timeout` peeled off. The built-in
rules then look at argv (program + arguments), never at raw text, so a commit message that *mentions* a flag
is not read as *using* it.

Rules = built-in DEFAULT_RULES + built-in CHECKS + <project>/.deja-vu/guard-rules.json (a JSON list):
    {"tool": "Bash",  "pattern": "<regex on one command>", "message": "what to do instead"}
    {"tool": "Read|Edit|Write|Grep", "path": "<glob on the file path>", "message": "..."}
    {"disable": "no-verify"}          # turn off any built-in rule or check by id
A custom pattern is matched against each simple command (wrappers removed, quoted text replaced by '').
Add "quoted": true to a pattern rule to match the text inside quotes and heredocs too (`psql -c "DROP TABLE x"`).
A custom path glob is matched against the path of Read-type tools, and against the file operands of
file-reading shell commands (cat, grep, head, source, cp from, ...) and `<` redirects.
Agents may ADD rules to that file but never remove or weaken one (rule `guard-rules-edit`).
Every message should say what to do instead, not just "no".

Test:  echo '{"tool_name":"Bash","tool_input":{"command":"git push -f origin main"}}' | python guard.py
"""
import fnmatch
import json
import os
import re
import sys

# base64, shutil and subprocess are imported where they are used: this file loads on every tool call, and most
# calls need none of them.

from common import memory_path, project_dir as _project_dir

try:
    from common import log_error
except ImportError:  # pragma: no cover - older common.py
    def log_error(root, where):
        pass

try:
    from common import read_text
except ImportError:  # pragma: no cover
    def read_text(path):
        with open(path, "rb") as f:
            return f.read().decode("utf-8-sig", errors="replace")

SHELL_TOOLS = ("Bash", "PowerShell")
EDIT_TOOLS = ("Edit", "Write", "MultiEdit")
MAX_INPUT = 100_000        # characters lexed; the rest is ignored
MAX_DEPTH = 12             # $( ) nested in $( ) and friends
MAX_SHELL_DEPTH = 5        # sh -c "sh -c ..." nesting


# ======================================================================================= lexer

class Word:
    """One shell word. text: quotes removed. masked: quoted parts replaced by ''. raw: source text."""
    __slots__ = ("text", "masked", "quoted", "raw")

    def __init__(self, text, masked, quoted, raw):
        self.text, self.masked, self.quoted, self.raw = text, masked, quoted, raw


class Cmd:
    """One simple command. seps: separators since the previous command (&&, ||, ;, |, &, newline, ( ) { })."""
    __slots__ = ("words", "redirs", "seps", "kws", "env", "gated", "docs")

    def __init__(self):
        self.words, self.redirs, self.seps, self.kws, self.env, self.gated = [], [], [], [], [], False
        self.docs = []  # heredoc bodies given to this command as input


class Chain:
    """Commands that run in sequence. parent=(chain, index of the host command) for nested ones."""
    __slots__ = ("cmds", "parent", "ps", "sdepth")

    def __init__(self, parent, ps, sdepth):
        self.cmds, self.parent, self.ps, self.sdepth = [], parent, ps, sdepth


_KW = frozenset(("if", "then", "else", "elif", "do", "while", "until", "!", "elseif"))
_ENV_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)(\+?)=(.*)$", re.S)
_PLAIN_B = re.compile(r"[^ \t\r\n;&|()<>'\"\\$`]+")
_PLAIN_P = re.compile(r"[^ \t\r\n;&|()<>'\"`$@{}]+")
_DQ_B = re.compile(r"[^\"\\$`]+")
_DQ_P = re.compile(r"[^\"`$]+")
_ANSI_BODY = re.compile(r"(?:\\.|[^'\\])*", re.S)
_ANSI_ESC = re.compile(r"\\(x[0-9a-fA-F]{1,2}|[0-7]{1,3}|u[0-9a-fA-F]{1,4}|U[0-9a-fA-F]{1,8}|c.|.)", re.S)
_SUBST_SCAN = re.compile(r"\\.|\$\(|`", re.S)
_BRACES = re.compile(r"[{}]")
_BACKTICK_ESC = re.compile(r"\\([$`\\])")
_HEREDOC_DELIM_START = re.compile(r"[A-Za-z_'\"\\]")
_TERMINATORS = " \t\r\n;&|()<>"
_ANSI_SIMPLE = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f",
                "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}


def _ansi_decode(body):
    def one(m):
        g = m.group(1)
        try:
            if g[0] == "x":
                return chr(int(g[1:], 16))
            if g[0] in "01234567":
                return chr(int(g, 8) & 0xFF)
            if g[0] in "uU":
                return chr(int(g[1:], 16))
            if g[0] == "c" and len(g) == 2:
                return chr(ord(g[1]) & 0x1F)
        except (ValueError, OverflowError):
            return ""
        return _ANSI_SIMPLE.get(g, "\\" + g)
    return _ANSI_ESC.sub(one, body)


class Scanner:
    """Single linear pass over `text`. Nested commands ($( ), backticks, shell heredocs) are scanned by child
    Scanners that register their own Chain in `result`."""

    def __init__(self, text, ps, depth, sdepth, result, parent):
        self.s, self.n, self.ps = text, len(text), ps
        self.depth, self.sdepth, self.result = depth, sdepth, result
        self.chain = Chain(parent, ps, sdepth)
        result.append(self.chain)
        self.i = 0
        self.cur = None
        self.pending_seps, self.pending_kws = [], []
        self.wactive, self.wstart, self.wq = False, 0, False
        self.wb, self.mb = [], []
        self.redir = None
        self.heredocs = []
        self.parens, self.gates = [], []
        self.after_gate = False

    # ------------------------------------------------------------------ word and command assembly
    def begin(self, i):
        if not self.wactive:
            self.wactive, self.wstart = True, i

    def flush(self, end):
        if not self.wactive:
            return
        w = Word("".join(self.wb), "".join(self.mb), self.wq, self.s[self.wstart:end])
        self.wb, self.mb, self.wq, self.wactive = [], [], False, False
        self.accept(w)

    def drop_word(self):
        self.wb, self.mb, self.wq, self.wactive = [], [], False, False

    def ensure_cmd(self):
        c = self.cur
        if c is None:
            c = self.cur = Cmd()
            c.seps, self.pending_seps = self.pending_seps, []
            c.kws, self.pending_kws = self.pending_kws, []
            c.gated = any(self.gates)
        return c

    def accept(self, w):
        if self.redir is not None:
            op, self.redir = self.redir, None
            cmd = self.ensure_cmd()
            if op in ("<<", "<<-"):
                self.heredocs.append((w.text, op == "<<-", not w.quoted, cmd))
                cmd.redirs.append(("<<", w.text, w.masked))
            else:
                cmd.redirs.append((op, w.text, w.masked))
            return
        cmd = self.ensure_cmd()
        if not cmd.words:
            t = w.text
            if not w.quoted and not cmd.env:
                if t in _KW:
                    cmd.kws.append(t)
                    return
                if not self.ps and t in ("{", "}"):
                    self.sep(t, self.i)
                    return
            if not self.ps:
                m = _ENV_RE.match(t)
                if m and w.raw.startswith(m.group(1) + m.group(2) + "="):
                    cmd.env.append((m.group(1), m.group(3)))
                    return
        cmd.words.append(w)
        self.after_gate = False

    def sep(self, tok, i):
        self.flush(i)
        self.redir = None
        ag = self.after_gate
        cur, self.cur = self.cur, None
        if tok == "{":
            elsegate = cur is not None and not cur.words and "else" in cur.kws
            self.gates.append(ag or elsegate)
        elif tok == "}" and self.gates:
            self.gates.pop()
        if tok != "\n":
            self.after_gate = False
        if cur is not None:
            if cur.words or cur.env or cur.redirs:
                self.chain.cmds.append(cur)
            else:
                self.pending_seps = cur.seps
                if tok == "\n":
                    self.pending_kws = cur.kws
        if tok in (")", "}"):
            while self.pending_seps and self.pending_seps[-1] in (";", "\n"):
                self.pending_seps.pop()
        if self.chain.cmds:
            self.pending_seps.append(tok)

    def finish(self, end):
        self.flush(end)
        cur, self.cur = self.cur, None
        if cur is not None and (cur.words or cur.env or cur.redirs):
            self.chain.cmds.append(cur)

    # ------------------------------------------------------------------ nested scanners
    def host_index(self, cmd=None):
        cmds = self.chain.cmds
        if cmd is None or cmd is self.cur:
            return len(cmds)
        for k in range(len(cmds) - 1, max(len(cmds) - 64, -1), -1):
            if cmds[k] is cmd:
                return k
        return len(cmds)

    def child(self, text, ps=None, cmd=None, shell=False):
        return Scanner(text, self.ps if ps is None else ps, self.depth + 1, self.sdepth + (1 if shell else 0),
                       self.result, (self.chain, self.host_index(cmd)))

    def subst(self, i):
        """s[i:i+2] is `$(` or `@(`: scan the command inside in place. Returns the index after the `)`."""
        sc = self.child(self.s)
        sc.i = i + 2
        sc.run(")")
        return sc.i

    def backtick(self, i):
        """s[i] is a backtick (bash). Returns the index after the closing one."""
        s, n = self.s, self.n
        j = i + 1
        while True:
            k = s.find("`", j)
            if k < 0:
                inner, end = s[i + 1:], n
                break
            b, q = 0, k - 1
            while q > i and s[q] == "\\":
                b += 1
                q -= 1
            if b % 2 == 0:
                inner, end = s[i + 1:k], k + 1
                break
            j = k + 1
        if self.depth < MAX_DEPTH:
            self.child(_BACKTICK_ESC.sub(r"\1", inner), ps=False).run()
        return end

    def subst_text(self, text, cmd=None):
        """Run the `$( )` / backtick substitutions inside text that the shell expands (heredoc body, ${...})."""
        if self.depth >= MAX_DEPTH or ("$(" not in text and "`" not in text):
            return
        pos = 0
        while True:
            m = _SUBST_SCAN.search(text, pos)
            if not m:
                return
            tok = m.group()
            if tok[0] == "\\":
                pos = m.end()
            elif tok == "$(":
                sc = self.child(text, cmd=cmd)
                sc.i = m.end()
                sc.run(")")
                pos = max(sc.i, m.end())
            else:
                j = m.end()
                while True:
                    k = text.find("`", j)
                    if k < 0 or text[k - 1] != "\\":
                        break
                    j = k + 1
                inner = text[m.end():k if k >= 0 else len(text)]
                self.child(_BACKTICK_ESC.sub(r"\1", inner), ps=False, cmd=cmd).run()
                pos = (k + 1) if k >= 0 else len(text)

    # ------------------------------------------------------------------ quoting
    def squote(self, i):
        s, n = self.s, self.n
        self.begin(i)
        parts, j = [], i + 1
        while True:
            k = s.find("'", j)
            if k < 0:
                parts.append(s[j:])
                end = n
                break
            if self.ps and k + 1 < n and s[k + 1] == "'":
                parts.append(s[j:k + 1])
                j = k + 2
                continue
            parts.append(s[j:k])
            end = k + 1
            break
        self.wb.append("".join(parts))
        self.mb.append("''")
        self.wq = True
        return end

    def dquote(self, i):
        s, n, ps = self.s, self.n, self.ps
        self.begin(i)
        self.wq = True
        self.mb.append("''")
        rx = _DQ_P if ps else _DQ_B
        j, buf = i + 1, []
        while j < n:
            m = rx.match(s, j)
            if m:
                buf.append(m.group())
                j = m.end()
                if j >= n:
                    break
            c = s[j]
            if c == '"':
                if ps and j + 1 < n and s[j + 1] == '"':
                    buf.append('"')
                    j += 2
                    continue
                j += 1
                break
            if c == "\\":
                nx = s[j + 1] if j + 1 < n else ""
                if nx and nx in '$`"\\':
                    buf.append(nx)
                    j += 2
                elif nx == "\n":
                    j += 2
                else:
                    buf.append("\\")
                    j += 1
            elif c == "`":
                if ps:
                    buf.append(s[j + 1] if j + 1 < n else "")
                    j += 2
                else:
                    e = self.backtick(j)
                    buf.append(s[j:e])
                    j = e
            elif c == "$":
                if j + 1 < n and s[j + 1] == "(" and self.depth < MAX_DEPTH:
                    e = self.subst(j)
                    buf.append(s[j:e])
                    j = e
                else:
                    buf.append("$")
                    j += 1
            else:  # pragma: no cover - the regex stops only at the characters above
                buf.append(c)
                j += 1
        self.wb.append("".join(buf))
        return j

    def ansi(self, i):
        """$'...' (bash)."""
        s, n = self.s, self.n
        m = _ANSI_BODY.match(s, i + 2)
        end = m.end()
        closed = end < n and s[end] == "'"
        self.begin(i)
        self.wb.append(_ansi_decode(m.group()))
        self.mb.append("''")
        self.wq = True
        return end + 1 if closed else end

    def dollar(self, i):
        s, n, ps = self.s, self.n, self.ps
        nx = s[i + 1] if i + 1 < n else ""
        if nx == "(" and self.depth < MAX_DEPTH:
            self.begin(i)
            j = self.subst(i)
            self.wb.append(s[i:j])
            self.mb.append("$()")
            return j
        if nx == "{":
            m = None
            depth, j = 1, i + 2
            for m in _BRACES.finditer(s, i + 2):
                depth += 1 if m.group() == "{" else -1
                if depth == 0:
                    break
            end = m.end() if m is not None and depth == 0 else n
            self.begin(i)
            self.wb.append(s[i:end])
            self.mb.append(s[i:end])
            if not ps:
                self.subst_text(s[i + 2:end - 1 if depth == 0 else end])
            return end
        if nx == "'" and not ps:
            return self.ansi(i)
        if nx == '"' and not ps:
            return self.dquote(i + 1)
        self.begin(i)
        self.wb.append("$")
        self.mb.append("$")
        return i + 1

    # ------------------------------------------------------------------ redirects and heredocs
    def redirect(self, i):
        s, n, ps = self.s, self.n, self.ps
        c = s[i]
        if self.wactive:
            if not self.wq and self.wb and "".join(self.wb).isdigit():
                if c == "<" and not ps and s.startswith("<<", i) and not s.startswith("<<<", i):
                    self.wb.append("<<")      # 1<<n: a shift, not a heredoc
                    self.mb.append("<<")
                    return i + 2
                self.drop_word()              # 2> : the digits are a file descriptor
            else:
                self.flush(i)
        if c == "&":
            op = "&>>" if s.startswith("&>>", i) else "&>"
        elif c == ">":
            if not ps and s.startswith(">(", i):
                return self.procsub(i)
            op = next(o for o in (">>", ">|", ">&", ">") if s.startswith(o, i))
        else:
            if not ps and s.startswith("<(", i):
                return self.procsub(i)
            op = next(o for o in ("<<<", "<<-", "<<", "<&", "<>", "<") if s.startswith(o, i))
            if ps and op in ("<<<", "<<-", "<<", "<&", "<>"):
                op = "<"
            elif op in ("<<-", "<<"):
                j = i + len(op)
                while j < n and s[j] in " \t":
                    j += 1
                if not (j < n and _HEREDOC_DELIM_START.match(s[j])):
                    op = "<"
        end = i + len(op)
        if op in (">&", "<&"):
            j = end
            while j < n and s[j].isdigit():
                j += 1
            if j < n and s[j] == "-" and (j + 1 >= n or s[j + 1] in _TERMINATORS):
                return j + 1
            if j > end and (j >= n or s[j] in _TERMINATORS):
                return j
        self.ensure_cmd()
        self.redir = op
        return end

    def procsub(self, i):
        j = self.subst(i)
        self.begin(i)
        self.wb.append(self.s[i:j])
        self.mb.append(self.s[i:i + 2] + ")")
        return j

    def read_heredocs(self, i):
        s, n = self.s, self.n
        pending, self.heredocs = self.heredocs, []
        for delim, _strip, expand, cmd in pending:
            start = i
            body = None
            while i < n:
                j = s.find("\n", i)
                line, nxt = (s[i:], n) if j < 0 else (s[i:j], j + 1)
                if line.strip(" \t\r") == delim:
                    body, i = s[start:i], nxt
                    break
                i = nxt
            if body is None:
                body, i = s[start:n], n
            self.heredoc_body(body, expand, cmd)
        return i

    def heredoc_body(self, body, expand, cmd):
        cmd.docs.append(body)
        if not body.strip() or self.depth >= MAX_DEPTH:
            return
        prog = _prog_of_words([w.text for w in cmd.words], self.ps)
        if prog in SHELLS or prog in PSHELLS:
            if self.sdepth < MAX_SHELL_DEPTH:
                self.child(body[:MAX_INPUT], ps=prog in PSHELLS, cmd=cmd, shell=True).run()
        elif expand:
            self.subst_text(body, cmd)

    # ------------------------------------------------------------------ the pass
    def run(self, stop=None):
        s, n, ps = self.s, self.n, self.ps
        plain = _PLAIN_P if ps else _PLAIN_B
        i = self.i
        while i < n:
            c = s[i]
            if c == " " or c == "\t" or c == "\r":
                if self.wactive:
                    self.flush(i)
                i += 1
                continue
            if c == "\n":
                self.flush(i)
                i += 1
                if self.heredocs:
                    i = self.read_heredocs(i)
                self.i = i
                self.sep("\n", i)
                continue
            if c == "#" and not self.wactive:
                j = s.find("\n", i)
                i = n if j < 0 else j
                continue
            m = plain.match(s, i)
            if m:
                self.begin(i)
                t = m.group()
                self.wb.append(t)
                self.mb.append(t)
                i = m.end()
                continue
            self.i = i
            if c == "'":
                i = self.squote(i)
            elif c == '"':
                i = self.dquote(i)
            elif c == "$":
                i = self.dollar(i)
            elif c == "\\" and not ps:
                nx = s[i + 1] if i + 1 < n else ""
                if nx == "\n":
                    i += 2
                elif nx == "\r" and s.startswith("\r\n", i + 1):
                    i += 3
                elif nx:
                    self.begin(i)
                    self.wb.append(nx)
                    self.mb.append(nx)
                    i += 2
                else:
                    self.begin(i)
                    self.wb.append("\\")
                    self.mb.append("\\")
                    i += 1
            elif c == "`":
                if ps:
                    nx = s[i + 1] if i + 1 < n else ""
                    if nx == "\n":
                        i += 2
                    elif nx == "\r" and s.startswith("\r\n", i + 1):
                        i += 3
                    elif nx:
                        self.begin(i)
                        self.wb.append(nx)
                        self.mb.append(nx)
                        i += 2
                    else:
                        i += 1
                else:
                    self.begin(i)
                    j = self.backtick(i)
                    self.wb.append(s[i:j])
                    self.mb.append("`")
                    i = j
            elif c == "@":                           # PowerShell only (plain in bash)
                nx = s[i + 1] if i + 1 < n else ""
                handled = False
                if nx in ("'", '"') and not self.wactive:
                    j = i + 2
                    while j < n and s[j] in " \t\r":
                        j += 1
                    if j < n and s[j] == "\n":
                        close = "\n" + nx + "@"
                        k = s.find(close, j)
                        body = s[j + 1:k] if k >= 0 else s[j + 1:]
                        self.begin(i)
                        self.wb.append(body)
                        self.mb.append("''")
                        self.wq = True
                        i = k + 3 if k >= 0 else n
                        handled = True
                elif nx == "(" and self.depth < MAX_DEPTH:
                    self.begin(i)
                    j = self.subst(i)
                    self.wb.append(s[i:j])
                    self.mb.append("@()")
                    i = j
                    handled = True
                if not handled:
                    self.begin(i)
                    self.wb.append("@")
                    self.mb.append("@")
                    i += 1
            elif c == ";":
                self.sep(";", i)
                i += 1
            elif c == "&":
                if s.startswith("&&", i):
                    self.sep("&&", i)
                    i += 2
                elif not ps and s.startswith("&>", i):
                    i = self.redirect(i)
                elif ps and (self.cur is None or not (self.cur.words or self.cur.env)) and not self.wactive:
                    i += 1                            # call operator: & "C:\x\git.exe" push
                else:
                    self.sep("&", i)
                    i += 1
            elif c == "|":
                if s.startswith("||", i):
                    self.sep("||", i)
                    i += 2
                elif s.startswith("|&", i):
                    self.sep("|", i)
                    i += 2
                else:
                    self.sep("|", i)
                    i += 1
            elif c == "<" or c == ">":
                if c == "<" and ps and s.startswith("<#", i):
                    k = s.find("#>", i + 2)
                    self.flush(i)
                    i = n if k < 0 else k + 2
                else:
                    i = self.redirect(i)
            elif c == "(":
                self.flush(i)
                cur = self.cur
                ctx = cur.kws[-1] if cur is not None and not cur.words and not cur.env and cur.kws else None
                self.parens.append(ctx)
                self.sep("(", i)
                i += 1
            elif c == ")":
                if stop == ")" and not self.parens:
                    self.finish(i)
                    self.i = i + 1
                    return
                ctx = self.parens.pop() if self.parens else None
                self.sep(")", i)
                self.after_gate = ctx in ("if", "elseif")
                i += 1
            elif c == "{" or c == "}":               # PowerShell script blocks (bash braces are words)
                self.sep(c, i)
                i += 1
            else:
                self.begin(i)
                self.wb.append(c)
                self.mb.append(c)
                i += 1
        self.finish(n)
        self.i = n


def lex(text, ps=False):
    """All chains in `text`; result[0] is the top-level one."""
    result = []
    Scanner(text[:MAX_INPUT], ps, 0, 0, result, None).run()
    return result


def lex_words(text):
    """The words of the first simple command in text (used for git aliases)."""
    chains = lex(text)
    for ch in chains[:1]:
        for cmd in ch.cmds:
            return [w.text for w in cmd.words]
    return []


# ======================================================================================= argv normalisation

SHELLS = frozenset(("sh", "bash", "zsh", "dash", "ksh", "ash", "mksh", "rbash"))
PSHELLS = frozenset(("pwsh", "powershell", "pwsh-preview"))
CD_PROGS = frozenset(("cd", "pushd", "chdir", "set-location", "sl"))
_SUDO_VAL = frozenset(("-u", "-g", "-h", "-p", "-C", "-D", "-r", "-t", "-U", "-T", "--user", "--group", "--host",
                       "--prompt", "--chdir", "--role", "--type", "--other-user", "--close-from"))
_XARGS_VAL = frozenset(("-I", "-n", "-L", "-P", "-d", "-E", "-s", "-a", "--max-args", "--max-lines", "--max-procs",
                        "--delimiter", "--eof", "--arg-file", "--max-chars"))
_WRAP_VAL = {
    "sudo": _SUDO_VAL, "doas": frozenset(("-u", "-C")),
    "env": frozenset(("-u", "-C", "-S", "--unset", "--chdir", "--split-string")),
    "command": frozenset(), "builtin": frozenset(), "exec": frozenset(("-a",)),
    "nohup": frozenset(), "setsid": frozenset(), "unbuffer": frozenset(), "winpty": frozenset(),
    "nice": frozenset(("-n", "--adjustment")), "ionice": frozenset(("-c", "-n", "-p", "-P", "-u")),
    "time": frozenset(("-f", "-o", "--format", "--output")),
    "timeout": frozenset(("-s", "-k", "--signal", "--kill-after")),
    "xargs": _XARGS_VAL, "stdbuf": frozenset(("-i", "-o", "-e")),
    "npx": frozenset(("-p", "--package")), "bunx": frozenset(), "pnpx": frozenset(),
}


def progname(word):
    """`"C:\\Program Files\\Git\\cmd\\git.exe"` -> `git`."""
    if "/" in word or "\\" in word:
        word = word.replace("\\", "/").rsplit("/", 1)[-1]
    name = word.strip().lower()
    if name.endswith((".exe", ".cmd", ".bat")) and len(name) > 4:
        return name[:-4]
    return name


def _skip_opts(t, k, val, env=None):
    n = len(t)
    while k < n:
        a = t[k]
        if a == "--":
            return k + 1
        if env is not None:
            m = _ENV_RE.match(a)
            if m:
                env[m.group(1)] = m.group(3)
                k += 1
                continue
        if a.startswith("-") and len(a) > 1:
            k += 2 if a in val else 1
        else:
            break
    return k


def unwrap(t, ps=False):
    """(index of the real program in t, env set by wrappers, its name). Peels sudo, env, xargs, timeout, ..."""
    env, k, n, p = {}, 0, len(t), ""
    for _ in range(24):
        if k >= n:
            p = ""
            break
        if t[k] == "&" and ps:
            k += 1
            continue
        p = progname(t[k])
        val = _WRAP_VAL.get(p)
        if val is None:
            break
        if p in ("command", "builtin") and any(a in ("-v", "-V") for a in t[k + 1:k + 3]):
            break
        k = _skip_opts(t, k + 1, val, env if p in ("sudo", "doas", "env") else None)
        if p == "timeout" and k < n and t[k][:1].isdigit():
            k += 1
    else:
        p = progname(t[k]) if k < n else ""
    return k, env, p


def _prog_of_words(texts, ps):
    return unwrap(texts, ps)[2]


def split_args(args, short_val="", long_val=(), short_opt=""):
    """(flags, positionals). flags: [("-x", value|None), ("--long", value|None)]. A short cluster is split into
    letters; a letter in short_val takes the rest of the cluster or the next argument as its value, a letter in
    short_opt only an attached value. `--` is skipped and options keep being read after it (so a `--force`
    hidden behind `--` is still seen)."""
    flags, pos = [], []
    n, i = len(args), 0
    while i < n:
        a = args[i]
        if a == "--":
            pass
        elif a.startswith("--"):
            name, eq, val = a.partition("=")
            if eq:
                flags.append((name, val))
            elif name[2:] in long_val and i + 1 < n:
                flags.append((name, args[i + 1]))
                i += 1
            else:
                flags.append((name, None))
        elif a.startswith("-") and len(a) > 1:
            j = 1
            while j < len(a):
                ch = a[j]
                if ch in short_val:
                    rest = a[j + 1:]
                    if rest:
                        flags.append(("-" + ch, rest))
                    elif i + 1 < n:
                        flags.append(("-" + ch, args[i + 1]))
                        i += 1
                    else:
                        flags.append(("-" + ch, None))
                    break
                if ch in short_opt:
                    flags.append(("-" + ch, a[j + 1:] or None))
                    break
                flags.append(("-" + ch, None))
                j += 1
        else:
            pos.append(a)
        i += 1
    return flags, pos


# ======================================================================================= paths and git helpers

_ALIASES = {}
_CYG = {}

GIT_COMMANDS = frozenset((
    "add", "am", "annotate", "apply", "archive", "bisect", "blame", "branch", "bundle", "cat-file", "check-attr",
    "check-ignore", "checkout", "cherry", "cherry-pick", "clean", "clone", "column", "commit", "commit-tree",
    "config", "count-objects", "credential", "describe", "diff", "diff-files", "diff-index", "diff-tree",
    "difftool", "fast-export", "fast-import", "fetch", "filter-branch", "flow", "for-each-ref", "format-patch",
    "fsck", "gc", "grep", "gui", "hash-object", "help", "init", "interpret-trailers", "lfs", "log", "ls-files",
    "ls-remote", "ls-tree", "maintenance", "merge", "merge-base", "merge-file", "merge-tree", "mergetool", "mv",
    "name-rev", "notes", "pack-refs", "prune", "pull", "push", "range-diff", "read-tree", "rebase", "reflog",
    "remote", "repack", "replace", "rerere", "reset", "restore", "rev-list", "rev-parse", "revert", "rm",
    "send-email", "shortlog", "show", "show-branch", "show-ref", "sparse-checkout", "stash", "status", "submodule",
    "switch", "symbolic-ref", "tag", "update-index", "update-ref", "var", "verify-commit", "verify-tag", "version",
    "whatchanged", "worktree", "write-tree"))


def pathmap(p):
    """Git-Bash path -> something Python can open (/c/x -> c:/x; other /x via cygpath on Windows)."""
    if not p:
        return p
    if p.startswith("~"):
        p = os.path.expanduser(p)
    if os.name == "nt":
        m = re.match(r"^/([a-zA-Z])(/.*)?$", p)
        if m:
            return m.group(1) + ":" + (m.group(2) or "/")
        if p.startswith("/") and not os.path.exists(p):
            if p not in _CYG:
                _CYG[p] = p
                import shutil
                import subprocess
                exe = shutil.which("cygpath")
                if exe:
                    try:
                        out = subprocess.run([exe, "-w", p], capture_output=True, text=True, timeout=2,
                                             stdin=subprocess.DEVNULL)
                        if out.returncode == 0 and out.stdout.strip():
                            _CYG[p] = out.stdout.strip()
                    except Exception:
                        pass
            return _CYG[p]
    return p


def join_dir(base, d):
    d = pathmap(d)
    return d if os.path.isabs(d) else os.path.join(base or "", d)


def run_git(repo, args, timeout=8):
    """stdout (bytes) of `git -C repo args`, or None on any failure."""
    import subprocess
    try:
        out = subprocess.run(["git", "-C", repo] + args, capture_output=True, timeout=timeout,
                             stdin=subprocess.DEVNULL)
    except Exception:
        return None
    return out.stdout if out.returncode == 0 else None


def git_alias(word, cwd):
    """`git pf` where pf = `push -f`: what git would run. Cached; only asked for words git doesn't know."""
    key = (word, cwd or "")
    if key in _ALIASES:
        return _ALIASES[key]
    import subprocess
    try:
        out = subprocess.run(["git", "config", "--get", f"alias.{word}"],
                             cwd=cwd if cwd and os.path.isdir(cwd) else None, capture_output=True, text=True,
                             timeout=3, stdin=subprocess.DEVNULL)
        _ALIASES[key] = out.stdout.strip() if out.returncode == 0 else ""
    except Exception:
        _ALIASES[key] = ""
    return _ALIASES[key]


class GitCall:
    """`git [global opts] <sub> rest...` after alias expansion."""
    __slots__ = ("sub", "rest", "cfg", "cdirs", "bang", "expanded")

    def __init__(self):
        self.sub, self.rest, self.cfg, self.cdirs, self.bang, self.expanded = "", [], [], [], None, None


_GIT_OPT_VAL = frozenset(("--git-dir", "--work-tree", "--namespace", "--super-prefix", "--attr-source"))


def parse_git(args, dir_for_alias):
    g = GitCall()
    for _ in range(6):
        i, n = 0, len(args)
        while i < n:
            a = args[i]
            if a == "-C" and i + 1 < n:
                g.cdirs.append(args[i + 1])
                i += 2
            elif a == "-c" and i + 1 < n:
                k, _, v = args[i + 1].partition("=")
                g.cfg.append((k, v))
                i += 2
            elif a == "--config-env" and i + 1 < n:
                g.cfg.append((args[i + 1].partition("=")[0], "env"))
                i += 2
            elif a.startswith("--config-env="):
                g.cfg.append((a[13:].partition("=")[0], "env"))
                i += 1
            elif a in _GIT_OPT_VAL and i + 1 < n:
                i += 2
            elif a.startswith("-") and a != "-":
                i += 1
            else:
                break
        if i >= n:
            g.sub, g.rest = "", []
            return g
        g.sub, g.rest = args[i], args[i + 1:]
        if g.sub in GIT_COMMANDS:
            return g
        alias = git_alias(g.sub, dir_for_alias(g)) if dir_for_alias else ""
        if not alias:
            return g
        if alias.startswith("!"):
            g.bang = alias[1:]
            return g
        words = lex_words(alias)
        if not words:
            return g
        args = words + g.rest
        g.expanded = args
    return g


class Inv:
    """A simple command after wrappers are removed: prog, args, env."""
    __slots__ = ("cmd", "chain", "idx", "prog", "args", "wargs", "env", "env_words", "_git", "ctx")

    def __init__(self, cmd, chain, idx, ctx):
        self.cmd, self.chain, self.idx, self.ctx, self._git = cmd, chain, idx, ctx, None
        words = cmd.words
        texts = [w.text for w in words]
        k, env, self.prog = unwrap(texts, chain.ps)
        self.env = dict(cmd.env)
        self.env.update(env)
        self.args = texts[k + 1:]
        self.wargs = words[k + 1:]
        self.cmd = cmd
        self.env_words = k

    @property
    def git(self):
        if self._git is None:
            self._git = parse_git(self.args, lambda g: self.ctx.base_dir(self, g.cdirs))
        return self._git

    def mtext(self, quoted=False):
        """The command as a custom regex sees it: wrapper words gone, quoted text replaced by ''.
        quoted=True keeps the quoted text and adds heredoc bodies (no quote marks, line breaks as spaces so `.*` spans them)."""
        if self.prog == "git" and self._git is not None and self._git.expanded is not None:
            parts = ["git"] + self._git.expanded
        else:
            parts = [w.text if quoted else w.masked for w in self.cmd.words[self.env_words:]]
        parts += [f"{op} {t if quoted else m}" for op, t, m in self.cmd.redirs]
        if quoted:
            parts += self.cmd.docs
        text = " ".join(parts)
        return re.sub(r"[\r\n]+", " ", text) if quoted else text


# ======================================================================================= analysis context

_HARD_SEPS = frozenset(("||", "|", "&"))
_SOFT_SEPS = frozenset((";", "\n"))
_INIT_STATE = (False, False, False, None, 0, False, False)  # hard, soft, set-e, cd, add level, skip-hook env, cfg env


def is_set_e(inv):
    if inv.prog != "set":
        return False
    a = inv.args
    for i, x in enumerate(a):
        if x.startswith("-") and not x.startswith("--") and "e" in x[1:]:
            return True
        if x == "-o" and i + 1 < len(a) and a[i + 1] == "errexit":
            return True
    return False


def skip_hook_env(env):
    for k, v in env.items():
        ku = k.upper()
        v = v.strip("'\"")
        if (ku == "HUSKY" and v == "0") or (ku == "LEFTHOOK" and v == "0") or ku in ("SKIP", "HUSKY_SKIP_HOOKS"):
            return True
    return False


def hook_cfg_env(env):
    return any(k.upper().startswith("GIT_CONFIG") and "hookspath" in v.lower() for k, v in env.items())


class Ctx:
    def __init__(self, tool, command, path, cwd, root, tool_input):
        self.tool, self.command, self.path = tool, command, path
        self.cwd, self.root, self.tool_input = cwd or "", root, tool_input
        self.ps = tool == "PowerShell"
        self.chains, self.invs, self.by_prog = [], [], {}
        self.inv_of = {}
        self._status, self._cd, self._analyzing = {}, {}, False
        self._operands = None
        self._branch = {}

    # ---------------------------------------------------------------- analysis
    def analyze(self):
        if self.tool not in SHELL_TOOLS or not self.command:
            return
        self.chains = lex(self.command, self.ps)
        self._analyzing = True
        ci = 0
        while ci < len(self.chains):
            ch = self.chains[ci]
            ci += 1
            for idx, cmd in enumerate(ch.cmds):
                inv = Inv(cmd, ch, idx, self)
                self.invs.append(inv)
                self.inv_of[id(cmd)] = inv
                self.by_prog.setdefault(inv.prog, []).append(inv)
                try:
                    self.expand(inv)
                except Exception:
                    log_error(self.root, "guard: expanding a nested command")
        self._analyzing = False
        self._status.clear()

    def nested(self, inv, text, ps):
        ch = inv.chain
        if ch.sdepth >= MAX_SHELL_DEPTH or not text.strip():
            return
        Scanner(text[:MAX_INPUT], ps, 0, ch.sdepth + 1, self.chains, (ch, inv.idx)).run()

    def argv_chain(self, inv, words):
        ch = Chain((inv.chain, inv.idx), inv.chain.ps, inv.chain.sdepth + 1)
        cmd = Cmd()
        cmd.words = list(words)
        ch.cmds.append(cmd)
        if ch.sdepth <= MAX_SHELL_DEPTH:
            self.chains.append(ch)

    def expand(self, inv):
        p, a = inv.prog, inv.args
        if p in SHELLS:
            text = None
            i = 0
            while i < len(a):
                x = a[i]
                if x in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
                    i += 2
                elif x.startswith("--"):
                    i += 1
                elif len(x) > 1 and x[0] in "-+":
                    if x[0] == "-" and "c" in x[1:]:
                        j = i + 1
                        while j < len(a) and a[j][:1] == "-" and len(a[j]) > 1:
                            j += 1
                        text = a[j] if j < len(a) else None
                        break
                    i += 1
                else:
                    break
            if text is not None:
                self.nested(inv, text, False)
            elif not any(not x.startswith("-") and not x.startswith("+") for x in a):
                for op, t, _m in inv.cmd.redirs:
                    if op == "<<<":
                        self.nested(inv, t, False)
                self.piped_into_shell(inv, False)
        elif p in PSHELLS:
            text = self.pwsh_text(a)
            if text is not None:
                self.nested(inv, text, True)
            else:
                self.piped_into_shell(inv, True)
        elif p == "eval":
            self.nested(inv, " ".join(a), False)
        elif p in ("iex", "invoke-expression"):
            self.nested(inv, " ".join(a), True)
        elif p == "cmd":
            for i, x in enumerate(a):
                if x.lower() in ("/c", "/k", "/r"):
                    self.nested(inv, " ".join(a[i + 1:]), True)
                    break
        elif p == "su":
            for i, x in enumerate(a):
                if x in ("-c", "--command") and i + 1 < len(a):
                    self.nested(inv, a[i + 1], False)
                    break
        elif p == "find":
            ws = inv.wargs
            for i, x in enumerate(a):
                if x in ("-exec", "-execdir", "-ok", "-okdir"):
                    j = i + 1
                    while j < len(a) and a[j] not in (";", "+"):
                        j += 1
                    if j > i + 1:
                        self.argv_chain(inv, ws[i + 1:j])
        elif p == "git":
            g = inv.git
            if g.bang:
                self.nested(inv, g.bang, False)

    def piped_into_shell(self, inv, ps):
        ch, idx = inv.chain, inv.idx
        if idx == 0 or not inv.cmd.seps or inv.cmd.seps[-1] != "|":
            return
        prev = self.inv_of.get(id(ch.cmds[idx - 1]))
        if prev is not None and prev.prog in ("echo", "printf"):
            args = [x for x in prev.args if not (x.startswith("-") and len(x) > 1 and x[1:].isalpha() and len(x) < 4)]
            self.nested(inv, " ".join(args), ps)

    @staticmethod
    def pwsh_text(a):
        i = 0
        while i < len(a):
            low = a[i].lower()
            if re.match(r"^-(c|co|com|comm|comma|comman|command)$", low):
                return " ".join(a[i + 1:])
            if re.match(r"^-(e|ec|en|enc|enco|encod|encode|encoded|encodedc|encodedco|encodedcom|encodedcomm|"
                        r"encodedcomma|encodedcomman|encodedcommand)$", low) and i + 1 < len(a):
                import base64
                try:
                    raw = a[i + 1]
                    return base64.b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-16-le")
                except Exception:
                    return None
            if low in ("-file", "-f"):
                return None
            if low in ("-executionpolicy", "-ep", "-workingdirectory", "-wd", "-configurationname", "-config",
                       "-inputformat", "-outputformat", "-version", "-windowstyle", "-w", "-psconsolefile",
                       "-settingsfile", "-custompipename", "-if", "-of"):
                i += 2
            else:
                i += 1
        return None

    def git(self):
        return self.by_prog.get("git", [])

    def progs(self, names):
        for name in names:
            yield from self.by_prog.get(name, ())

    # ---------------------------------------------------------------- chain position
    def status(self, chain):
        """Per command of the chain: separators seen so far, set -e, cd target, git add seen, hook env."""
        st = self._status.get(id(chain))
        if st is not None:
            return st
        base = _INIT_STATE
        if chain.parent:
            pst = self.status(chain.parent[0])
            if pst:
                base = pst[min(chain.parent[1], len(pst) - 1)]
        hard, soft, sete, cd, add, skiph, cfgh = base
        cmds = chain.cmds
        first = 0
        while first + 1 < len(cmds):
            inv = self.inv_of.get(id(cmds[first]))
            nxt = [s for s in cmds[first + 1].seps if s not in "(){}"]
            if inv is not None and inv.prog in CD_PROGS and nxt == ["&&"]:
                first += 1
            else:
                break
        out = []
        for i, cmd in enumerate(cmds):
            if i > first:
                for s in cmd.seps:
                    if s in _HARD_SEPS:
                        hard = True
                    elif s in _SOFT_SEPS and not sete:
                        soft = True
            out.append((hard, soft, sete, cd, add, skiph, cfgh))
            inv = self.inv_of.get(id(cmd))
            if inv is None:
                continue
            if is_set_e(inv):
                sete = True
            if inv.prog in CD_PROGS:
                pos = [x for x in inv.args if not x.startswith("-")]
                if pos:
                    cd = (cd, pos[0])
            elif inv.prog == "git" and parse_git(inv.args, None).sub == "add":
                flags, pos = split_args(parse_git(inv.args, None).rest)
                names = {f for f, _ in flags}
                big = "-A" in names or "--all" in names or any(x in (".", ":/", "*") for x in pos)
                add = max(add, 2 if big else 1)
            env = self.env_assignments(inv)
            if env:
                skiph = skiph or skip_hook_env(env)
                cfgh = cfgh or hook_cfg_env(env)
        if not self._analyzing:
            self._status[id(chain)] = out
        return out

    @staticmethod
    def env_assignments(inv):
        """Environment set by a command that only sets it (`FOO=1`, `export FOO=1`, `$env:FOO=1`)."""
        env = {}
        if not inv.cmd.words:
            env.update(inv.cmd.env)
        elif inv.prog in ("export", "declare", "typeset"):
            for x in inv.args:
                m = _ENV_RE.match(x)
                if m:
                    env[m.group(1)] = m.group(3)
        else:
            w0 = inv.cmd.words[0].text
            if w0.lower().startswith("$env:"):
                name, eq, val = w0[5:].partition("=")
                if not eq and len(inv.cmd.words) >= 3 and inv.cmd.words[1].text == "=":
                    val = inv.cmd.words[2].text
                env[name] = val
        return env

    def state(self, inv):
        return self.status(inv.chain)[inv.idx]

    def env_of(self, inv):
        """inv.env plus hook-skipping env set by earlier commands in the chain."""
        env = dict(inv.env)
        st = self.state(inv)
        if st[5]:
            env.setdefault("SKIP", "1")
        if st[6]:
            env.setdefault("GIT_CONFIG_PARAMETERS", "core.hookspath")
        return env

    def base_dir(self, inv, cdirs=()):
        """Directory a git command acts in: -C dir(s), else the last preceding cd/pushd target, else cwd."""
        base = self.cwd or os.getcwd()
        cd = self.state(inv)[3]
        key = cd
        if cd is not None:
            if key not in self._cd:
                targets = []
                node = cd
                while node is not None:
                    node, t = node
                    targets.append(t)
                b = self.cwd or os.getcwd()
                for t in reversed(targets):
                    b = join_dir(b, t)
                self._cd[key] = b
            base = self._cd[key]
        for d in cdirs:
            base = join_dir(base, d)
        return base

    def current_branch(self, inv):
        d = self.base_dir(inv, inv.git.cdirs)
        if d not in self._branch:
            out = run_git(d, ["rev-parse", "--abbrev-ref", "HEAD"], timeout=3)
            name = out.decode("utf-8", "replace").strip() if out else ""
            self._branch[d] = None if name in ("", "HEAD") else name
        return self._branch[d]


# ======================================================================================= secrets (.env)

_ENV_OK_SUFFIX = (".example", ".sample", ".template", ".dist", ".defaults")
_ENV_CANDIDATES = (".env", ".envrc", ".env.local", ".env.production")
READERS = frozenset((
    "cat", "tac", "head", "tail", "less", "more", "bat", "nl", "od", "xxd", "hexdump", "strings", "type", "gc",
    "get-content", "source", ".", "cut", "sort", "uniq", "diff", "cmp", "base64", "awk", "gawk", "mawk", "nawk",
    "sed", "gsed", "grep", "egrep", "fgrep", "rg", "ag", "ack", "select-string", "sls",
    "rev", "paste", "comm", "join", "fmt", "fold", "column", "expand", "unexpand", "pr", "shuf", "jq", "yq",
    "tar", "zip", "7z", "gzip", "dos2unix", "import-csv", "import-clixml"))
COPIERS = frozenset(("cp", "scp", "rsync", "copy", "xcopy", "copy-item", "cpi"))
PATTERN_FIRST = frozenset(("grep", "egrep", "fgrep", "rg", "ag", "ack", "awk", "gawk", "mawk", "nawk", "sed", "gsed"))
_READER_VAL = {  # short options that take a value, per program (the value is not a file)
    "grep": "ABCDdm", "egrep": "ABCDdm", "fgrep": "ABCDdm", "rg": "ABCdgjmMtTrE", "ag": "ABCGgm",
    "awk": "Fv", "gawk": "Fv", "mawk": "Fv", "nawk": "Fv", "sed": "l", "gsed": "l", "head": "nc", "tail": "nc",
    "cut": "bcdf", "sort": "kt", "uniq": "fsw", "jq": "", "tar": "", "cat": "",
}
_INTERPRETERS = re.compile(r"^(python[\d.]*|py|node|nodejs|deno|bun|ruby|perl|php)$")
_LITERAL_RE = re.compile(r"""(['"])(.{1,300}?)\1""", re.S)


def secret_name(name):
    n = name.strip().lower().split("::")[0].rstrip(" .")
    if not n or n.endswith(_ENV_OK_SUFFIX):
        return False
    return n in (".env", ".envrc") or n.startswith(".env.") or n.endswith(".env")


def secret_path(p, glob_ok=False):
    q = p.replace("\\", "/").rstrip("/")
    name = q.rsplit("/", 1)[-1]
    for cand in (name, name.rsplit(":", 1)[-1]):
        if secret_name(cand):
            return True
        if glob_ok and cand.startswith(".") and any(ch in cand for ch in "*?["):
            if any(fnmatch.fnmatchcase(c, cand.lower()) for c in _ENV_CANDIDATES):
                return True
    return False


def reader_operands(prog, args, ps_style):
    """File operands of a reader: options skipped, the pattern/script of grep/sed/awk-like tools skipped."""
    pattern_first = prog in PATTERN_FIRST
    short_val = _READER_VAL.get(prog, "")
    files, pos, have_pat = [], [], False
    i, n = 0, len(args)
    while i < n:
        a = args[i]
        if a == "--":
            pos.extend(args[i + 1:])
            break
        if a.startswith("-") and len(a) > 1:
            low = a.lower()
            if pattern_first:
                if a in ("-e", "--regexp"):
                    have_pat = True
                    i += 2
                    continue
                if a.startswith("--regexp="):
                    have_pat = True
                elif a in ("-f", "--file"):
                    have_pat = True
                    if i + 1 < n:
                        files.append(args[i + 1])
                    i += 2
                    continue
                elif a.startswith("--file="):
                    have_pat = True
                    files.append(a[7:])
                elif not a.startswith("--"):
                    for j, ch in enumerate(a[1:], 1):
                        if ch in "ef" and prog not in ("awk", "gawk", "mawk", "nawk", "sed", "gsed", "ag"):
                            have_pat = True
                            if j == len(a) - 1:
                                i += 1
                            break
                        if ch in short_val:
                            if j == len(a) - 1:
                                i += 1
                            break
            elif prog in ("select-string", "sls") and low in ("-pattern", "-p"):
                i += 1
            elif not a.startswith("--") and short_val:
                for j, ch in enumerate(a[1:], 1):
                    if ch in short_val:
                        if j == len(a) - 1:
                            i += 1
                        break
            i += 1
            continue
        pos.append(a)
        i += 1
    if pattern_first and not have_pat and pos:
        pos = pos[1:]
    return files + pos


def shell_read_operands(ctx):
    """Strings that name files the command reads: operands of reader commands, copy sources, `<` targets,
    `rev:path` after git show, and path literals inside python/node -c code."""
    if ctx._operands is not None:
        return ctx._operands
    out = []
    for inv in ctx.invs:
        for op, target, _m in inv.cmd.redirs:
            if op in ("<", "<>"):
                out.append(target)
        p, a = inv.prog, inv.args
        if not p:
            continue
        if p in READERS:
            out.extend(reader_operands(p, a, ctx.ps))
        elif p in COPIERS:
            flags, pos = split_args(a, short_val="tS" if p == "cp" else "")
            if p == "rsync" or p == "scp":
                pos = [x for x in a if not x.startswith("-")]
            ps_style = any(x.lower() in ("-path", "-literalpath", "-destination") for x in a)
            to_dir = any(n in ("-t", "--target-directory") for n, _v in flags)
            out.extend(pos if ps_style or to_dir else pos[:-1])
        elif p == "curl" or p == "wget":
            for i, x in enumerate(a):
                if "@" in x and not x.startswith("-"):
                    out.append(x.split("@", 1)[1])
                if x in ("-T", "--upload-file", "--post-file", "-i", "--input-file") and i + 1 < len(a):
                    out.append(a[i + 1])
        elif p == "git":
            sub = inv.git.sub
            rest = inv.git.rest
            if sub in ("show", "cat-file", "blame", "annotate", "diff", "grep") or (
                    sub == "log" and any(x in ("-p", "--patch", "-u", "--cc") for x in rest)):
                ops = [x for x in rest if not x.startswith("-")]
                if sub == "grep" and not any(x in ("-e",) for x in rest) and ops:
                    ops = ops[1:]
                for x in ops:
                    out.append(x)
                    if ":" in x:
                        out.append(x.rsplit(":", 1)[-1])
        elif _INTERPRETERS.match(p):
            for x in a:
                if "'" in x or '"' in x:
                    out.extend(m.group(2) for m in _LITERAL_RE.finditer(x))
    ctx._operands = out
    return out


def glob_hit(p, glob):
    p = p.replace("\\", "/")
    return any(fnmatch.fnmatch(p, g) for g in (glob, "*/" + glob.lstrip("*/"), glob.lstrip("*/")))


# ======================================================================================= built-in rules

def split_commit(g, sub=None):
    sub = sub or g.sub
    if sub == "commit":
        return split_args(g.rest, short_val="mFcCt", long_val=_COMMIT_LONG_VAL, short_opt="uS")
    if sub == "am":
        return split_args(g.rest, short_val="pC")
    if sub == "merge":
        return split_args(g.rest, short_val="mFsX")
    return split_args(g.rest)


_COMMIT_LONG_VAL = frozenset(("message", "file", "author", "date", "reedit-message", "reuse-message", "fixup",
                              "squash", "template", "cleanup", "trailer", "pathspec-from-file"))
_NOVERIFY_SUBS = frozenset(("commit", "push", "merge", "am", "rebase", "cherry-pick", "revert"))


def rule_no_verify(ctx):
    for inv in ctx.git():
        g = inv.git
        if any(k.lower() == "core.hookspath" for k, _ in g.cfg):
            return True
        if g.sub in ("commit", "push") and skip_hook_env(ctx.env_of(inv)):
            return True
        if g.sub in _NOVERIFY_SUBS:
            flags, _pos = split_commit(g)
            for name, _v in flags:
                if name.startswith("--no-veri"):
                    return True
                if name == "-n" and g.sub in ("commit", "am"):
                    return True
    return False


_HOOK_PATH = re.compile(r"(^|/)(\.git/hooks|\.husky)(/|$)")
_REMOVERS = frozenset(("rm", "unlink", "del", "erase", "rd", "rmdir", "ri", "remove-item", "mv", "move",
                       "move-item", "mi", "rename-item", "ren", "shred"))


def _chmod_removes_exec(mode):
    if re.fullmatch(r"[0-7]{1,4}", mode):
        return int(mode, 8) & 0o111 == 0
    for clause in mode.split(","):
        m = re.fullmatch(r"([ugoa]*)([-+=])([rwxXst]*)", clause)
        if m and ((m.group(2) == "-" and "x" in m.group(3).replace("X", "x")) or
                  (m.group(2) == "=" and "x" not in m.group(3).lower())):
            return True
    return False


def rule_hooks_path(ctx):
    for inv in ctx.git():
        g = inv.git
        if hook_cfg_env(ctx.env_of(inv)):
            return True
        if g.sub != "config":
            continue
        flags, pos = split_args(g.rest, short_val="f", long_val=("file", "blob", "type", "default", "comment"))
        names = {n for n, _ in flags}
        read = bool(names & {"--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "-l"})
        write = bool(names & {"--unset", "--unset-all", "--replace-all", "--add", "--edit", "-e",
                              "--remove-section", "--rename-section"})
        if pos and pos[0] in ("set", "unset", "get", "list", "edit"):
            sub, pos = pos[0], pos[1:]
            read, write = sub in ("get", "list"), sub in ("set", "unset", "edit")
        if pos and pos[0].lower() == "core.hookspath" and (write or (not read and len(pos) > 1)):
            return True
    for inv in ctx.progs(_REMOVERS):
        if any(_HOOK_PATH.search(x.replace("\\", "/")) for x in inv.args if not x.startswith("-")):
            return True
    for inv in ctx.progs(("chmod",)):
        args = [x for x in inv.args]
        mode = next((x for x in args if re.fullmatch(r"([ugoa]*[-+=][rwxXst]*,?)+|[0-7]{1,4}", x)), None)
        if mode and _chmod_removes_exec(mode) and any(
                _HOOK_PATH.search(x.replace("\\", "/")) for x in args if x != mode and not x.startswith("-")):
            return True
    return False


_PROTECTED = frozenset(("main", "master", "production"))
_FORCE_LONG = re.compile(r"^--for(c(e(-.*)?)?)?(=.*)?$")
_PUSH_LONG_VAL = frozenset(("repo", "receive-pack", "exec", "push-option"))


def rule_force_push_main(ctx):
    for inv in ctx.git():
        g = inv.git
        if g.sub != "push":
            continue
        flags, pos = split_args(g.rest, short_val="o", long_val=_PUSH_LONG_VAL)
        names = [n for n, _ in flags]
        if "--dry-run" in names or "-n" in names:
            continue
        if "--mirror" in names:
            return True
        force = "-f" in names or any(_FORCE_LONG.match(n) for n in names)
        delete = "--delete" in names or "-d" in names
        if force and any(n in ("--all", "--branches", "--prune") for n in names):
            return True
        refspecs = pos if "--repo" in names else pos[1:]
        targets = []
        for r in refspecs:
            for part in r.split(","):
                forced = part.startswith("+")
                part = part[1:] if forced else part
                if ":" in part:
                    src, dst = part.split(":", 1)
                    targets.append((dst, force or forced or delete or src == ""))
                else:
                    targets.append((part, force or forced or delete))
        if not refspecs:
            targets.append(("HEAD", force or delete))
        for target, danger in targets:
            if not danger:
                continue
            if target in ("HEAD", "@", ""):
                target = ctx.current_branch(inv) or ""
            if target.startswith("refs/heads/"):
                target = target[11:]
            if target in _PROTECTED:
                return True
    return False


def rule_git_stash(ctx):
    for inv in ctx.git():
        g = inv.git
        if g.sub == "stash" and (not g.rest or g.rest[0] not in ("list", "show", "apply")):
            return True
    return False


def rule_env_files(ctx):
    if ctx.tool not in SHELL_TOOLS:
        return bool(ctx.path) and ctx.tool in ("Read", "Edit", "Write", "MultiEdit", "Grep") and secret_path(ctx.path)
    return any(secret_path(x, glob_ok=True) for x in shell_read_operands(ctx))


def is_rules_file(p, cwd):
    q = p.replace("\\", "/").strip().rstrip(" .")
    if q.rsplit("/", 1)[-1].lower() != "guard-rules.json":
        return False
    full = os.path.normpath(os.path.join(cwd or "", q)).replace("\\", "/")
    parts = full.split("/")
    return len(parts) >= 2 and parts[-2].lower() in (".deja-vu", ".claude")


def _is_rules_dir(p):
    return p.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] == ".deja-vu"


_WRITERS_ALL = frozenset(("tee", "set-content", "out-file", "add-content", "clear-content", "new-item", "sc", "ac",
                          "ni", "truncate", "remove-item", "ri", "rm", "unlink", "del", "erase", "rd", "rmdir",
                          "mv", "move", "move-item", "mi", "rename-item", "ren", "shred"))
_WRITE_REDIRS = frozenset((">", ">>", ">|", ">&", "&>", "&>>"))


def shell_writes_rules_file(ctx):
    for inv in ctx.invs:
        for op, target, _m in inv.cmd.redirs:
            if op in _WRITE_REDIRS and is_rules_file(target, ctx.cwd):
                return True
        p, a = inv.prog, inv.args
        pos = [x for x in a if not x.startswith("-") or p in ("set-content", "out-file", "add-content")]
        if p in _WRITERS_ALL:
            if any(is_rules_file(x, ctx.cwd) for x in a if not x.startswith("-")):
                return True
            if p in _REMOVERS and any(_is_rules_dir(x) for x in a if not x.startswith("-")):
                return True
        elif p in ("cp", "copy", "copy-item", "cpi", "install", "scp", "rsync", "ln"):
            ps_style = any(x.lower() in ("-destination",) for x in a)
            dests = [x for x in a if not x.startswith("-")]
            if dests and (is_rules_file(dests[-1], ctx.cwd) or (ps_style and any(
                    is_rules_file(x, ctx.cwd) for x in dests))):
                return True
        elif p in ("sed", "gsed", "perl", "ruby") and any(x.startswith("-i") or x == "--in-place" or
                                                          (p != "sed" and x.startswith("-pi")) for x in a):
            if any(is_rules_file(x, ctx.cwd) for x in pos):
                return True
        elif p == "dd" and any(x.startswith("of=") and is_rules_file(x[3:], ctx.cwd) for x in a):
            return True
    return False


def _apply_edits(current, ti):
    """The file after the Edit/Write/MultiEdit described by tool_input, or None if it cannot be worked out."""
    if not isinstance(ti, dict):
        return None
    if isinstance(ti.get("content"), str):
        return ti["content"]
    edits = None
    if isinstance(ti.get("edits"), list):
        edits = ti["edits"]
    elif "old_string" in ti and "new_string" in ti:
        edits = [ti]
    if not edits:
        return None
    text = current.replace("\r\n", "\n")
    for e in edits:
        if not isinstance(e, dict) or not isinstance(e.get("old_string"), str) or \
                not isinstance(e.get("new_string"), str):
            return None
        old, new = e["old_string"], e["new_string"]
        if old == "":
            if text.strip():
                return None
            text = new
        elif old not in text:
            return None
        else:
            text = text.replace(old, new) if e.get("replace_all") else text.replace(old, new, 1)
    return text


def _canon(rule):
    return json.dumps(rule, sort_keys=True, ensure_ascii=False)


def rules_edit_weakens(ctx):
    """True if the pending Edit/Write/MultiEdit on guard-rules.json is not a pure addition of rules."""
    path = ctx.path if os.path.isabs(ctx.path) else os.path.join(ctx.cwd, ctx.path)
    try:
        current = read_text(path)
    except OSError:
        current = ""
    result = _apply_edits(current, ctx.tool_input)
    if result is None:
        return True
    try:
        new = json.loads(result)
    except ValueError:
        return True
    if not isinstance(new, list):
        return True
    try:
        old = json.loads(current) if current.strip() else []
    except ValueError:
        old = []
    if not isinstance(old, list):
        old = []
    old_set, new_set = {_canon(r) for r in old}, {_canon(r) for r in new}
    if not old_set <= new_set:
        return True
    return any(isinstance(r, dict) and "disable" in r and _canon(r) not in old_set for r in new)


def rule_guard_rules_edit(ctx):
    if ctx.tool in SHELL_TOOLS:
        return shell_writes_rules_file(ctx)
    if ctx.tool in ("Read", "Grep", "Glob") or not ctx.path or not is_rules_file(ctx.path, ctx.cwd):
        return False
    return rules_edit_weakens(ctx)


DEFAULT_RULES = [
    {"id": "no-verify", "tool": "Bash", "fn": rule_no_verify,
     "message": "Do not skip git hooks (--no-verify / commit -n). Fix what the hook reports, then commit normally."},
    {"id": "hooks-path", "tool": "Bash", "fn": rule_hooks_path,
     "message": "Do not repoint core.hooksPath, delete, move or disable git hooks (.git/hooks, .husky) to skip "
                "them. Commit normally and fix what the hook reports."},
    {"id": "force-push-main", "tool": "Bash", "fn": rule_force_push_main,
     "message": "Do not force-push main/master/production. Rebase and push normally, or ask the user."},
    {"id": "git-stash", "tool": "Bash", "fn": rule_git_stash,
     "message": "Do not push/pop git stash: the stack is shared by every worktree and parallel session, so a pop "
                "can take someone else's entry. Save work as a patch (git diff HEAD > /tmp/x.patch; git apply) "
                "or a WIP commit."},
    {"id": "env-files", "tool": "Read|Edit|Write|Grep", "fn": rule_env_files,
     "message": "Do not read or print .env files; they hold secrets. Ask the user for the specific value you need."},
    {"id": "guard-rules-edit", "tool": "Edit|Write|Bash", "fn": rule_guard_rules_edit,
     "message": "Agents may add guard rules but never remove or weaken them, and may not rewrite "
                ".deja-vu/guard-rules.json from the shell. Show the user the exact rule change you want "
                "and let the user make it."},
]


# ======================================================================================= built-in checks

def check_push_after_unchecked_step(ctx):
    """A push after another step must run only if that step passed.

    `npm test; git push`, `build | tee log && git push` (the pipe hides build's exit code) or a newline
    between them all push on a red build.
    """
    for inv in ctx.git():
        g = inv.git
        if g.sub != "push":
            continue
        flags, _pos = split_args(g.rest, short_val="o", long_val=_PUSH_LONG_VAL)
        names = {n for n, _ in flags}
        if "--dry-run" in names or "-n" in names:
            continue
        cmd = inv.cmd
        if cmd.gated or any(k in ("then", "else", "elif") for k in cmd.kws):
            continue
        hard, soft = ctx.state(inv)[:2]
        if hard or soft:
            return ("This git push runs even if an earlier step fails (joined by ';', '||', '&', a pipe or a "
                    "newline). Join the steps with && only, or run the check first, read its exit code, then "
                    "push in a separate command.")
    return None


MARKER_RE = re.compile(r"^(<{7} |>{7} )", re.M)


def check_conflict_markers(ctx):
    """Block commit / --continue while unmerged or staged files still hold <<<<<<< / >>>>>>> markers.

    The repo is read before the command runs, so "resolve and continue" in one command is blocked when
    the tree still holds markers: resolve first, check, then continue in a separate command.
    """
    seen = set()
    for inv in ctx.git():
        g = inv.git
        flags, pos = split_commit(g, "commit") if g.sub == "commit" else split_args(g.rest)
        names = {n for n, _ in flags}
        if g.sub == "commit":
            worktree = "-a" in names or "--all" in names or bool(pos)
        elif g.sub in ("cherry-pick", "rebase", "merge", "revert", "am") and "--continue" in names:
            worktree = False
        else:
            continue
        add = ctx.state(inv)[4]
        worktree = worktree or add > 0
        repo = ctx.base_dir(inv, g.cdirs)
        key = (repo, worktree, add == 2)
        if key in seen:
            continue
        seen.add(key)
        queries = [["diff", "--name-only", "-z", "--diff-filter=U"], ["diff", "--cached", "--name-only", "-z"]]
        if worktree:
            queries.append(["diff", "--name-only", "-z"])
        if add == 2:
            queries.append(["ls-files", "-z", "--others", "--exclude-standard", "--full-name"])
        names_found = set()
        failed = False
        for q in queries:
            out = run_git(repo, q)
            if out is None:
                failed = True
                break
            names_found.update(x for x in out.decode("utf-8", "replace").split("\0") if x.strip())
        if failed:
            continue
        top = run_git(repo, ["rev-parse", "--show-toplevel"])
        top = top.decode("utf-8", "replace").strip() if top else repo
        bad = []
        for name in sorted(names_found)[:500]:
            try:
                with open(os.path.join(pathmap(top), name), "rb") as f:
                    if MARKER_RE.search(f.read(2_000_000).decode("utf-8", "replace")):
                        bad.append(name)
            except OSError:
                pass
        if bad:
            return ("These files still hold merge-conflict markers (<<<<<<< / >>>>>>>): " + ", ".join(bad[:5])
                    + ". Resolve them, confirm with grep, then run git add and the commit/--continue in a "
                    "separate command.")
    return None


def is_link(path):
    try:
        if os.path.islink(path):
            return True
        isj = getattr(os.path, "isjunction", None)
        if isj is not None and isj(path):
            return True
        attrs = getattr(os.lstat(path), "st_file_attributes", 0)
        return bool(attrs & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except OSError:
        return False


def find_links(top, limit=20000):
    """Symlinks and junctions anywhere under top (relative paths). Skips .git; node_modules is only checked
    for being a link itself, never entered."""
    found, seen = [], 0
    for dirpath, dirnames, filenames in os.walk(top, followlinks=False):
        keep = []
        for name in dirnames:
            seen += 1
            full = os.path.join(dirpath, name)
            if is_link(full):
                found.append(os.path.relpath(full, top))
            elif name != ".git" and name != "node_modules":
                keep.append(name)
        dirnames[:] = keep
        for name in filenames:
            seen += 1
            full = os.path.join(dirpath, name)
            if is_link(full):
                found.append(os.path.relpath(full, top))
        if seen >= limit or len(found) >= 50:
            break
    return found


def check_worktree_remove(ctx):
    """`git worktree remove` on Windows follows junctions/symlinks inside the worktree (a borrowed
    node_modules, say) and empties the folder they point at."""
    for inv in ctx.git():
        g = inv.git
        if g.sub != "worktree" or not g.rest or g.rest[0] != "remove":
            continue
        rest_w = inv.wargs[len(inv.args) - len(g.rest) + 1:] if g.expanded is None else []
        words = g.rest[1:]
        cands = []
        for k, a in enumerate(words):
            if a.startswith("-"):
                continue
            cands.append(a)
            if k < len(rest_w):
                raw = rest_w[k].raw.strip("'\"").replace("\\", "/")
                cands.append(raw)
        base = ctx.base_dir(inv, g.cdirs)
        for c in cands:
            path = join_dir(base, c)
            if not os.path.isdir(path):
                continue
            links = find_links(path)
            if links:
                shown = ", ".join(links[:5]) + (", ..." if len(links) > 5 else "")
                return (f"{path} contains links ({shown}); git worktree remove can follow them and delete "
                        "what they point at. Remove the links first (Windows: rmdir <path>\\node_modules; "
                        "macOS/Linux: rm <path>/node_modules), then remove the worktree.")
            break
    return None


CHECKS = {
    "push-after-unchecked-step": check_push_after_unchecked_step,
    "conflict-markers": check_conflict_markers,
    "worktree-links": check_worktree_remove,
}


# ======================================================================================= project rules

_RULE_KEYS = {"tool", "pattern", "path", "message", "disable", "id", "comment", "note", "quoted"}
_RX = {}


class RuleFileProblem(Exception):
    pass


def load_project_rules(root):
    """(rules, disabled ids, problems). Bad entries are skipped and reported in `problems`; good ones apply."""
    rules, disabled, problems = [], set(), []
    path = memory_path(root, "guard-rules.json")
    try:
        text = read_text(path)
    except FileNotFoundError:
        return rules, disabled, problems
    except OSError as e:
        problems.append(f"cannot read guard-rules.json: {e}")
        text = None
    if text is not None:
        try:
            data = json.loads(text)
        except ValueError as e:
            problems.append(f"invalid JSON ({e}); no project rules apply until it is fixed")
            data = None
        if data is not None and not isinstance(data, list):
            problems.append("the top level must be a JSON list of rules, not "
                            + type(data).__name__)
            data = None
        for n, r in enumerate(data or [], 1):
            if not isinstance(r, dict):
                problems.append(f"rule {n}: must be an object, got {type(r).__name__}")
                continue
            unknown = sorted(set(r) - _RULE_KEYS)
            if unknown:
                problems.append(f"rule {n}: unknown key(s) {', '.join(map(str, unknown))}")
            if "disable" in r:
                if isinstance(r["disable"], str):
                    disabled.add(r["disable"])
                else:
                    problems.append(f"rule {n}: 'disable' must be a rule id (a string)")
                continue
            if not isinstance(r.get("message"), str) or not r["message"].strip():
                problems.append(f"rule {n}: missing 'message'")
                continue
            if "tool" in r and not isinstance(r["tool"], str):
                problems.append(f"rule {n}: 'tool' must be a string")
                continue
            if "quoted" in r:
                if not isinstance(r["quoted"], bool):
                    problems.append(f"rule {n}: 'quoted' must be true or false")
                    continue
                if "pattern" not in r:
                    problems.append(f"rule {n}: 'quoted' only applies to a 'pattern'")
            ok = False
            if "pattern" in r:
                if not isinstance(r["pattern"], str):
                    problems.append(f"rule {n}: 'pattern' must be a string")
                    continue
                try:
                    _RX[r["pattern"]] = re.compile(r["pattern"], re.IGNORECASE)
                except re.error as e:
                    problems.append(f"rule {n}: bad regex {r['pattern']!r} ({e})")
                    continue
                ok = True
            if "path" in r:
                if not isinstance(r["path"], str):
                    problems.append(f"rule {n}: 'path' must be a string")
                    continue
                ok = True
            if not ok:
                problems.append(f"rule {n}: needs a 'pattern' (regex) or a 'path' (glob)")
                continue
            rules.append(r)
    if problems:
        try:
            raise RuleFileProblem("guard-rules.json: " + "; ".join(problems))
        except RuleFileProblem:
            log_error(root, "guard-rules.json has problems")
    return rules, disabled, problems


def tool_matches(rule_tool, tool_name):
    names = rule_tool.split("|")
    return (tool_name in names or ("Bash" in names and tool_name in SHELL_TOOLS)
            or (tool_name == "MultiEdit" and ("Edit" in names or "Write" in names)))


def project_rule_hit(ctx, rule):
    tool = rule.get("tool", "Bash")
    if "pattern" in rule and ctx.invs and tool_matches(tool, ctx.tool):
        rx = _RX.get(rule["pattern"]) or re.compile(rule["pattern"], re.IGNORECASE)
        if any(rx.search(inv.mtext(rule.get("quoted", False))) for inv in ctx.invs):
            return True
    if "path" in rule:
        glob = rule["path"]
        if ctx.tool in SHELL_TOOLS:
            # Path rules also guard shell commands: `cat secret.txt` is the same leak as Read(secret.txt).
            if any(glob_hit(x, glob) for x in shell_read_operands(ctx)):
                return True
        elif ctx.path and tool_matches(tool, ctx.tool) and glob_hit(ctx.path.replace("\\", "/"), glob):
            return True
    return False


# ======================================================================================= entry points

def project_dir(data):
    return _project_dir(data.get("cwd"))


def evaluate(tool, command="", path="", cwd="", root=None, tool_input=None):
    """Agent-neutral entry point. tool: Claude-style name ("Bash", "PowerShell", "Read", "Edit", "Write",
    "MultiEdit", "Grep"). tool_input: the tool's raw input (needed to judge edits of guard-rules.json).

    Returns the block message, or None if the call is allowed. Never raises: a rule or check that crashes is
    logged (errors.log) and skipped, the others still run.
    """
    try:
        tool = tool if isinstance(tool, str) else ""
        command = command[:MAX_INPUT] if isinstance(command, str) else ""
        path = path if isinstance(path, str) else ""
        cwd = cwd if isinstance(cwd, str) else ""
        root = root or _project_dir(cwd)
        path = path.replace("\\", "/")
    except Exception:
        return None
    try:
        rules, disabled, _problems = load_project_rules(root)
    except Exception:
        log_error(root, "guard: loading guard-rules.json")
        rules, disabled = [], set()
    ctx = Ctx(tool, command, path, cwd, root, tool_input)
    try:
        ctx.analyze()
    except Exception:
        log_error(root, "guard: reading the command")
    for rule in DEFAULT_RULES:
        if rule["id"] in disabled:
            continue
        try:
            if rule["fn"](ctx):
                return rule["message"]
        except Exception:
            log_error(root, f"guard: rule {rule['id']}")
    for rule in rules:
        try:
            if project_rule_hit(ctx, rule):
                return rule["message"]
        except Exception:
            log_error(root, "guard: a project rule")
    if tool in SHELL_TOOLS and command:
        for check_id, check in CHECKS.items():
            if check_id in disabled:
                continue
            try:
                msg = check(ctx)
                if msg:
                    return msg
            except Exception:
                log_error(root, f"guard: check {check_id}")
    return None


def main():
    """Claude Code hook entry (kept for older installs; hook.py is the multi-agent entry)."""
    import hook
    hook.run("claude")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)
