#!/usr/bin/env python3
"""Answer Claude Code's permission prompts for commands that only read.

A PermissionRequest hook, declared in the frontmatter of /route and /audit.  It
runs only when Claude Code is about to ask, so a report is not stopped by a
command the permission rules cannot express: a path with an escaped space, a
shell loop, `find` with parentheses.  It says "allow" only when it can prove that
every command in the line reads and nothing else.  Otherwise it prints nothing
and the normal prompt appears.  It never denies, and only ever approves Bash.

Anything the parser does not know is "not proven", never "probably fine".  The
shell is zsh, hence some refusals that look odd: an unquoted `(` can be a glob
qualifier, which runs code, and assigning `path` changes PATH.

Every request is logged, one JSON object a line, to
~/.local/state/ps-claude/permission-requests.jsonl (PS_PERMISSION_LOG overrides).
Since the hook runs only before a prompt, an "allowed" line is a prompt saved and
an "asked" line is one that was shown.  `allow_reads.py --report` summarises it.

Standard library only; must run under macOS's own Python 3.9.
"""

import json
import os
import re
import sys
from collections import Counter
from datetime import datetime

LOG = "~/.local/state/ps-claude/permission-requests.jsonl"
MAX_COMMAND = 10000
MAX_DEPTH = 4


class NotProven(Exception):
    """The command could not be shown to be read-only; the message says why."""


# --- Lexer -----------------------------------------------------------------


class Word:
    """One shell word.

    `text` is its value with quotes removed; an expansion leaves `$` in it.
    `bare` is True when no part was quoted or escaped, so it can be a keyword.
    `expands` is True when a variable or command substitution is in it.
    `glob` is True when it holds an unquoted glob or brace, `lead` when its
    first character is one or is an expansion, so it could become an option.
    """

    def __init__(self):
        self.text = ""
        self.bare = True
        self.expands = False
        self.glob = False
        self.lead = False

    def add(self, char):
        self.text += char


class Op(str):
    """An operator token: | && || ; or a newline (as ;)."""


NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def substitution(text, start, depth):
    """Check the `$(...)` whose body begins at START; return the index after it."""
    level, i, quote = 1, start, None
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'":
            i += 2
            continue
        if quote:
            if c == quote:
                quote = None
            elif quote == '"' and text.startswith("$(", i):
                raise NotProven("substitution inside a quoted substitution")
        elif c in "'\"":
            quote = c
        elif c == "(":
            level += 1
        elif c == ")":
            level -= 1
            if not level:
                check_command(text[start:i], depth + 1)
                return i + 1
        i += 1
    raise NotProven("unterminated substitution")


def expansion(text, i, word, depth):
    """Read the expansion at TEXT[I] == '$' into WORD; return the index after it."""
    if not word.text and word.bare:
        word.lead = True
    nxt = text[i + 1 : i + 2]
    if text.startswith("$((", i):
        raise NotProven("arithmetic expansion")
    if nxt == "(":
        end = substitution(text, i + 2, depth)
    else:
        m = NAME.match(text, i + 1)
        if not m:
            if nxt in ("", " ", '"', "/", "|", ")", "\\", "\n"):
                word.add("$")  # a lone dollar, as in a regular expression
                return i + 1
            raise NotProven("expansion $" + nxt)
        end = m.end()
        if text[end : end + 1] in ("[", ":"):
            raise NotProven("variable subscript or modifier")
    word.expands = True
    word.add("$")
    return end


def lex(text, depth):
    """Split TEXT into Words and Ops, checking substitutions on the way."""
    tokens, word, i = [], None, 0

    def end_word():
        nonlocal word
        if word is not None:
            tokens.append(word)
            word = None

    def current():
        nonlocal word
        if word is None:
            word = Word()
        return word

    while i < len(text):
        c = text[i]
        if c in " \t":
            end_word()
            i += 1
        elif c == "\n" or c == ";":
            end_word()
            if text.startswith(";;", i):
                raise NotProven("case statement")
            tokens.append(Op(";"))
            i += 1
        elif c == "&":
            end_word()
            if not text.startswith("&&", i):
                raise NotProven("background job or &> redirect")
            tokens.append(Op("&&"))
            i += 2
        elif c == "|":
            end_word()
            if text.startswith("||", i):
                tokens.append(Op("||"))
                i += 2
            elif text.startswith("|&", i):
                raise NotProven("|& pipe")
            else:
                tokens.append(Op("|"))
                i += 1
        elif c in "<>":
            # A file descriptor number directly before the sign belongs to it.
            if word is not None and word.bare and word.text in ("0", "1", "2"):
                word = None
            end_word()
            m = re.match(r">{1,2}[ \t]*/dev/null(?=[\s;|&)]|$)|>&[12](?=[\s;|&)]|$)", text[i:])
            if not m:
                m = re.match(r"<[ \t]*/dev/null(?=[\s;|&)]|$)", text[i:])
            if not m:
                raise NotProven("redirect")
            i += m.end()
        elif c in "()":
            raise NotProven("unquoted parenthesis")
        elif c == "`":
            raise NotProven("backtick substitution")
        elif c == "#" and word is None:
            raise NotProven("comment")  # whether the shell agrees depends on its options
        elif c == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise NotProven("unterminated quote")
            w = current()
            w.bare = False
            w.add(text[i + 1 : end])
            i = end + 1
        elif c == '"':
            w = current()
            w.bare = False
            i += 1
            while True:
                if i >= len(text):
                    raise NotProven("unterminated quote")
                d = text[i]
                if d == '"':
                    i += 1
                    break
                if d == "`":
                    raise NotProven("backtick substitution")
                if d == "\\" and text[i + 1 : i + 2] in ('"', "\\", "$", "`"):
                    w.add(text[i + 1])
                    i += 2
                elif d == "\\" and text[i + 1 : i + 2] == "\n":
                    i += 2
                elif d == "$":
                    if text.startswith("${", i):
                        raise NotProven("${} expansion")
                    if text.startswith('$"', i):
                        w.add("$")
                        i += 1
                        continue
                    before = w.text
                    i = expansion(text, i, w, depth)
                    if not before and w.expands:
                        w.lead = True
                else:
                    w.add(d)
                    i += 1
        elif c == "\\":
            if i + 1 >= len(text):
                raise NotProven("trailing backslash")
            if text[i + 1] == "\n":
                i += 2
                continue
            w = current()
            w.bare = False
            w.add(text[i + 1])
            i += 2
        elif c == "$":
            if text[i + 1 : i + 2] in ("'", '"', "{"):
                raise NotProven("$' or ${ expansion")
            i = expansion(text, i, current(), depth)
        elif c == "~" and word is None and text[i + 1 : i + 2] in ("/", "", " ", "\n", "|", ";", "&"):
            current().add(c)
            i += 1
        elif c == "!" and word is None and text[i + 1 : i + 2] in (" ", "\t"):
            current().add(c)
            i += 1
        else:
            w = current()
            if c in "*?[{":
                w.lead = w.lead or not w.text
                w.glob = True
            elif c == "=" and not w.text:
                raise NotProven("=command expansion")
            elif c in "^~" and not w.text:
                raise NotProven("glob operator")
            w.add(c)
            i += 1
    end_word()
    return tokens


# --- Commands --------------------------------------------------------------

# Read their arguments or standard input and write only to standard output,
# whatever options they are given.
PLAIN = set(
    """grep egrep fgrep head wc ls cat cut echo pwd test [ true false : stat du tr nl
    comm basename dirname realpath readlink jq paste fold rev seq cmp shasum md5
    strings mdls column which type expr cd""".split()
)

# Names zsh ties to a special meaning, so that assigning them changes what runs.
TIED = set(
    """path cdpath fpath mailpath manpath module_path fignore psvar watch argv status
    pipestatus options commands functions aliases builtins""".split()
)


def safe_name(name):
    return bool(re.fullmatch(r"[a-z_][a-z0-9_]*", name)) and name not in TIED


def literal(words, what):
    """Refuse when a word could turn into an option: a leading expansion or glob."""
    for w in words:
        if w.text in ("{}", "-I{}"):
            continue
        if w.lead or (w.glob and w.text.startswith("-")) or (w.expands and w.text.startswith("-")):
            raise NotProven("%s with an argument that isn't literal" % what)


def short_has(text, letters):
    """True when TEXT is a short-option cluster holding one of LETTERS."""
    return text.startswith("-") and not text.startswith("--") and any(c in text[1:] for c in letters)


def check_find(args):
    literal(args, "find")
    for w in args:
        t = w.text
        if re.match(r"-(exec|ok|delete|rm|fprint|fls|files0-from)", t):
            raise NotProven("find " + t)
        if t.startswith("--") or (t.startswith("-f") and t not in ("-follow", "-false", "-fstype", "-flags", "-f")):
            raise NotProven("find " + t)


SED_ADDRESS = r"(?:\d+|\$|/(?:[^/\\\n]|\\.)*/I?)"
SED_SAFE = re.compile(
    # An optional address or range, then print, delete, quit, line number, or a
    # substitution whose flags can neither write a file nor run a command.
    r"\s*(?:" + SED_ADDRESS + r"(?:\s*,\s*(?:\+\d+|" + SED_ADDRESS + r"))?)?\s*!?\s*"
    r"(?:[pdq=]|s([/|,#])(?:(?!\1)[^\\\n]|\\.)*\1(?:(?!\1)[^\\\n]|\\.)*\1[gpI0-9]*)?\s*"
)


def check_sed_script(word):
    if word.expands:
        raise NotProven("sed script with an expansion")
    # A delimiter inside a bracket expression is where this and sed could disagree.
    if re.search(r"\[[^\]]*[/|,#;]", word.text):
        raise NotProven("sed script with a delimiter in brackets")
    for part in re.split(r"[;\n]", word.text):
        if not SED_SAFE.fullmatch(part):
            raise NotProven("sed script that does more than print")


def check_sed(args):
    literal(args, "sed")
    scripts, operands, i = [], [], 0
    while i < len(args):
        t = args[i].text
        if t in ("-e", "-ne"):
            i += 1
            if i >= len(args):
                raise NotProven("sed -e without a script")
            scripts.append(args[i])
        elif t in ("-n", "-E", "-r", "-nE", "-En", "-nr", "-rn"):
            pass
        elif t.startswith("-"):
            raise NotProven("sed " + t)
        else:
            operands.append(args[i])
        i += 1
    if not scripts and not operands:
        raise NotProven("sed without a script")
    for script in scripts or operands[:1]:
        check_sed_script(script)


def check_sort(args):
    literal(args, "sort")
    for w in args:
        t = w.text
        if t.startswith("--"):
            if t.split("=")[0] not in (
                "--reverse", "--numeric-sort", "--unique", "--key", "--field-separator",
                "--ignore-case", "--version-sort", "--human-numeric-sort", "--stable",
            ):
                raise NotProven("sort " + t)
        elif short_has(t, "oTS"):
            raise NotProven("sort " + t)


def check_uniq(args):
    literal(args, "uniq")
    if len([w for w in args if not w.text.startswith("-")]) > 1:
        raise NotProven("uniq with an output file")


GIT_READS = set("log show diff status ls-files ls-tree blame shortlog rev-parse describe".split())


def check_git(args):
    literal(args, "git")
    i = 0
    while i < len(args) and args[i].text.startswith("-"):
        if args[i].text == "-C":
            i += 2
        elif args[i].text == "--no-pager":
            i += 1
        else:
            raise NotProven("git " + args[i].text)
    if i >= len(args) or args[i].text not in GIT_READS:
        raise NotProven("git " + (args[i].text if i < len(args) else "alone"))
    for w in args[i + 1 :]:
        t = w.text
        # Git accepts any unambiguous prefix of a long option.
        if re.match(r"--(o$|ou|op|ext|textc)", t) or t.startswith("-O"):
            raise NotProven("git " + t)


def check_pdftotext(args):
    literal(args, "pdftotext")
    if len(args) < 2 or args[-1].text != "-":
        raise NotProven("pdftotext writing a file")


def check_awk(args):
    literal(args, "awk")
    i, program = 0, None
    while i < len(args):
        t = args[i].text
        if t in ("-F", "-v"):
            i += 1
        elif re.match(r"-[Fv].", t):
            pass
        elif t.startswith("-"):
            raise NotProven("awk " + t)
        else:
            program = t
            break
        i += 1
    if program is None:
        raise NotProven("awk without a program")
    if re.search(r">|\||system|getline|close|fflush|@|printf?\s*\(.*\)\s*>", program):
        raise NotProven("awk program that could write or run something")


def check_tail(args):
    for w in args:
        if short_has(w.text, "fF") or w.text.startswith("--f") or w.text.startswith("--r"):
            raise NotProven("tail that follows")


def check_xargs(args):
    literal(args, "xargs")
    i = 0
    while i < len(args):
        t = args[i].text
        if t in ("-0", "-r", "-t"):
            i += 1
        elif t in ("-n", "-I", "-L", "-P"):
            i += 2
        elif re.fullmatch(r"-[nLP]\d+", t) or re.fullmatch(r"-I\S+", t):
            i += 1
        else:
            break
    if i >= len(args) or args[i].text not in PLAIN - {"cd"}:
        raise NotProven("xargs running something other than a plain reader")


def check_paperlib(args):
    literal(args, "paperlib")
    rest = [w.text for w in args]
    if rest[:1] == ["-C"]:
        rest = rest[2:]
    if rest[:1] != ["info"]:
        raise NotProven("paperlib " + (rest[0] if rest else "alone"))


def check_date(args):
    literal(args, "date")
    i = 0
    while i < len(args):
        t = args[i].text
        if t in ("-r", "-v"):
            i += 1
        elif not (t.startswith("+") or t in ("-u", "-j", "-R", "-I") or re.match(r"-v.", t)):
            raise NotProven("date " + t)
        i += 1


def check_read(args):
    for w in args:
        if w.text.startswith("-"):
            if w.text not in ("-r",):
                raise NotProven("read " + w.text)
        elif not safe_name(w.text) or w.expands:
            raise NotProven("read into " + w.text)


def check_printf(args):
    """zsh evaluates a number argument as arithmetic, which can run a command."""
    if not args or args[0].text.startswith("-") or args[0].expands or args[0].lead:
        raise NotProven("printf format that isn't literal")
    if any(w.expands for w in args) and re.search(r"%(?![s%])", args[0].text):
        raise NotProven("printf of an expansion as a number")


def check_test(args):
    """So does a numeric comparison, for the same reason."""
    if any(w.expands for w in args) and any(
        w.text in ("-eq", "-ne", "-lt", "-le", "-gt", "-ge", "-v", "-t") for w in args
    ):
        raise NotProven("numeric test of an expansion")


def check_grep(args):
    """grep may be ugrep (Claude Code's shell makes it so), which can run programs."""
    literal(args, "grep")
    for w in args:
        t = w.text
        if t.startswith("---") or re.match(r"--(filt|pag|view|save|conf|query|format-open)", t):
            raise NotProven("grep " + t)
        if short_has(t, "Q@") and not re.match(r"-[A-Za-z]*[ef]", t):
            raise NotProven("grep " + t)


def check_file(args):
    literal(args, "file")
    if any(short_has(w.text, "C") or w.text.startswith("--c") for w in args):
        raise NotProven("file compiling a magic file")


def check_diff(args):
    literal(args, "diff")
    if any(w.text.startswith("--o") or w.text in ("-o", "--to-file") for w in args):
        raise NotProven("diff writing a file")


def no_dash_o(args):
    literal(args, "this command")
    if any(short_has(w.text, "o") or w.text.startswith("--out") for w in args):
        raise NotProven("an output file option")


CHECKED = {
    "grep": check_grep,
    "egrep": check_grep,
    "fgrep": check_grep,
    "test": check_test,
    "[": check_test,
    "find": check_find,
    "sed": check_sed,
    "sort": check_sort,
    "uniq": check_uniq,
    "git": check_git,
    "pdftotext": check_pdftotext,
    "pdfinfo": no_dash_o,
    "awk": check_awk,
    "tail": check_tail,
    "xargs": check_xargs,
    "paperlib": check_paperlib,
    "date": check_date,
    "read": check_read,
    "printf": check_printf,
    "file": check_file,
    "diff": check_diff,
    "mdfind": no_dash_o,
}

# The report reads untrusted captures, so a read of these is always the user's call.
SECRET = re.compile(
    r"\.ssh\b|\.aws\b|\.gnupg|\.netrc|\.env\b|\.pgpass|\.kube\b|\.docker/|keychain|credential|secret"
    r"|\.config/(?:gh|hub|rclone)|id_(?:rsa|ed25519|ecdsa)|\.pem\b|cookies|\.claude\.json|authinfo|password",
    re.I,
)

KEYWORDS = {"do", "done", "then", "else", "elif", "fi", "if", "while", "until", "!"}


def check_simple(words):
    """Check one simple command, after its keywords are taken off."""
    while words and words[0].bare and words[0].text in KEYWORDS:
        word = words.pop(0)
        if word.text in ("done", "fi") and words:
            raise NotProven("words after " + word.text)
    if not words:
        return
    if words[0].bare and words[0].text == "for":
        if len(words) < 3 or words[2].text != "in" or not words[1].bare:
            raise NotProven("for loop of an unknown form")
        if not safe_name(words[1].text):
            raise NotProven("loop variable " + words[1].text)
        return
    while words:
        m = re.match(r"([A-Za-z_][A-Za-z0-9_]*)(\[|\+?=)", words[0].text)
        if not m or words[0].text.startswith("$"):
            break
        name = m.group(1)
        if m.group(2) != "=" or not (
            safe_name(name) or (name in ("IFS", "LC_ALL", "LANG") and not words[0].expands)
        ):
            raise NotProven("assignment to " + name)
        words.pop(0)
    if not words:
        return
    name, args = words[0], words[1:]
    if name.expands or (name.glob and name.text != "["):
        raise NotProven("command name that isn't literal")
    if not name.bare:
        raise NotProven("quoted command name")
    if name.text in CHECKED:
        CHECKED[name.text](args)
    elif name.text in PLAIN:
        pass
    else:
        raise NotProven("command " + name.text)


def check_command(text, depth=0):
    """Return quietly when TEXT is proven to only read; raise NotProven otherwise."""
    if depth > MAX_DEPTH:
        raise NotProven("nested too deeply")
    if not text.strip():
        raise NotProven("empty")
    if len(text) > MAX_COMMAND:
        raise NotProven("too long")
    if any(ord(c) < 32 and c not in "\n\t" for c in text):
        raise NotProven("control character")
    words = []
    for token in lex(text, depth) + [Op(";")]:
        if isinstance(token, Op):
            check_simple(words)
            words = []
        else:
            words.append(token)


def check_secrets(command):
    """Refuse a command that names a place secrets are kept, as written or dequoted."""
    if SECRET.search(command) or SECRET.search(re.sub(r"[\"'\\]", "", command)):
        raise NotProven("names a place secrets are kept")


def verdict(command):
    """Return (True, "read-only") or (False, the reason it isn't proven)."""
    try:
        check_secrets(command)
        check_command(command)
    except NotProven as reason:
        return False, str(reason)
    except Exception as error:  # a bug here must never approve or break anything
        return False, "hook error: %s" % type(error).__name__
    return True, "read-only"


# --- Hook, log and report --------------------------------------------------


def log_path():
    return os.path.expanduser(os.environ.get("PS_PERMISSION_LOG") or LOG)


def write_log(entry):
    """Append ENTRY; a log that cannot be written must not break the session."""
    try:
        path = log_path()
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def handle(request):
    """Return the hook's answer to REQUEST, a dict, or None to let the prompt appear."""
    tool = request.get("tool_name", "")
    tool_input = request.get("tool_input") or {}
    entry = {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "session": request.get("session_id", ""),
        "tool": tool,
    }
    allowed = False
    if tool == "Bash":
        command = tool_input.get("command", "")
        allowed, reason = verdict(command)
        entry.update(command=command, reason=reason)
    else:
        entry["reason"] = "not a shell command"
        # Never the content of an edit; only where a read or fetch was going.
        if tool not in ("Edit", "Write", "NotebookEdit"):
            entry["target"] = str(
                tool_input.get("url") or tool_input.get("file_path") or tool_input.get("subagent_type") or ""
            )
    entry["outcome"] = "allowed" if allowed else "asked"
    write_log(entry)
    if not allowed:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}}


def report(lines):
    """Return a summary of the log's LINES as text."""
    saved, asked, edits, sessions, dates, samples = 0, Counter(), Counter(), set(), [], {}
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        sessions.add(e.get("session"))
        dates.append(e.get("time", ""))
        if e.get("outcome") == "allowed":
            saved += 1
        elif e.get("tool") in ("Edit", "Write", "NotebookEdit"):
            edits[e["tool"]] += 1
        else:
            key = "%s: %s" % (e.get("tool"), e.get("reason"))
            asked[key] += 1
            samples.setdefault(key, []).append((e.get("command") or e.get("target") or "")[:160])
    out = [
        "%d prompts saved, %d shown for something other than an edit, %d edits asked (by design); %d sessions, %s"
        % (
            saved,
            sum(asked.values()),
            sum(edits.values()),
            len(sessions),
            "%s to %s" % (min(dates)[:10], max(dates)[:10]) if dates else "no entries yet",
        )
    ]
    for key, count in asked.most_common():
        out.append("\n%3d  %s" % (count, key))
        out.extend("       %s" % s.replace("\n", " ⏎ ") for s in samples[key][:3])
    return "\n".join(out)


def main(argv):
    if "--report" in argv:
        try:
            with open(log_path(), encoding="utf-8") as f:
                print(report(f))
        except FileNotFoundError:
            print("No log yet at " + log_path())
        return 0
    if "--check" in argv:  # for trying a command by hand
        print(*verdict(argv[-1]))
        return 0
    try:
        request = json.load(sys.stdin)
    except ValueError:
        return 0
    answer = handle(request) if isinstance(request, dict) else None
    if answer:
        json.dump(answer, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
