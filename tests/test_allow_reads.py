"""Tests for skills/_shared/allow_reads.py, the hook that answers read-only prompts.

The refusals matter most: an allowed command runs without anyone looking at it.
"""

import importlib.util
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "skills" / "_shared" / "allow_reads.py"
spec = importlib.util.spec_from_file_location("allow_reads", SCRIPT)
allow_reads = importlib.util.module_from_spec(spec)
spec.loader.exec_module(allow_reads)

ALLOWED = [
    # The commands that stopped a /route session on a prompt, as they were sent.
    r"""grep -rliE "macro" /Users/me/obsidian/50\ Interests/Photography --include='*.md'""",
    r"""cd /Users/me/inbox/info && wc triage.md && grep -nE '^## [0-9]+ — ' triage.md | while IFS= read -r l; """
    r"""do id=$(echo "$l" | sed 's/.* — //'); [ -d "$id" ] && s=open || s=FILED; echo "$s $l"; done | head -60""",
    r"""pdftotext -f 1 -l 6 -layout "/Users/me/Downloads/A book. Subtitle.pdf" - | head -20""",
    r"git -C /Users/me/notes/org log --oneline -8 --stat",
    # The find that zsh rejected, with its parentheses escaped as it should have been.
    r"find /Users/me/obsidian -not -path '*/.*' \( -iname '*follow*' -o -iname '*people*' \)",
    r"find /Users/me/obsidian '(' -iname '*a*' ')' -type f",
    # What reports are made of.
    r"""grep -rnE --include='*.org' 'a|b$|c' /n /o 2>/dev/null | cut -c1-160 | sort -u | head -5""",
    r"sed -n -e '1,16p' -e '271,290p' /n/RL.org",
    r"sed -n '1,31p;1180,1400p' /n/Generative_AI.org",
    r"sed -n '/^\* Agents/,/^\* /p' /n/RL.org",
    r"""for f in /n/a.org /n/b.org; do echo "== $f"; wc -l "$f"; done""",
    r"if [ -f /n/a.org ]; then head -3 /n/a.org; else echo none; fi",
    r"paperlib -C /Users/me/papers info 2607.24904 --json",
    "ls /n\nls /o",
    r"awk -F: '{print $1, $2}' /n/a.org",
    r"awk 'NR==3 {print; exit}' /n/a.org",
    r"find /n -name '*.org' | xargs grep -l robot",
    r"find /n -name '*.org' -print0 | xargs -0 -n 1 wc -l",
    r"date +%F",
    r"printf '%s\n' a b",
    r'grep -c "costs \$5" /n/a.org',
    r"ls /n >/dev/null 2>&1 && echo yes",
    r"LC_ALL=C sort /n/a.org",
]

REFUSED = [
    # Writes and deletions.
    "rm /n/a", "rm -r /n/a && ls /n", "mv a b", "cp a b", "tee /n/a", "touch a", "mkdir a", "ln -s a b",
    "cat a > b", "cat a >> b", "echo x >| b", "ls &> b", "ls 2> b", "cat <> b", "echo x > /dev/nullx",
    "find /n -delete", "find /n -exec rm {} +", "find /n -execdir rm {} +", "find /n -ok rm {} +",
    "find /n -fprint b", "find /n -fls b", "find /n -rm", "find -f /n -- -delete", "find -files0-from a",
    "find /n '-delete'", r"find /n \-delete", "find /n -d*", "find /n {-delete,-print}", "find /n -{delete,print}",
    'find /n "$x"', "find /n *",
    "sed -i s/a/b/ f", "sed -i '' s/a/b/ f", "sed -n 'w out' f", "sed -n '1,2w out' f", "sed 's/a/b/w out' f",
    "sed 's/a/b/e' f", "sed -n 'e rm x' f", "sed -f script f", "sed -n '1{w out\n}' f", "sed '1r x' f",
    "sed -n '/[/p;/]/w out' f", 'sed -n "$x" f', "sed --in-place s/a/b/ f", "sed -ni 1p f",
    "sort -o out f", "sort -uo out f", "sort --output=out f", "sort --compress-program=sh f", "sort -T /x f",
    "uniq a b", "pdftotext a.pdf", "pdftotext a.pdf out.txt",
    "git commit -m x", "git checkout .", "git -c alias.x='!rm' x", "git -c core.pager=sh log", "git log --output=f",
    "git diff --ext-diff", "git log --textconv", "git grep -Osh x", "git --exec-path=/x log", "git branch -D x",
    "awk '{print > \"f\"}' a", "awk 'BEGIN{system(\"rm x\")}'", "awk '{print | \"sh\"}' a", "awk -f p a",
    "awk 'BEGIN{\"rm x\" | getline}'", "awk -i inplace '{print}' a",
    "date 120112002026", "tail -f a", "tail -F a", "file -C -m a",
    # Anything that runs something else.
    "curl https://x", "python3 -c 'x'", "bash -c 'ls'", "sh x", "eval ls", "env ls", "command ls", "exec ls",
    "sudo ls", "nohup ls", "time ls", "source x", ". x", "osascript -e x", "open x", "xargs rm", "ls | xargs sh -c x",
    "ls | xargs -I{} rm {}", "ls | xargs sed -i s/a/b/", "ls | sh", "nc x 1", "ssh x", "make", "npm test",
    "paperlib add 2607.24904", "paperlib -C /p sync", "'r'm a", "r\\m a", '"ls" a', "$x a", "l* a",
    "PATH=/evil ls", "path=/evil ls", "path=/evil; ls", "for path in /evil; do ls; done",
    "for PATH in /evil; do ls; done", "echo /evil | read path", "echo /evil | read PATH", "x[1]=2", "x+=y",
    "read -A path", "echo `rm x`", "echo $(rm x)", 'echo "$(rm x)"', "echo $(ls; rm x)", "echo $(echo $(rm x))",
    "diff <(ls) <(rm x)", "cat =(rm x)", "echo =rm", "ls *(e:'rm x':)", "ls *(.)", "echo ${x:-y}", "echo ${(e)x}",
    "echo $'a'", "echo $((1))", "echo $x[1]", "echo $x:h", "(rm x)", "{ rm x; }", "f() { rm x; }", "f() ls",
    "ls & rm x", "ls || rm x", "ls; rm x", "ls\nrm x", "ls | rm x", "! rm x", "if rm x; then ls; fi",
    "while rm x; do ls; done", "for f in a; do rm x; done", "case x in x) rm x;; esac", "ls # '\nrm x #'",
    '[ "$x" -eq 1 ]', 'test "$x" -gt 1', "printf '%d' \"$x\"", "printf -v path x", 'printf "$x"',
    "grep --filter='*:rm x' a b", "grep --pager=rm a b", "grep --view=rm a b", "grep ---conf a b",
    "grep --save-config a", "grep -Q a", 'grep a "$f"', "grep a *",
    "ls <<EOF\nx\nEOF", "cat <<< x", "cat < f", "ls\x00rm", "ls \x1b", "echo 'unterminated", "echo \\",
    # Broken in zsh, and unquoted parentheses in general.
    "find /Users/me/obsidian -not -path '*/.*' ( -iname '*follow*' -o -iname '*people*' )",
    # Secrets are never approved, however they are spelled.
    "cat /Users/me/.ssh/id_rsa", "cat /Users/me/.s'sh'/config", "cat ~/.aws/credentials", "head /p/.env",
    "cat /Users/me/.s\\sh/config", "cat ~/.claude.json",
    "x" * 10001,
]


@pytest.mark.parametrize("command", ALLOWED)
def test_reads_are_allowed(command):
    assert allow_reads.verdict(command) == (True, "read-only")


@pytest.mark.parametrize("command", REFUSED)
def test_everything_else_is_left_to_the_prompt(command):
    allowed, reason = allow_reads.verdict(command)
    assert not allowed
    assert reason and not reason.startswith("hook error")


def run(request, log, *args):
    env = dict(os.environ, PS_PERMISSION_LOG=str(log))
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], input=request, env=env, capture_output=True, text=True, check=True
    ).stdout


def entries(log):
    return [json.loads(line) for line in log.read_text().splitlines()]


def test_hook_allows_and_logs_a_read(tmp_path):
    log = tmp_path / "state" / "log.jsonl"
    out = json.loads(run(json.dumps({"tool_name": "Bash", "session_id": "s", "tool_input": {"command": "ls /n"}}), log))
    assert out["hookSpecificOutput"] == {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}
    (entry,) = entries(log)
    assert (entry["outcome"], entry["command"], entry["session"]) == ("allowed", "ls /n", "s")
    assert stat.S_IMODE(log.stat().st_mode) == 0o600


def test_hook_stays_silent_and_logs_why(tmp_path):
    log = tmp_path / "log.jsonl"
    assert run(json.dumps({"tool_name": "Bash", "tool_input": {"command": "rm x"}}), log) == ""
    (entry,) = entries(log)
    assert (entry["outcome"], entry["reason"]) == ("asked", "command rm")


@pytest.mark.parametrize("tool", ["Edit", "Write", "WebFetch", "Read", "mcp__x__y"])
def test_other_tools_are_logged_but_never_approved(tmp_path, tool):
    log = tmp_path / "log.jsonl"
    request = {"tool_name": tool, "tool_input": {"file_path": "/n/a", "content": "PRIVATE", "new_string": "PRIVATE"}}
    assert run(json.dumps(request), log) == ""
    assert "PRIVATE" not in log.read_text()
    assert entries(log)[0]["outcome"] == "asked"


@pytest.mark.parametrize("request_", ["", "not json", "[]", "{}", '{"tool_name": "Bash"}'])
def test_bad_input_never_approves(tmp_path, request_):
    out = run(request_, tmp_path / "log.jsonl")
    assert out == "" or json.loads(out)["hookSpecificOutput"]["decision"]["behavior"] != "allow"


def test_unwritable_log_does_not_break_the_hook(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("")
    out = run(json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}), blocker / "log.jsonl")
    assert "allow" in out


def test_report_counts_prompts_saved_and_groups_the_rest(tmp_path):
    log = tmp_path / "log.jsonl"
    for tool, tool_input in [
        ("Bash", {"command": "ls /n"}),
        ("Bash", {"command": "rm a"}),
        ("Bash", {"command": "rm b"}),
        ("Edit", {"file_path": "/n"}),
    ]:
        run(json.dumps({"tool_name": tool, "session_id": "s", "tool_input": tool_input}), log)
    text = run("", log, "--report")
    assert text.startswith("1 prompts saved, 2 shown for something other than an edit, 1 edits asked")
    assert "2  Bash: command rm" in text and "rm a" in text


def test_report_without_a_log(tmp_path):
    assert "No log yet" in run("", tmp_path / "none.jsonl", "--report")
