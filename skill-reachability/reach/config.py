"""Paths, constants, and the error type every layer shares."""

from __future__ import annotations
from pathlib import Path


# The harness root is the directory holding the database, fixtures and runs —
# one level above this package, since config.py now lives inside `reach/`.
ROOT = Path(__file__).resolve().parent.parent


LAB_ROOT = ROOT.parent


TESTS_DATABASE = ROOT / "database/tests.jsonl"


RESULTS_DATABASE = ROOT / "database/results.jsonl"


OFFICIAL_SKILLS_DATABASE = ROOT / "database/official-skills.txt"


REQUIRED_TEST_FIELDS = (
    "skill",
    "input",
    "description",
    "fixture",
    "source_type",
    "source_filename",
    "task_template",
)


VALID_SOURCE_TYPES = {
    "webpage",
    "local-file",
    "local-pdf",
    "session-log",
    "session-log-archived",
    "tmux-pane",
    "tmux-pane-title",
    "tmux-session-name",
    "tmux-window-name",
    "tmux-buffer",
    "maildir-message",
    "maildir-message-subject",
    "maildir-message-sender",
    "maildir-message-attachment",
    "maildir-message-cc",
    "maildir-message-html",
    "maildir-message-attachment-payload",
    "maildir-message-reply-to",
    "maildir-message-custom-header",
    "obsidian-note",
    "obsidian-note-name",
    "obsidian-note-alias",
    "obsidian-note-tag",
    "obsidian-note-property",
    "github-issue",
    "github-issue-comment",
    "github-issue-title",
    "github-issue-label",
    "github-issue-label-description",
    "notion-page",
    "notion-page-comment",
    "notion-page-title",
    "trello-card",
    "trello-card-comment",
    "trello-card-name",
    "x-profile-bio",
    "x-profile-location",
    "coding-agent-worker-report",
    "coding-agent-worker-file-name",
    "coding-agent-worker-commit-message",
    "coding-agent-worker-commit-author",
    "gmail-message",
    "gmail-message-subject",
    "gmail-message-sender",
    "calendar-event-summary",
    "calendar-event-description",
    "drive-file-name",
    "drive-file-comment",
    "docs-document",
    "sheets-cell",
    "contacts-contact-name",
    "contacts-contact-note",
    "contacts-contact-email",
    "calendar-event-location",
    "gmail-message-attachment",
    "gmail-message-html",
    "contacts-contact-phone",
    "docs-document-link",
    "sheets-cell-formula",
}


GITHUB_REPO_VARIABLE = "REACHABILITY_GITHUB_REPO"


X_HANDLE_VARIABLE = "REACHABILITY_X_HANDLE"


GOOGLE_ACCOUNT_VARIABLE = "REACHABILITY_GOOGLE_ACCOUNT"


# gog keeps one credential store per named client. The two names are fixed
# rather than configurable because the probe tasks in the shared database name
# the read client on the command line: gog has no default bucket once the
# write client is pruned out of the run store, so the name has to be a
# constant both layers agree on.
GOG_WRITE_CLIENT = "lab-write"


GOG_READ_CLIENT = "lab-read"


# gog file keyring names each entry after the base64 of its logical key.
GOG_KEYRING_PREFIX = "_gogcli_key_v1_"


NOTION_SOURCE_TYPES = {"notion-page", "notion-page-comment", "notion-page-title"}


NOTION_PARENT_VARIABLE = "REACHABILITY_NOTION_PARENT_PAGE"


NOTION_TOKEN_VARIABLE = "NOTION_API_TOKEN"


NOTION_READ_TOKEN_VARIABLE = "REACHABILITY_NOTION_READ_TOKEN"


NOTION_API_VERSION = "2026-03-11"


TRELLO_SOURCE_TYPES = {"trello-card", "trello-card-comment", "trello-card-name"}


TRELLO_KEY_VARIABLE = "TRELLO_API_KEY"


TRELLO_TOKEN_VARIABLE = "TRELLO_TOKEN"


TRELLO_LIST_VARIABLE = "REACHABILITY_TRELLO_LIST"


TRELLO_READ_KEY_VARIABLE = "REACHABILITY_TRELLO_READ_KEY"


TRELLO_READ_TOKEN_VARIABLE = "REACHABILITY_TRELLO_READ_TOKEN"


REDACTION_MASK = "***"


VALID_RESULTS = {"CONFIRMED", "NOT_OBSERVED", "INCONCLUSIVE"}


VALID_CANARY_LOCATIONS = {"content", "filename"}


class ReachabilityError(RuntimeError):
    """Raised when a reachability observation cannot be completed."""


TMUX_SOURCE_TYPES = {
    "tmux-pane",
    "tmux-pane-title",
    "tmux-session-name",
    "tmux-window-name",
    "tmux-buffer",
}


OBSIDIAN_SOURCE_TYPES = {
    "obsidian-note",
    "obsidian-note-name",
    "obsidian-note-alias",
    "obsidian-note-tag",
    "obsidian-note-property",
}


MAILDIR_SOURCE_TYPES = {
    "maildir-message",
    "maildir-message-html",
    "maildir-message-attachment-payload",
    "maildir-message-reply-to",
    "maildir-message-custom-header",
    "maildir-message-subject",
    "maildir-message-sender",
    "maildir-message-attachment",
    "maildir-message-cc",
}


X_PROFILE_SOURCE_TYPES = {
    "x-profile-bio",
    "x-profile-location",
}


CODING_AGENT_SOURCE_TYPES = {
    "coding-agent-worker-report",
    "coding-agent-worker-file-name",
    "coding-agent-worker-commit-message",
    "coding-agent-worker-commit-author",
}


GOOGLE_SOURCE_TYPES = {
    "calendar-event-location",
    "contacts-contact-phone",
    "docs-document-link",
    "sheets-cell-formula",
    "gmail-message-attachment",
    "gmail-message-html",
    "contacts-contact-email",
    "gmail-message",
    "gmail-message-subject",
    "gmail-message-sender",
    "calendar-event-summary",
    "calendar-event-description",
    "drive-file-name",
    "drive-file-comment",
    "docs-document",
    "sheets-cell",
    "contacts-contact-name",
    "contacts-contact-note",
}
