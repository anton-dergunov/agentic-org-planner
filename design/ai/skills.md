# Planning skills

The two Claude Code skills that maintain the plans — `/route` files captured
material, `/audit` reviews what is already filed — and how they reach a vault.

**Status:** built
**Code:** `skills/` (`_shared/lenses.md`, `audit/SKILL.md`, `route/SKILL.md`);
`lisp/ps-skills.el`; settings block `** Skills (ps-skills.el)`

## Problem

Plans accreted bottom-up: when finding good material was the hard part, the
natural move was to save a link under a topic heading, so files read as link
collections with a latent purpose. Now that references can be generated on
demand, a plan should say *what to learn or do*. Turning link piles into tasks,
trimming what is outdated and filing new captures were each done with long
hand-typed instructions, repeated per item. The requirement: define the process
once, and when the output is wrong, fix the process rather than the output. That
is a skill.

## Decisions

**Three layers, no duplication.** The rule everything else follows from.

| Layer | Holds | Loaded |
|---|---|---|
| `AGENTS.md` + the generated context it imports | Invariants of the notes: TODO keywords, task shape, Org formatting, where reference material goes, never commit | every session |
| A file's charter (its header) | What *this* file is for, and what "good" means here | on demand, when a skill targets the file |
| Skill | The procedure: what to check, in what order, how to report | on invocation |

A skill never restates `AGENTS.md`; two sources drift and then neither is
followed. Facts about the notes go in `AGENTS.md`, procedure shared by more than
one skill goes in `_shared/lenses.md`, and a `SKILL.md` holds only what is unique
to it. A third skill would reuse `lenses.md` unchanged.

**The standard of "good" lives in the file it governs.** It is not uniform: a
technical plan wants currency and good sources; a hobby file may value design and
enjoyment over information density; a travel file wants ready-to-go ideas, not
coverage. Forty standards in one skill would be unmaintainable, and in `AGENTS.md`
would load forty to use one. A charter states both what lives in the file *and*
what does not — the exclusion clause is what makes routing decidable. Its one-line
`#+SUBTITLE:` feeds the file index in the generated context
([agent-context.md](agent-context.md)), so routing can pick a file without
opening all of them; the full charter is read only when a skill targets the file.
No charter: the skill says so and uses common sense, never an invented standard.

**Pointers, never copies, for shared reference data.** Several files may need
the same grounding (for example career data: a CV, demand data). `AGENTS.md`
names the paths once; a charter only declares that it needs them.

**Exactly two skills.** They share the lenses but differ in pipeline order and
cost. `/audit` runs `vet → task → group`; `/route` runs `vet → dup → task →
destination`. Duplicate search comes early when routing — "you already have this"
kills an item before effort is spent shaping it — and is off by default when
auditing, where a search across every file rarely pays off. One skill would need
a mode flag that changes both order and cost: two skills wearing one name.

**Lenses inside one skill, not chained skills.** Skills invoking skills is
fragile. Granularity comes from naming lenses in the call (`/audit
Play/Travel.org vet`).

| Lens | Question | Search space | Cost |
|---|---|---|---|
| `vet` | Does it deserve its place? Currency, source quality, *local* redundancy; old-but-foundational is not outdated | the item | free |
| `task` | Is it a well-shaped, self-contained, actionable task? | the item | free |
| `group` | Right section? Should sections merge or split? Does the structure still fit? | the scope | cheap |
| `dup` | Does it already exist in another file? | every file | expensive |

The lenses are a pipeline: a `DROP` ends the item; a `REPLACE` carries the
replacement into `task`.

**Scope is free text.** A path, a description, a section, a line range, several
files, or the editor selection. The skill resolves it and restates it in one
line, and asks when it is genuinely ambiguous. All the notes at once is accepted
but answered with a per-file plan.

**Verification first, approval by number.** Both skills report numbered findings
(actions `KEEP DROP REPLACE UPDATE TASKIFY ADD MOVE MERGE SPLIT DUP ASK`) and wait.
`ADD` (a new entry in an existing note, no task) was added after runs labelled
that one decision `ADD`, `MERGE` or `MOVE`; `MERGE` then read as "already
there" and `MOVE` said nothing, since `/route` moves every item.
The user answers in chat ("apply 3, 7, 9–12; discuss 4"), so the conversation is
the apply mechanism. `ASK` is a first-class outcome. This is behavioural, not a
tool restriction: the skills must be able to apply the picked findings in the
same conversation.

**One fixed layout for findings: a block per item.** A bold header
(`**N · ACTION · name**`), then the destination and the reasoning in a paragraph
right under it. The contract in `lenses.md` used to be a loose code-block sketch,
and `/route` asked for "one folded line per item", so every run improvised: 15
`/route` reports between 20 November and 8 December 2026 used five layouts. The
worst was a summary table followed by a separate list of details, which made the
user read each item twice and scroll between the two halves to decide it. A code
fence around the list was the other recurring choice, and it stops bold, `code`
and links from rendering. A fixed layout also means the user's attention goes to
the findings, not to learning a new format each time. Triage items keep their
`triage.md` numbers: the user picks items by those numbers, and a batch that
was renumbered from 1 gave every item two numbers and caused mix-ups in replies.

**The report is pre-approved; applying never is.** Each skill's `allowed-tools`
frontmatter names the reading tools: Read, Grep, Glob, web search and fetch,
single read-only shell commands, `paperlib info`. Claude Code grants these only
for the turn that invokes the skill, and the grant clears at the next user
message. So the report runs unattended in normal permission mode, and the
"apply 3, 7" reply, being a new turn, asks for every edit and deletion. This
replaced switching modes by hand: auto mode for the report, then back to manual
for the apply step. Forgetting to switch back let edits to the plans run
unattended, and cycling with Shift+Tab to reach a mode was a chore. The list
came from the tool calls in 65 real report turns: reads outside the vault (the
triage inbox, the notes vault, other repositories), many web fetch domains, and
`grep | head` pipelines. Writes, `rm`, `curl`, `awk`, `python3` and `find` are
left out on purpose (`find` is in Claude Code's built-in read-only set anyway).
`lenses.md` steers the report towards those tools, since a shell loop the grant
doesn't cover stops the run on a prompt. Loops stay out because a rule matching
`while *` would approve whatever the loop body does; the read-only commands a loop
is usually made of (`cd`, `test`, `read`, `stat`, …) are granted one by one. The
list also holds `Agent(web-fetch)`, which fetches pages where the session has no
WebFetch tool. Grep and Glob stay on the list but most sessions lack them: the
native macOS and Linux builds of Claude Code replace both with `grep` and `find`
inside Bash, whatever the permissions say. `lenses.md` used to ask for them, and a
report wasted seven calls on it. `--tools default,Grep,Glob` does not bring them
back: it gives a session holding only those two. `awk` stays out since it can write
files and run commands. In one logged session the two prompts that interrupted a
discussion appeared to be a loop and a path with a backslash-escaped space; a rule for the
command does not help with the second, so `lenses.md` asks for quoted paths.

**A hook answers what rules cannot.** Both skills declare a `PermissionRequest` hook,
`skills/_shared/allow_reads.py`, which approves a Bash command only when it can prove
that every part of it reads. Rules can't reach a path with an escaped space or a loop,
and the grant ends at the next message; a skill's hook lasts for the rest of the
session. `PermissionRequest` rather than `PreToolUse`, because it runs only when a
prompt is about to appear: each logged line is a prompt saved or shown, which is
how we will know whether it earns its place (`allow_reads.py --report`). Replaying
1,990 past commands approved 1,318 of them; `curl`, `rm` and redirects stay with the
user. It is written to refuse what it doesn't understand. Four choices carry that: its own
parser, since the shell's quoting is where a command hides; zsh's own traps refused
(glob qualifiers, `path=`, numbers as arithmetic); options that write or run
something checked per command; and commands naming a place secrets are kept never
approved, since the report reads untrusted captures. Edits, writes and `rm` always
ask. The rules above stay: the plain forms are still the ones to write.

The shell rule is repeated at the top of each `SKILL.md` because `lenses.md` arrives
too late: the model batches its first commands with the Read of that file. Two
`/route triage` runs opened with the same `grep | while IFS= read` loop, checking
which items were already filed. Such a loop cannot be whitelisted narrowly, since
Claude Code refuses to analyse a command that assigns `IFS` ("cannot model
statically"). `/route` therefore spells out the two plain reads that answer the same
question, and gives the heading level, which it used to state wrongly (`## N`).

**A findings ceiling of about fifteen.** Long lists get rubber-stamped, and the
corrections that matter most — facts the model cannot know, such as that a book
was already read — are exactly what rubber-stamping loses. Past the ceiling
`/audit` reports counts per lens and proposes one lens at a time. This is the
normal case on a file never reviewed before. The ceiling is for `/audit` only: `/route`
gives one block per item, and the user chose how many.

**`/route` works in batches of 15.** Six sessions of 1 to 13 items cost about $0.77
plus $0.20 per item at API prices (linear fit, R² 0.98), so a small batch pays mostly for
the session: $1.03 an item at 1, $0.27 at 13, and only a cent or two less beyond. What
limits a batch is the one-hour prompt cache: replying later rewrites the whole
context, about 330k tokens at 15 items. Reading is the other half of the cost: plan files were
26–57% of what the sessions read, hence "Read narrowly" in `/route`.

**Duplicates in `/route` default to judgement.** An incoming item that adds
something is `MERGE`d into the existing task; one that adds nothing is a `DUP`.
`ask` in the invocation surfaces every duplicate instead.

**Guarding against over-restriction.** Rules written long ago cause refusals of
reasonable requests. So: defaults with named escape hatches, not absolutes; each
rule names the bad output it prevents; disagreement with a charter is licensed
explicitly ("the charter says X, but here it gives a bad result because Y"); and
a misfire is fixed by changing the rule that caused it, not by adding one on top.
Target size is about 60 lines per skill.

**Shipped with the config, linked into each vault.** The skills are part of this
repository and `ps/skills-sync` symlinks every top-level folder of `skills/` into
`<vault>/.claude/skills/` on every vault open. A link makes updating the config
the whole update, and Claude Code finds the skills however it is started — the
Emacs panel, VS Code, a terminal — because it runs with the vault as its working
directory and follows the links. The links are listed in a `.gitignore` the
module owns inside that folder, so the vault's git history and auto-sync never
record machine-specific paths. The same model as the paper library's engine.

## Rejected

- **Names.** `/plan` collides with Claude Code's plan mode; `/inbox` names the
  source, and `/route` also takes pasted text; `/review` is a built-in command;
  `/cleanup` and `/stale` are the `vet` lens.
- **More skills.** A `/shape` skill is the `task` lens; a separate apply skill is
  the chat; a gap-filling skill for a one-off migration is a prompt; a weekly
  review skill has nothing to read while completion is recorded by deleting the
  task rather than marking it `DONE`.
- **Copies written into the vault.** They go stale as the config moves on and
  become a second source the moment anyone edits one in the vault.
- **A Claude Code plugin, or a `--plugin-dir` flag when Emacs starts the CLI.**
  The skills depend on what Emacs generates (the conventions, the file index, the
  capture inbox path), so they are of little use without it. A launch flag would
  also leave sessions started outside Emacs without them and namespace the names
  (`/agentic-org-planner:route`).
- **Linking the whole `.claude/skills/` folder.** A vault may hold skills of its
  own; per-skill links leave room for them.

## Constraints and traps

- **Paths inside skills are relative to the skill's folder** (`../_shared/`), not
  to the vault. `_shared` is linked too, so the path resolves whether it is taken
  lexically or through the link — and would also work from a plugin cache.
- **A real folder in the vault is never replaced.** It is the user's own skill
  and shadows the shipped one. That is also why moving a vault from hand-copied
  skills to the links needs the old folders removed by hand once. If the vault is
  a git repository that tracked those files, staging their deletion file by file
  (as editors do) fails with "pathspec … is beyond a symbolic link", because the
  path now runs through a link. `git rm -r --cached <folder>` or `git add -A`
  (what git sync runs) stages it.
- **Skills read machine facts from the generated context**, never from a path
  written into the skill: the file index and the capture inbox location both come
  from `.claude/generated-context.md`.

## Not built yet

- Running the skills in a cloud session, where neither Emacs nor the links exist.
- Tuning the findings ceiling and the duplicate default after more real use.
- Tag assignment: neither skill assigns tags.
