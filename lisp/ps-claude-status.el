;;; ps-claude-status.el --- Model, cache and context of a Claude Code session -*- lexical-binding: t; -*-

;;; Commentary:
;; The panel's mode line shows the model and its effort level, how long Claude's
;; prompt cache stays warm, how many tokens are in the context, and a warning
;; when Claude may act unasked.  `ps-claude.el' calls in from three
;; places: `ps/claude-status-setup' once, `ps/claude-status-attach' for each
;; session buffer, `ps/claude-status-string' from the mode line.
;;
;; Claude reports, Emacs counts down.  Claude Code runs its `statusLine'
;; command at the start, after every reply, after /compact, when the cache
;; expires and as soon as the model or the effort changes, with a JSON
;; description of the session on stdin: `prompt_cache.expires_at' is
;; Claude's own answer, so the one-hour and five-minute lifetimes (plan usage
;; and usage credits) need no rule here.  The command, in
;; `agent/claude-status-settings.json', only saves that JSON to the file named
;; by PS_CLAUDE_STATUS_FILE, through a rename so that a half-written file is
;; never read.  It prints nothing, for which Claude still keeps one blank row
;; above its footer, whatever the exit status.
;;
;; The settings go in as `--settings FILE', not as inline JSON: the package
;; splits the command line with `split-string-shell-command', which mangles
;; the quotes and semicolons in it.  The flag overrides only the keys the file
;; names, so hooks in the user's settings keep firing and no other Claude
;; session is affected.
;;
;; PS_CLAUDE_STATUS_FILE is set from `eat-mode-hook', before the package makes
;; `process-environment' buffer-local by prepending to the value it finds.
;; Each session has its own file, so two vaults, or two Emacsen, never mix.
;;
;; The report is deleted by the poll that finds the buffer dead, not from
;; `kill-buffer-hook': stopping a session makes the package kill its buffer
;; with that hook bound to nil.
;;
;; One plain timer polls, only while a session buffer lives.  It is not a file
;; watch (see `ps-file-notify.el'), and it only marks the mode line for update
;; when the text changed: nothing is added to eat's output path, and a forced
;; redisplay there is what breaks the panel (design/ai/claude-code-panel.md).
;;
;; The permission mode is not in the report, so the same poll reads it off
;; Claude's footer, whose row is always drawn except under a dialog, when the
;; last mode seen stands.  Only the last rows of the screen are looked at, and
;; the row must start with the footer's symbol: a reply that mentions "auto
;; mode on" is not one.  Manual and plan show nothing, so a wording change in
;; Claude Code costs the warning and never raises a false one.

;;; Code:

(defvar claude-code-ide-cli-extra-flags)
(defvar eat-terminal)
(declare-function eat-term-display-beginning "eat")
(declare-function eat-term-end "eat")

(defcustom ps/claude-status-enable t
  "Whether the Claude Code panel shows its session's status.
That is the model and effort, cache time, context size and the mode warning.
Takes effect when a session starts."
  :type 'boolean
  :group 'ps)

(defcustom ps/claude-status-show-model t
  "Whether to show the model and its effort level."
  :type 'boolean
  :group 'ps)

(defcustom ps/claude-status-warn-minutes 10
  "Minutes of cache left from which the countdown is shown as a warning."
  :type 'integer
  :group 'ps)

(defcustom ps/claude-status-notify-expiry t
  "Whether to say in the echo area that a session's cache has expired."
  :type 'boolean
  :group 'ps)

(defcustom ps/claude-status-poll-interval 2
  "Seconds between two looks at what Claude reported.
Read when the first session starts."
  :type 'number
  :group 'ps)

(defcustom ps/claude-status-warn-mode t
  "Whether to warn when Claude may act without asking first.
That is every permission mode but manual and plan."
  :type 'boolean
  :group 'ps)

(defvar ps/claude-status-settings-file
  (expand-file-name "agent/claude-status-settings.json" user-emacs-directory)
  "The settings file handed to `claude', holding the status line command.")

(defvar-local ps/claude-status--file nil
  "File this session's Claude reports to, or nil.")

(defvar-local ps/claude-status--stamp nil
  "Inode and modification time of the report last read.")

(defvar-local ps/claude-status--data nil
  "The last report, as returned by `ps/claude-status--parse'.")

(defvar-local ps/claude-status--mode nil
  "The permission mode last seen in Claude's footer, as it words it, or nil.")

(defvar-local ps/claude-status--string ""
  "What the mode line shows.")

(defvar-local ps/claude-status--notified nil
  "The expiry time already announced.")

(defvar ps/claude-status--sessions nil
  "Alist of watched session buffers and the directories of their reports.")

(defvar ps/claude-status--timer nil
  "The poll timer, or nil when no session is watched.")

;;; Pure core

(defun ps/claude-status--parse (json)
  "Return what JSON, the status line input, says about the session.
A plist (:model NAME :effort LEVEL :expires SECONDS :tokens N).  A value Claude did not report is nil.  Return nil when JSON is malformed."
  (condition-case nil
      (let* ((data (json-parse-string json :object-type 'plist
                                      :null-object nil :false-object nil))
             (expires (plist-get (plist-get data :prompt_cache) :expires_at))
             (usage (plist-get (plist-get data :context_window) :current_usage))
             (model (plist-get (plist-get data :model) :display_name))
             (effort (plist-get (plist-get data :effort) :level))
             (tokens (apply #'+ (mapcar (lambda (key)
                                          (let ((n (plist-get usage key)))
                                            (if (numberp n) n 0)))
                                        '(:input_tokens
                                          :cache_creation_input_tokens
                                          :cache_read_input_tokens)))))
        (list :model (and (stringp model) model)
              :effort (and (stringp effort) effort)
              :expires (and (numberp expires) expires)
              :tokens (and (> tokens 0) tokens)))
    (error nil)))

(defun ps/claude-status--format-tokens (n)
  "Return N tokens as short text: 950, 138k, 1.2M."
  (cond ((< n 1000) (number-to-string n))
        ((< n 999500) (format "%dk" (round n 1000)))
        (t (format "%.1fM" (/ n 1e6)))))

(defun ps/claude-status--cache-text (expires now)
  "Return the cache part for a cache that EXPIRES, seen at NOW (seconds)."
  (let* ((left (- expires now))
         (minutes (ceiling left 60)))
    (cond ((<= left 0) (propertize "cache expired" 'face 'error))
          ((<= minutes ps/claude-status-warn-minutes)
           (propertize (format "cache %d min" minutes) 'face 'warning))
          (t (format "cache %d min" minutes)))))

(defconst ps/claude-status--mode-re
  (concat "^[ \t]*[⏸⏵][^[:alnum:]\n]*"
          (regexp-opt '("manual mode" "plan mode" "accept edits" "auto mode"
                        "bypass permissions" "don't ask")
                      t)
          " on\\_>")
  "Matches the permission mode in Claude's footer row, capturing it.")

(defconst ps/claude-status--mode-rows 5
  "How many of the screen's last rows may hold the footer.")

(defun ps/claude-status--parse-mode (screen)
  "Return the permission mode shown in the last rows of SCREEN, or nil."
  (let ((rows (last (split-string (string-trim-right screen) "\n")
                    ps/claude-status--mode-rows))
        mode)
    (dolist (row rows mode)
      (when (string-match ps/claude-status--mode-re row)
        (setq mode (match-string-no-properties 1 row))))))

(defun ps/claude-status--mode-text (mode)
  "Return the warning for permission MODE, or nil when it needs none."
  (and ps/claude-status-warn-mode
       mode
       (not (member mode '("manual mode" "plan mode")))
       (propertize mode 'face 'error)))

(defun ps/claude-status--model-text (data)
  "Return the model and effort part for DATA, or nil.
A model without effort levels is shown alone."
  (when-let* ((_ ps/claude-status-show-model)
              (model (plist-get data :model)))
    (string-join (delq nil (list model (plist-get data :effort))) " ")))

(defun ps/claude-status--render (data now &optional mode)
  "Return the mode-line text for DATA at NOW (seconds) in permission MODE."
  (let ((expires (plist-get data :expires))
        (tokens (plist-get data :tokens)))
    (string-join
     (delq nil
           (list (ps/claude-status--mode-text mode)
                 (ps/claude-status--model-text data)
                 (and expires (ps/claude-status--cache-text expires now))
                 (and tokens (concat (ps/claude-status--format-tokens tokens)
                                     " tokens"))))
     " · ")))

(defun ps/claude-status--expiry-message (data)
  "Return the message saying that the cache described by DATA expired."
  (let ((tokens (plist-get data :tokens)))
    (if tokens
        (format "Claude Code: cache expired; the next message re-reads %s tokens"
                (ps/claude-status--format-tokens tokens))
      "Claude Code: cache expired")))

;;; Polling

(defun ps/claude-status--read ()
  "Take in a new report for the current session buffer, if there is one."
  (let* ((file ps/claude-status--file)
         (attributes (file-attributes file))
         (stamp (and attributes
                     (list (file-attribute-inode-number attributes)
                           (file-attribute-modification-time attributes)))))
    (when (and stamp (not (equal stamp ps/claude-status--stamp)))
      (let ((data (ps/claude-status--parse
                   (with-temp-buffer
                     (insert-file-contents file)
                     (buffer-string)))))
        (setq ps/claude-status--stamp stamp)
        (when data (setq ps/claude-status--data data))))))

(defun ps/claude-status--screen ()
  "Return the text on the current session buffer's terminal screen, or nil."
  (when (bound-and-true-p eat-terminal)
    (buffer-substring-no-properties (eat-term-display-beginning eat-terminal)
                                    (eat-term-end eat-terminal))))

(defun ps/claude-status--read-mode ()
  "Take in the current session's permission mode, if its footer is showing."
  (when-let* ((screen (ps/claude-status--screen))
              (mode (ps/claude-status--parse-mode screen)))
    (setq ps/claude-status--mode mode)))

(defun ps/claude-status--maybe-notify (now)
  "Announce, once, that the current session's cache expired before NOW.
Waits while the minibuffer is in use: the message would cover it."
  (let ((expires (plist-get ps/claude-status--data :expires)))
    (when (and ps/claude-status-notify-expiry
               expires
               (<= expires now)
               (not (eql expires ps/claude-status--notified))
               (not (active-minibuffer-window)))
      (setq ps/claude-status--notified expires)
      (message "%s" (ps/claude-status--expiry-message ps/claude-status--data)))))

(defun ps/claude-status--refresh (now)
  "Bring the current session buffer's status up to date at NOW (seconds)."
  (ps/claude-status--read)
  (ps/claude-status--read-mode)
  (let ((text (ps/claude-status--render ps/claude-status--data now
                                        ps/claude-status--mode)))
    (unless (equal-including-properties text ps/claude-status--string)
      (setq ps/claude-status--string text)
      (force-mode-line-update)))
  (ps/claude-status--maybe-notify now))

(defun ps/claude-status--stop-timer ()
  "Stop polling."
  (when (timerp ps/claude-status--timer)
    (cancel-timer ps/claude-status--timer))
  (setq ps/claude-status--timer nil))

(defun ps/claude-status--poll ()
  "Refresh every watched session, forget the closed ones, stop after the last."
  (dolist (buffer (mapcar #'car ps/claude-status--sessions))
    (if (buffer-live-p buffer)
        (with-demoted-errors "Claude status: %S"
          (with-current-buffer buffer
            (ps/claude-status--refresh (float-time))))
      (ps/claude-status--detach buffer)))
  (unless ps/claude-status--sessions (ps/claude-status--stop-timer)))

;;; Sessions

(defun ps/claude-status--detach (buffer)
  "Stop watching session BUFFER, live or not, and delete its report."
  (when-let* ((dir (alist-get buffer ps/claude-status--sessions)))
    (ignore-errors (delete-directory dir t))
    (setq ps/claude-status--sessions
          (assq-delete-all buffer ps/claude-status--sessions))))

(defun ps/claude-status--detach-all ()
  "Delete every session's report, as Emacs exits."
  (mapc #'ps/claude-status--detach
        (mapcar #'car ps/claude-status--sessions)))

(defun ps/claude-status-attach ()
  "Watch the current session buffer, whose process has not started yet."
  (when ps/claude-status-enable
    (ps/claude-status--detach (current-buffer))
    ;; A directory of its own, readable only by the user: the command needs
    ;; room for its temporary file beside the report.
    (let ((dir (make-temp-file "ps-claude-status-" t)))
      (push (cons (current-buffer) dir) ps/claude-status--sessions)
      (setq ps/claude-status--file (expand-file-name "status.json" dir)))
    (setq-local process-environment
                (cons (concat "PS_CLAUDE_STATUS_FILE=" ps/claude-status--file)
                      process-environment))
    (unless ps/claude-status--timer
      (setq ps/claude-status--timer
            (run-at-time ps/claude-status-poll-interval
                         ps/claude-status-poll-interval
                         #'ps/claude-status--poll)))))

(defun ps/claude-status-string ()
  "Return the current session buffer's status, for its mode line."
  ps/claude-status--string)

(defun ps/claude-status--command-advice (orig-fn &rest args)
  "Call ORIG-FN with ARGS, adding the flag that makes Claude report."
  (let ((claude-code-ide-cli-extra-flags
         (if (and ps/claude-status-enable
                  (file-readable-p ps/claude-status-settings-file))
             (string-join
              (list (or claude-code-ide-cli-extra-flags "")
                    "--settings"
                    (shell-quote-argument ps/claude-status-settings-file))
              " ")
           claude-code-ide-cli-extra-flags)))
    (apply orig-fn args)))

(defun ps/claude-status-setup ()
  "Make new Claude Code sessions report their status.  Idempotent."
  (advice-add 'claude-code-ide--build-claude-command
              :around #'ps/claude-status--command-advice)
  (add-hook 'kill-emacs-hook #'ps/claude-status--detach-all))

(provide 'ps-claude-status)
;;; ps-claude-status.el ends here
