# Claude Code panel

Claude Code running in a side panel inside Emacs, pointed at the vault rather
than at a code repository, and made to behave like a stable part of the window
layout.

**Status:** built
**Code:** `lisp/ps-claude.el`, `lisp/ps-claude-status.el`, over `claude-code-ide.el` with its `eat` terminal
backend; settings blocks `** Claude Code (ps-claude.el)` and
`** Claude Code status (ps-claude-status.el)`; package setup in
`config.org` → `** Claude Code IDE (claude-code-ide.el)`. User docs:
`docs/AI-integration.org`. What the assistant is told about the notes is in
[agent-context.md](agent-context.md); why this replaced an in-Emacs LLM client
is in [in-emacs-llm.md](in-emacs-llm.md).

The Commentary of `ps-claude.el` records each fix in detail, numbered 1 to 17.
This note keeps the reasons that span modules and the lessons that are not
visible in the code.

## Problem

`claude-code-ide.el` assumes it is helping with a code project, and its `eat`
terminal assumes a text grid where every character is one cell wide. Here the
assistant helps with Org planning files, and the panel has to:

- work on the vault, not on whatever repository the current buffer is in;
- see the editor's selection;
- pick up files it edits without "Reread from disk?" questions;
- redraw correctly as it is resized, which it did not.

## Decisions

**The panel is a side window**, docked on the right when the frame is wider
than tall and at the bottom otherwise, decided afresh each time it opens. It is
deliberately *not* subject to the rule that planning views take over the
selected window ([windows.md](../files-and-windows/windows.md)): like the file
tree, its value is staying in one predictable place while you work elsewhere.

**Its working directory is the vault** (`my-org-base-directory`), not the
project root of the current buffer, which for any buffer in this repository
would be the configuration's own source tree. The selection lookup is advised
to use the same key, or the session (stored under the vault) and the lookup
(keyed by the git root) never meet and the selection never arrives.

**The selection reaches Claude reliably.** Three defects stood in the way:

- the package sent 1-based positions over what is VS Code's protocol, so every
  range was one line off;
- nothing was sent when a session connected;
- the CLI clears what it holds after every prompt, while the package only sent
  on change.

So `ps/claude--current-selection` sends 0-based positions, and the selection is
re-asserted when a session connects and whenever the panel becomes the selected
window, the last moment before a prompt is typed. A region is easy to lose on
the way to the panel, so the last non-empty region of a file is remembered until
a command runs there with no region.

The file reported is the one you were last in, vault or not. Tracking only vault
files left the last of them reported, and re-asserted after every prompt, while
you worked in the info-triage queue, which lives outside the vault. The package
never reports such files and its sender finds the session by the current
buffer's project, so those sends go to the vault's session explicitly. The
module that owns a file can override what is reported for it through
`ps/claude-report-file-functions`, rather than `ps-claude.el` knowing about it:
another file in its place, or `:none` for no file at all. The whole info-triage
inbox answers `:none`: items and captures are opened to read while the
conversation is about something else, and each had to be deleted from the prompt.
Reporting only the vault's Org files was the alternative, but it would also lose
notes and papers one does ask about. For the queue, reporting `triage.md` or the
item under the cursor in its place was tried and was noise: the badge stayed while
nothing was selected, and a bare `/route` acted on that one item. "No file" is sent as an empty path rather than
as silence, because the CLI shows no badge and attaches nothing for an empty
path, so it clears the last file shown.

**Files Claude writes are re-read quietly.** When Claude visits a file it just
wrote before auto-revert has caught up, `find-file-noselect` would ask "Reread
from disk?". The panel's entry points revert a stale, *unmodified* buffer first,
and `revert-without-query` in `config.org` covers every other path. A buffer
with unsaved edits still asks, so a real conflict is never silently lost; see
[data-safety.md](../foundations/data-safety.md).

**One terminal row is one screen line.** Session buffers never soft-wrap
(`ps/claude--no-soft-wrap`). Several glyphs Claude uses on nearly every line
(⏺ ⎿ ⏵ ⧉ ⚠) are drawn 14 pixels wide in an 8-pixel cell while `char-width`
reports 1, and a full row has about 2 pixels of slack. So a row overruns the
window and spills a character onto a second screen line. Clipping a few pixels
of one glyph is the right trade against the layout of the whole pane.

**Claude's wide glyphs are drawn as one-cell glyphs from Menlo.** Clipping still cut
the last letter off every row with a bullet, and the text beside a blinking bullet
jumped 6 pixels, because the blink alternates a 14-pixel glyph with an 8-pixel
space. On macOS Claude always uses ⏺ and no setting changes it, so only the drawing
changes: a display table in session buffers shows ⏺ as Menlo's ●, which is one cell
wide and about the size of the old dot, and treats the other common glyphs the same
way (`ps/claude-cell-glyphs`). Menlo ships with every Mac. The buffer text stays as
Claude wrote it, and a glyph Claude stops using leaves an entry that does nothing.
⧉ and ⏸ are not in Menlo and stay wide, as do emoji sequences such as ⚠️; the no-wrap rule
is the guard for those.

**The window is anchored directly.** eat positions a window with `recenter`
and an argument counted in *buffer* lines, while `recenter` counts *screen*
lines; the two agree only while nothing wraps, and the package's own position
keeper has the same defect. `ps/claude--synchronize-scroll` sets the window
start to eat's display beginning, the position that arithmetic was aiming for.
It is installed both from `eat-mode-hook` and as an override of the package's
position keeper, so load order does not matter.

**A resize tells the process its new size.** The package's workaround for an
upstream reflow glitch (claude-code#1422) suppresses the size update for
height-only changes after eat has already resized its own model, so the
`claude` process kept drawing for the old size. A plain timer re-syncs the
process from `eat-term-size` once a resize settles, and repaints at once.
During a divider drag, reflows are throttled.

**A resize Claude never heard about ends in a repaint.** Claude runs on the
alternate screen (`CLAUDE_CODE_NO_FLICKER`) and repaints only the cells it
believes changed. A popup that briefly shrinks the panel (which-key, recorded
live: 54 rows to 40 and back in 26 ms) makes eat cut its grid, dropping the
bottom rows, while the size Claude is told ends where it started, so no
SIGWINCH goes out and those rows stay blank for good. eat's grid resizes and
the last size told to the process are both noted; a resync that ends with the
grid resized and the told size unchanged sends C-l, Claude's redraw key. Not on
the normal screen, where C-l would clear the scrollback.

**Quitting does not ask about the session.** The terminal, the MCP listener and
every accepted MCP connection all have query-on-exit flags; they are cleared
just before exit (`ps/claude-no-exit-prompt`).

**Cmd-V pastes into the session.** eat's keymaps rebind `C-y` to `eat-yank` but
not `s-v`, which fell through to plain `yank` and was overwritten by eat's
redraw at once; `s-v` is now `eat-yank` too.

**Escape is one key press.** Nothing bound the `escape` function key in the
panel, so Emacs turned it into ESC, the Meta prefix, and waited; the second
press sent `ESC ESC`, which Claude reads as a double Escape, a different command.
A minor mode enabled only in session buffers (`ps/claude-session-keys-mode`)
binds the function key to send one ESC. It is not put in eat's keymaps, which
every eat shell shares.

**Model, cache time and context size come from Claude, and Emacs counts down.**
Claude Code hands its `statusLine` command the model and effort level, the cache's
expiry time and the token counts of the last request; the command saves them
to a file per session, which the
panel's mode line reads. It is the documented interface, and it knows whether
the cache lasts an hour (plan usage) or five minutes (usage credits). The command
is passed with `--settings` to the panel's sessions only. The price is one blank
row above Claude's footer, which an empty status line keeps.

**Sessions start in manual mode, and any other mode that acts unasked is
shown.** Since 2.1.284 Claude Code starts in auto mode when no setting names
another. A turn that only reads looks the same in both, so a session in auto
passed for manual for 28 minutes, until edits to the notes went through without a
prompt. `ps/claude-permission-mode` passes `--permission-mode`, which leaves
Shift+Tab working. The mode line adds a warning, read from Claude's footer by the
status poll: the footer is always drawn, in a narrow panel and while typing too,
and under a dialog the last mode stands. It is screen text and may be reworded;
then the warning is lost and the footer itself still says it. The mode
stays in the footer as well: no setting was found that hides it.

**Every MCP request gets an answer.** The package's tools server drops a request
it cannot serve, because the error it signals is never defined and so escapes its
handler. Claude Code's opening version probe is such a request, so every session
start logged an error and reached the Emacs tools five seconds late. The error is
now defined and sent back under the request's own id, which Claude takes as "an
older server" at once. Upstream still has the defect as of November 2026.

**Tall glyphs are handled globally.** Claude's spinner, bullets and emoji used
to raise the line height and make the text below them jump. That is fixed by
`face-font-rescale-alist`, not per buffer, since `line-height` can raise a line
but never cap it.

## Lessons

**There is no safety valve inside Emacs.** A separate, intermittent freeze: the
main thread spinning at full CPU inside one `eat--process-output-queue` call over
a desynchronised terminal, while the `claude` process itself sat idle. Once a
call never returns, `with-timeout`, quit and watchdog timers cannot run either,
so the only fix is preventing the desynchronised state, not interrupting the
loop. It was not pinned to a trigger before the diagnostic logging was removed;
it looked worse after sleep and wake. What remains is
`ps/claude--eat-output-guard`, which swallows a transient `args-out-of-range`
from eat and schedules a resync.

**Record the stream before guessing.** The lost-rows bug left no trace in
its end state: eat's parser was idle and nothing was queued. Logging every
output chunk, input, eat resize and process size, then replaying the log
through eat in batch and through xterm's headless emulator, reproduced the
broken screen exactly and pointed at the untold resize, not at eat's
emulation. A live check needs a popup in a *side window showing another
buffer*: a split showing the session buffer itself takes a different path
(eat sizes to the smallest window and tells the process) and never fails.

**Keep forced work out of the hot output path.** A forced `eat-term-resize` or
redisplay while output is flowing brings back the "content fills only the top
half" rendering bug, so any guard there must be tightly gated. From timers, use
`force-window-update`, never a forced redisplay
([macos.md](../platform/macos.md)).

## Rejected

- **Choosing a font with narrower glyphs.** Eleven fonts were measured; none
  supplies one-cell forms of all these characters, and macOS fallback picks the
  wide font whichever family is asked for. It is not Claude's error either: it
  pads a row to the width it was told. (Drawing them as *other* characters is what
  worked.)
- **A fontset entry for the wide glyphs.** It is global, so Org buffers would
  change too, and it needs a font that has ⏺ in one cell, which no Mac ships.
- **Rewriting the glyphs in Claude's output.** It would change the text that is
  copied and searched, and it sits in the hot output path.
- **Clipping lines only while the divider is dragged.** It was the same idea as
  the no-wrap rule, applied for two seconds at a time.
- **Recomputing the terminal size from `window-body-width` and
  `-height`.** That could differ from eat's own by a row or column and never
  converge, which is why a stuck pane sometimes needed several manual resizes.
- **Gating the reflow throttle on `track-mouse`.** Emacs's drag bookkeeping can
  leave it reporting a drag forever.

- **Reading cache and context from Claude's transcript** (found through
  `~/.claude/sessions/<pid>.json`). It holds the same numbers and needs no blank
  row, but neither file's format is documented.
- **A fixed one-hour cache timer from the end of the last turn**, as carrel does.
  Wrong once the plan's limit is reached and the cache drops to five minutes.
- **Other sources for the permission mode.** The `statusLine` JSON does not hold
  it, although a mode change re-runs the command. Hooks get it, but only when
  something runs, not on Shift+Tab. The transcript lags and is undocumented.
- **`disableAutoMode`, or `ask` rules for Edit and Write, in the vault.** The first
  removes auto mode where it is sometimes wanted; the second makes accept edits
  useless and misses shell writes.
- **Deleting the report from `kill-buffer-hook`.** Stopping a session makes the
  package kill the buffer with that hook bound to nil; the poll sweeps instead.

## Not built yet

- Once claude-code#1422 is fixed upstream, the package's reflow suppression can
  be turned off (`claude-code-ide-prevent-reflow-glitch` nil); the resync here
  is harmless either way.
- A scroll indicator for the panel needs Claude Code to report its scroll
  position; see [scroll-indicator.md](../interface/scroll-indicator.md).
