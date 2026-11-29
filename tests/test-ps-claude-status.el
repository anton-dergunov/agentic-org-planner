;;; test-ps-claude-status.el --- ERT tests for ps-claude-status -*- lexical-binding: t; -*-

(require 'ert)
(require 'cl-lib)
(add-to-list 'load-path "lisp")
(require 'ps-claude-status)

(defvar claude-code-ide-cli-extra-flags)

(defconst ps/claude-status-test--json
  "{\"prompt_cache\":{\"warm\":true,\"ttl\":\"1h\",\"expires_at\":%s},\"context_window\":{\"current_usage\":{\"input_tokens\":2,\"output_tokens\":4205,\"cache_creation_input_tokens\":7692,\"cache_read_input_tokens\":130303}}}"
  "A report as Claude Code 2.1.332 writes it, with a hole for the expiry time.")

(defmacro ps/claude-status-test--with-session (&rest body)
  "Run BODY in a watched buffer that cleans up after itself."
  (declare (indent 0))
  `(let ((ps/claude-status--timer nil)
         (ps/claude-status--sessions nil)
         (ps/claude-status-enable t))
     (with-temp-buffer
       (unwind-protect
           (progn (ps/claude-status-attach) ,@body)
         (ps/claude-status--detach-all)
         (ps/claude-status--stop-timer)))))

(defun ps/claude-status-test--report (expires)
  "Write a report whose cache EXPIRES, the way the command does: by rename."
  (let ((file ps/claude-status--file))
    (with-temp-file (concat file ".tmp")
      (insert (format ps/claude-status-test--json expires)))
    (rename-file (concat file ".tmp") file t)))

;;; Parsing

(ert-deftest ps/claude-status-test-parse ()
  "Context is everything sent to the model; output is not counted."
  (should (equal (ps/claude-status--parse
                  (format ps/claude-status-test--json 1795986538))
                 '(:model nil :effort nil :expires 1795986538 :tokens 137997))))

(ert-deftest ps/claude-status-test-parse-model ()
  "The model and effort are known before the first reply."
  (should (equal (ps/claude-status--parse
                  "{\"model\":{\"id\":\"claude-opus-5-5\",\"display_name\":\"Opus 5.5\"},\"effort\":{\"level\":\"high\"}}")
                 '(:model "Opus 5.5" :effort "high" :expires nil :tokens nil)))
  (should (equal (ps/claude-status--parse
                  "{\"model\":{\"display_name\":null},\"effort\":{\"level\":3}}")
                 '(:model nil :effort nil :expires nil :tokens nil))))

(ert-deftest ps/claude-status-test-parse-not-reported ()
  "Before the first reply, and after /clear, nothing is known."
  (should (equal (ps/claude-status--parse
                  "{\"prompt_cache\":null,\"context_window\":{\"total_input_tokens\":0,\"current_usage\":null}}")
                 '(:model nil :effort nil :expires nil :tokens nil)))
  (should (equal (ps/claude-status--parse "{}")
                 '(:model nil :effort nil :expires nil :tokens nil))))

(ert-deftest ps/claude-status-test-parse-compacted ()
  "After /compact the cache is known and the context is not."
  (should (equal (ps/claude-status--parse
                  "{\"prompt_cache\":{\"expires_at\":5},\"context_window\":{\"current_usage\":null}}")
                 '(:model nil :effort nil :expires 5 :tokens nil))))

(ert-deftest ps/claude-status-test-parse-malformed ()
  "Anything unreadable is nil, never an error."
  (dolist (json '("" "{" "nonsense" "[1]" "3"
                  "{\"prompt_cache\":7}"))
    (should-not (plist-get (ps/claude-status--parse json) :expires))))

;;; Rendering

(ert-deftest ps/claude-status-test-format-tokens ()
  (should (equal (mapcar #'ps/claude-status--format-tokens
                         '(950 1000 137997 999499 999500 1234567))
                 '("950" "1k" "138k" "999k" "1.0M" "1.2M"))))

(ert-deftest ps/claude-status-test-cache-text ()
  "Minutes round up, and the last ones and the end stand out."
  (let ((ps/claude-status-warn-minutes 10))
    (pcase-dolist (`(,left ,text ,face)
                   '((3600 "cache 60 min" nil)
                     (601 "cache 11 min" nil)
                     (600 "cache 10 min" warning)
                     (1 "cache 1 min" warning)
                     (0 "cache expired" error)
                     (-500 "cache expired" error)))
      (let ((got (ps/claude-status--cache-text (+ 1000 left) 1000)))
        (should (equal got text))
        (should (eq (get-text-property 0 'face got) face))))))

(ert-deftest ps/claude-status-test-render ()
  (should (equal (ps/claude-status--render '(:expires 2800 :tokens 137997) 0)
                 "cache 47 min · 138k tokens"))
  (should (equal (ps/claude-status--render '(:expires 2800 :tokens nil) 0)
                 "cache 47 min"))
  (should (equal (ps/claude-status--render '(:expires nil :tokens 950) 0)
                 "950 tokens"))
  (should (equal (ps/claude-status--render nil 0) "")))

(ert-deftest ps/claude-status-test-render-model ()
  "Model and effort come after the warning and before the cache."
  (let ((ps/claude-status-show-model t) (ps/claude-status-warn-mode t)
        (data '(:model "Opus 5.5" :effort "high" :expires 2800 :tokens 137997)))
    (should (equal (ps/claude-status--render data 0)
                   "Opus 5.5 high · cache 47 min · 138k tokens"))
    (should (equal (ps/claude-status--render data 0 "auto mode")
                   "auto mode · Opus 5.5 high · cache 47 min · 138k tokens"))
    (should (equal (ps/claude-status--render '(:model "Haiku 4.5") 0)
                   "Haiku 4.5"))
    (should (equal (ps/claude-status--render '(:effort "high") 0) ""))
    (let ((ps/claude-status-show-model nil))
      (should (equal (ps/claude-status--render data 0)
                     "cache 47 min · 138k tokens")))))

;;; Permission mode

(defun ps/claude-status-test--screen (footer)
  "Return the end of a screen of Claude Code 2.1.332 with FOOTER."
  (concat "⏺ Done.\n\n"
          (make-string 40 ?─) "\n❯ hello\n" (make-string 40 ?─)
          "\n\n" footer "\n\n"))

(ert-deftest ps/claude-status-test-parse-mode ()
  "The footers as Claude draws them, also cut short by a narrow panel."
  (pcase-dolist (`(,footer ,mode)
                 '(("  ⏸ manual mode on · ? for shortcuts · ← for agents" "manual mode")
                   ("  ⏸ manual mode on" "manual mode")
                   ("  ⏸ plan mode on (shift+tab to cycle) · ← …" "plan mode")
                   ("  ⏵⏵ accept edits on (shift+tab to cycle) ·" "accept edits")
                   ("  ⏵⏵ auto mode on (shift+tab to cycle)" "auto mode")
                   ("  ⏵⏵ don't ask on (shift+tab to cycle)" "don't ask")
                   ("  ⏵⏵ bypass permissions on (shift+tab to cycle)"
                    "bypass permissions")))
    (should (equal (ps/claude-status--parse-mode
                    (ps/claude-status-test--screen footer))
                   mode))))

(ert-deftest ps/claude-status-test-parse-mode-ignores-conversation ()
  "Text about modes is not the footer, nor is a footer quoted further up."
  (should-not (ps/claude-status--parse-mode ""))
  (should-not (ps/claude-status--parse-mode
               (ps/claude-status-test--screen "  Enter to confirm")))
  (should-not (ps/claude-status--parse-mode
               "⏺ You have auto mode on.\n❯ is auto mode on?\n"))
  (should (equal (ps/claude-status--parse-mode
                  (concat "  ⏵⏵ auto mode on (shift+tab to cycle)\n"
                          (ps/claude-status-test--screen "  ⏸ manual mode on")))
                 "manual mode"))
  (should-not (ps/claude-status--parse-mode
               (concat "  ⏵⏵ auto mode on (shift+tab to cycle)\n"
                       (ps/claude-status-test--screen "  Esc to cancel")))))

(ert-deftest ps/claude-status-test-mode-warning ()
  "Only a mode that acts without asking is shown, ahead of the rest."
  (let ((ps/claude-status-warn-mode t))
    (dolist (mode '(nil "manual mode" "plan mode"))
      (should (equal (ps/claude-status--render '(:tokens 950) 0 mode)
                     "950 tokens")))
    (let ((text (ps/claude-status--render '(:tokens 950) 0 "auto mode")))
      (should (equal text "auto mode · 950 tokens"))
      (should (eq (get-text-property 0 'face text) 'error)))
    (should (equal (ps/claude-status--render nil 0 "accept edits")
                   "accept edits")))
  (let ((ps/claude-status-warn-mode nil))
    (should (equal (ps/claude-status--render nil 0 "auto mode") ""))))

(ert-deftest ps/claude-status-test-mode-follows-the-footer ()
  "A mode change shows before any reply; a dialog hides the footer, not it."
  (ps/claude-status-test--with-session
    (let ((ps/claude-status-warn-mode t) footer)
      (cl-letf (((symbol-function 'ps/claude-status--screen)
                 (lambda () (ps/claude-status-test--screen footer))))
        (pcase-dolist (`(,shown ,expected)
                       '(("  ⏸ manual mode on" "")
                         ("  ⏵⏵ auto mode on" "auto mode")
                         ("  Enter to confirm · Esc to cancel" "auto mode")
                         ("  ⏸ manual mode on" "")))
          (setq footer shown)
          (ps/claude-status--refresh 0)
          (should (equal (ps/claude-status-string) expected)))))))

;;; Sessions

(ert-deftest ps/claude-status-test-counts-down-and-picks-up-replies ()
  (ps/claude-status-test--with-session
    (ps/claude-status--refresh 0)
    (should (equal (ps/claude-status-string) ""))
    (ps/claude-status-test--report 3600)
    (ps/claude-status--refresh 0)
    (should (equal (ps/claude-status-string) "cache 60 min · 138k tokens"))
    (ps/claude-status--refresh 1800)
    (should (equal (ps/claude-status-string) "cache 30 min · 138k tokens"))
    (ps/claude-status-test--report 5400)
    (ps/claude-status--refresh 1800)
    (should (equal (ps/claude-status-string) "cache 60 min · 138k tokens"))))

(ert-deftest ps/claude-status-test-keeps-last-report-on-garbage ()
  (ps/claude-status-test--with-session
    (ps/claude-status-test--report 3600)
    (ps/claude-status--refresh 0)
    (let ((file ps/claude-status--file))
      (delete-file file)
      (with-temp-file file (insert "{")))
    (ps/claude-status--refresh 0)
    (should (equal (ps/claude-status-string) "cache 60 min · 138k tokens"))))

(ert-deftest ps/claude-status-test-updates-mode-line-only-on-change ()
  (ps/claude-status-test--with-session
    (ps/claude-status-test--report 3600)
    (let ((updates 0))
      (cl-letf (((symbol-function 'force-mode-line-update)
                 (lambda (&rest _) (cl-incf updates))))
        (ps/claude-status--refresh 0)
        (ps/claude-status--refresh 1)
        (ps/claude-status--refresh 2)
        (should (= updates 1))
        (ps/claude-status--refresh 61)
        (should (= updates 2))))))

(ert-deftest ps/claude-status-test-notifies-once-per-expiry ()
  (ps/claude-status-test--with-session
    (let ((ps/claude-status-notify-expiry t) messages)
      (cl-letf (((symbol-function 'message)
                 (lambda (&rest args) (push (apply #'format args) messages)))
                ((symbol-function 'active-minibuffer-window) #'ignore))
        (ps/claude-status-test--report 3600)
        (ps/claude-status--refresh 3599)
        (should-not messages)
        (ps/claude-status--refresh 3600)
        (ps/claude-status--refresh 3602)
        (should (equal messages
                       '("Claude Code: cache expired; the next message re-reads 138k tokens")))
        (ps/claude-status-test--report 9000)
        (ps/claude-status--refresh 8999)
        (should (= (length messages) 1))
        (ps/claude-status--refresh 9000)
        (should (= (length messages) 2))))))

(ert-deftest ps/claude-status-test-notice-waits-for-the-minibuffer ()
  (ps/claude-status-test--with-session
    (let ((ps/claude-status-notify-expiry t) (busy t) (count 0))
      (cl-letf (((symbol-function 'message) (lambda (&rest _) (cl-incf count)))
                ((symbol-function 'active-minibuffer-window) (lambda () busy)))
        (ps/claude-status-test--report 10)
        (ps/claude-status--refresh 20)
        (should (= count 0))
        (setq busy nil)
        (ps/claude-status--refresh 22)
        (should (= count 1))))))

(ert-deftest ps/claude-status-test-sessions-have-separate-files ()
  (ps/claude-status-test--with-session
    (let ((first ps/claude-status--file))
      (should (member (concat "PS_CLAUDE_STATUS_FILE=" first)
                      process-environment))
      (ps/claude-status-test--with-session
        (should-not (equal first ps/claude-status--file))))
    (should-not (member (concat "PS_CLAUDE_STATUS_FILE=" ps/claude-status--file)
                        (default-value 'process-environment)))))

(ert-deftest ps/claude-status-test-cleans-up ()
  "The poll after a buffer dies deletes its report and stops the timer.
`kill-buffer-hook' is nil here because the package binds it when stopping."
  (let ((ps/claude-status--timer nil)
        (ps/claude-status--sessions nil)
        (buffer (generate-new-buffer "session"))
        dir)
    (with-current-buffer buffer
      (ps/claude-status-attach)
      (setq dir (file-name-directory ps/claude-status--file)))
    (should (file-directory-p dir))
    (should (timerp ps/claude-status--timer))
    (let ((kill-buffer-hook nil)) (kill-buffer buffer))
    (ps/claude-status--poll)
    (should-not (file-exists-p dir))
    (should-not ps/claude-status--sessions)
    (should-not ps/claude-status--timer)))

(ert-deftest ps/claude-status-test-disabled ()
  (let ((ps/claude-status-enable nil) (ps/claude-status--timer nil))
    (with-temp-buffer
      (ps/claude-status-attach)
      (should-not ps/claude-status--file)
      (should-not ps/claude-status--timer))))

;;; The flag and the command

(ert-deftest ps/claude-status-test-flag ()
  "The flag is added to the user's own, and only when enabled."
  (let ((claude-code-ide-cli-extra-flags "--model opus")
        (ps/claude-status-settings-file
         (expand-file-name "agent/claude-status-settings.json")))
    (cl-flet ((flags () (ps/claude-status--command-advice
                         (lambda () claude-code-ide-cli-extra-flags))))
      (let ((ps/claude-status-enable t))
        (should (equal (flags)
                       (concat "--model opus --settings "
                               (shell-quote-argument
                                ps/claude-status-settings-file)))))
      (let ((ps/claude-status-enable nil))
        (should (equal (flags) "--model opus"))))))

(ert-deftest ps/claude-status-test-command-saves-its-input ()
  "The shipped command saves stdin to the named file and prints nothing."
  (let* ((settings (with-temp-buffer
                     (insert-file-contents "agent/claude-status-settings.json")
                     (json-parse-buffer :object-type 'plist)))
         (command (plist-get (plist-get settings :statusLine) :command))
         (dir (make-temp-file "ps claude status" t))
         (file (expand-file-name "status.json" dir)))
    (unwind-protect
        (with-temp-buffer
          (let ((process-environment
                 (cons (concat "PS_CLAUDE_STATUS_FILE=" file)
                       process-environment)))
            (should (eql 0 (call-process-region "{\"a\":1}" nil "sh" nil t nil
                                                "-c" command))))
          (should (equal (buffer-string) ""))
          (should (equal (directory-files dir nil "status") '("status.json")))
          (insert-file-contents file)
          (should (equal (buffer-string) "{\"a\":1}")))
      (delete-directory dir t))))

(provide 'test-ps-claude-status)
;;; test-ps-claude-status.el ends here
