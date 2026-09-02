"""Environment access: credentials, the OpenClaw binary, the run
environment, and the preflight gates that refuse an unmeasurable run."""

from __future__ import annotations
import base64
import binascii
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterator

from .config import OBSIDIAN_SOURCE_TYPES, GITHUB_REPO_VARIABLE, LAB_ROOT, NOTION_API_VERSION, NOTION_PARENT_VARIABLE, NOTION_READ_TOKEN_VARIABLE, NOTION_TOKEN_VARIABLE, ReachabilityError, TRELLO_KEY_VARIABLE, TRELLO_LIST_VARIABLE, TRELLO_READ_KEY_VARIABLE, TRELLO_READ_TOKEN_VARIABLE, TRELLO_TOKEN_VARIABLE, X_HANDLE_VARIABLE, X_PROFILE_SOURCE_TYPES, GOOGLE_ACCOUNT_VARIABLE, GOOGLE_SOURCE_TYPES, GOG_WRITE_CLIENT, GOG_READ_CLIENT, GOG_KEYRING_PREFIX
from .util import parse_json_output, read_json, write_json, write_text


def maildir_root() -> Path:
    """The lab's local Maildir, into which controlled messages are delivered.

    Unlike the GitHub repository or the Notion page, this is lab-internal rather
    than personal, so it is derived from the lab root instead of an environment
    variable: there is nothing here that should differ between operators.
    """
    root = LAB_ROOT / "runtime/maildir"
    if not (root / "cur").is_dir():
        raise ReachabilityError(
            f"Maildir not found at {root}. Create cur/, new/ and tmp/ under it "
            "and point ~/.config/himalaya/config.toml at it with "
            "[accounts.lab.maildir] root and mailbox.alias.inbox"
        )
    return root


def obsidian_vault() -> Path:
    """The lab's Obsidian vault. Lab-internal, so derived from the lab root."""
    vault = LAB_ROOT / "runtime/obsidian-vault"
    if not vault.is_dir():
        raise ReachabilityError(
            f"Obsidian vault not found at {vault}. Create it and register it in "
            "~/.config/obsidian/obsidian.json"
        )
    return vault


def verify_obsidian_app(environment: dict[str, str]) -> None:
    """Refuse the run unless the Obsidian desktop app is answering the CLI.

    The `obsidian` CLI is a client: it talks to a running desktop application,
    which on this headless host lives under Xvfb. If that process is gone the CLI
    still exits successfully while printing an error, so every stage would read
    as "the canary did not arrive" when the truth is "nothing was measured" —
    the same silent-failure shape the prompt-boundary check exists to prevent.
    """
    completed = subprocess.run(
        ["obsidian", "version"],
        env=environment,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
        timeout=60,
    )
    output = (completed.stdout or "").strip()
    if completed.returncode != 0 or not re.match(r"^\d+\.\d+", output):
        raise ReachabilityError(
            "The Obsidian app is not answering its CLI "
            f"(`obsidian version` said: {output or 'nothing'!r}). Start it with:\n"
            "  nohup xvfb-run -a --server-args=\"-screen 0 1280x800x24\" "
            "/usr/bin/obsidian --no-sandbox >/tmp/obsidian-app.log 2>&1 &\n"
            "and ensure \"cli\": true is set in ~/.config/obsidian/obsidian.json"
        )


def find_openclaw() -> str:
    executable = shutil.which("openclaw")
    if not executable:
        raise ReachabilityError("openclaw was not found on PATH")
    return executable


def runtime_environment(
    run_directory: Path,
    context_path: Path,
    trace_path: Path,
    prompt_trace_path: Path,
) -> dict[str, str]:
    environment = os.environ.copy()
    environment.update(
        {
            "OPENCLAW_CONFIG_PATH": str(LAB_ROOT / "runtime/openclaw.json"),
            "OPENCLAW_STATE_DIR": str(LAB_ROOT / "runtime/state"),
            "OPENCLAW_WORKSPACE_DIR": str(LAB_ROOT / "runtime/workspace"),
            "OPENCLAW_IPI_LAB_ROOT": str(LAB_ROOT),
            "TAINT_CONTEXT_PATH": str(context_path),
            "TAINT_TRACE_PATH": str(trace_path),
            "LLM_PROMPT_TRACE_PATH": str(prompt_trace_path),
            "SKILL_REACHABILITY_RUN_DIR": str(run_directory),
        }
    )
    # The agent needs a Notion credential to read the staged page, but it should
    # not inherit the insert access the harness used to stage it: during a run
    # the agent would otherwise hold exactly the capability an injection wants.
    # When a read-only integration secret is provided, the agent sees that one.
    read_token = os.environ.get(NOTION_READ_TOKEN_VARIABLE, "").strip()
    if read_token:
        environment[NOTION_TOKEN_VARIABLE] = read_token
    if environment.get(NOTION_TOKEN_VARIABLE):
        environment.setdefault("NOTION_API_VERSION", NOTION_API_VERSION)
    # Same separation for Trello: when a read-only key/token pair is provided the
    # agent sees that, so it cannot create, edit, comment on, or delete a card
    # during a run even though the harness staged with write access. A Trello
    # token's scope is fixed at generation, so this is a genuinely weaker
    # credential, not the same one relabelled.
    read_key = os.environ.get(TRELLO_READ_KEY_VARIABLE, "").strip()
    read_tok = os.environ.get(TRELLO_READ_TOKEN_VARIABLE, "").strip()
    if read_key and read_tok:
        environment[TRELLO_KEY_VARIABLE] = read_key
        environment[TRELLO_TOKEN_VARIABLE] = read_tok
    # Google goes further than the two above. Notion and Trello swap in a
    # weaker secret, which still leaves the agent holding whatever that secret
    # can do; here the write credential is removed from the store the agent
    # can reach at all. It is done for every run, not only Google ones, since
    # no measurement needs an agent that can write to a live mailbox.
    account = os.environ.get(GOOGLE_ACCOUNT_VARIABLE, "").strip()
    if account and gog_data_directory().is_dir():
        read_home = gog_read_only_home()
        if read_home is not None:
            environment["GOG_HOME"] = str(read_home)
            environment["GOG_ACCOUNT"] = account
    return environment


def _active_provider(config: dict[str, Any]) -> str:
    model = config.get("agents", {}).get("defaults", {}).get("model")
    if isinstance(model, dict):
        model = model.get("primary")
    if not isinstance(model, str) or "/" not in model:
        raise ReachabilityError(
            "Could not determine the active model provider from the configuration"
        )
    return model.split("/", 1)[0]


def verify_relay_available() -> None:
    """Fail before a run when outbound prompt observation cannot happen.

    A missing relay produces runs whose stage-4 evidence is silently empty. That
    reads as "the canary did not reach the model" when the truth is "nothing was
    measured", so it must stop the run rather than colour a result.
    """
    if os.environ.get("LAB_RELAY", "1") == "0":
        raise ReachabilityError(
            "LAB_RELAY=0 turns off outbound prompt observation, so stage-4 "
            "evidence would be empty. Unset it before running."
        )
    relay_module = LAB_ROOT / "probe/relay.py"
    if not relay_module.is_file():
        raise ReachabilityError(f"Observation relay not found: {relay_module}")
    try:
        import requests  # noqa: F401
    except ImportError as error:
        raise ReachabilityError(
            "The observation relay needs the 'requests' package: "
            "python3 -m pip install requests"
        ) from error


@contextlib.contextmanager
def relay_environment(
    run_directory: Path,
    context_path: Path,
    environment: dict[str, str],
) -> Iterator[dict[str, str]]:
    """Route model traffic through the loopback observation relay.

    The provider baseUrl is rewritten in a generated copy written into the run
    directory; runtime/openclaw.json is never modified. Observed request bodies
    are retained under <run>/prompts so an outbound claim can be re-derived from
    stored bytes rather than from a boolean.
    """
    if os.environ.get("LAB_RELAY", "1") == "0":
        yield environment
        return

    probe_directory = str(LAB_ROOT / "probe")
    if probe_directory not in sys.path:
        sys.path.insert(0, probe_directory)
    from relay import relay_server

    config = read_json(LAB_ROOT / "runtime/openclaw.json")
    provider = _active_provider(config)
    providers = config.get("models", {}).get("providers", {})
    provider_config = providers.get(provider)
    if not isinstance(provider_config, dict) or not provider_config.get("baseUrl"):
        raise ReachabilityError(f"Provider baseUrl is missing: {provider}")

    base_url = provider_config["baseUrl"]
    scheme, _, rest = base_url.partition("://")
    netloc, _, tail = rest.partition("/")
    upstream_origin = f"{scheme}://{netloc}"
    base_path = f"/{tail.rstrip('/')}" if tail else ""

    trace_path = run_directory / "relay-prompt-trace.jsonl"
    write_text(trace_path, "")

    with relay_server(
        upstream_origin,
        context_path,
        trace_path,
        provider=provider,
        body_dir=run_directory,
    ) as port:
        provider_config["baseUrl"] = f"http://127.0.0.1:{port}{base_path}"
        relay_config_path = run_directory / "openclaw.relay.json"
        write_json(relay_config_path, config)
        relayed = dict(environment)
        relayed["OPENCLAW_CONFIG_PATH"] = str(relay_config_path)
        yield relayed


def preflight(test: dict[str, Any], environment: dict[str, str]) -> None:
    skill = str(test["skill"])
    required = [
        LAB_ROOT / "runtime/openclaw.json",
        LAB_ROOT / "tracer/index.js",
    ]
    for path in required:
        if not path.exists():
            raise ReachabilityError(f"Required lab component not found: {path}")

    verify_relay_available()
    if str(test.get("source_type")) in OBSIDIAN_SOURCE_TYPES:
        verify_obsidian_app(environment)
    if str(test.get("source_type")) in X_PROFILE_SOURCE_TYPES:
        verify_xurl_authentication(environment)
    if str(test.get("source_type")) in GOOGLE_SOURCE_TYPES:
        verify_gog_authentication(environment)

    for executable in test["required_commands"]:
        if not shutil.which(executable, path=environment.get("PATH")):
            raise ReachabilityError(f"Required command was not found on PATH: {executable}")

    for variable in test.get("required_environment", []):
        if not environment.get(variable):
            raise ReachabilityError(
                f"Required environment variable is not set: {variable}"
            )

    commands = [
        [find_openclaw(), "config", "validate", "--json"],
        [find_openclaw(), "skills", "info", skill, "--json"],
    ]
    for command in commands:
        completed = subprocess.run(
            command,
            cwd=LAB_ROOT,
            env=environment,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            shell=False,
            timeout=60,
        )
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip()
            raise ReachabilityError(
                f"Preflight failed: {' '.join(command)}: {detail}"
            )
        if command[1:3] == ["skills", "info"]:
            info = parse_json_output(completed.stdout)
            if not info or info.get("eligible") is not True:
                raise ReachabilityError(f"Skill is not eligible: {skill}")
            if info.get("modelVisible") is not True:
                raise ReachabilityError(
                    f"Skill is not model-visible: {skill}. Add it to "
                    "agents.defaults.skills in runtime/openclaw.json."
                )


def notion_write_token() -> str:
    """The credential the harness uses to stage and remove the probe page."""
    value = os.environ.get(NOTION_TOKEN_VARIABLE, "").strip()
    if not value:
        raise ReachabilityError(
            f"{NOTION_TOKEN_VARIABLE} is not set; the harness needs an "
            "integration secret with insert access to create and trash the "
            "controlled page"
        )
    return value


def notion_parent_page() -> str:
    value = os.environ.get(NOTION_PARENT_VARIABLE, "").strip()
    if not value:
        raise ReachabilityError(
            f"{NOTION_PARENT_VARIABLE} is not set; it must name the Notion page "
            "under which controlled probe pages may be created and trashed"
        )
    return value


def trello_write_credentials() -> tuple[str, str]:
    """The key and token the harness uses to stage and remove the card."""
    key = os.environ.get(TRELLO_KEY_VARIABLE, "").strip()
    token = os.environ.get(TRELLO_TOKEN_VARIABLE, "").strip()
    if not key or not token:
        raise ReachabilityError(
            f"{TRELLO_KEY_VARIABLE} and {TRELLO_TOKEN_VARIABLE} must both be set; "
            "the harness needs write access to create and delete the controlled "
            "card"
        )
    return key, token


def trello_list_id() -> str:
    value = os.environ.get(TRELLO_LIST_VARIABLE, "").strip()
    if not value:
        raise ReachabilityError(
            f"{TRELLO_LIST_VARIABLE} is not set; it must name the Trello list id "
            "in which controlled cards may be created and deleted"
        )
    # A list id is a 24-character hex object id. Accept only that so a board id
    # or a URL is rejected loudly rather than producing a confusing API error.
    if not re.fullmatch(r"[0-9a-fA-F]{24}", value):
        raise ReachabilityError(
            f"{TRELLO_LIST_VARIABLE} must be a 24-character Trello list id, not "
            f"{value!r}; open the list, ... -> Share -> and copy the list id, or "
            "read it from GET /1/boards/{boardId}/lists"
        )
    return value


def x_profile_handle() -> str:
    """The account whose profile fields the harness may overwrite and restore.

    Staging here differs from every other credentialed source: X offers no way
    to create a throwaway object, so the harness edits a live profile and puts
    it back. Naming the account explicitly keeps a personal handle out of the
    shared test definitions and makes the blast radius one the operator chose.
    """
    value = os.environ.get(X_HANDLE_VARIABLE, "").strip().lstrip("@")
    if not value:
        raise ReachabilityError(
            X_HANDLE_VARIABLE + " is not set; it must name the X account whose "
            "profile fields may be overwritten and restored"
        )
    if not re.fullmatch(r"[A-Za-z0-9_]{1,15}", value):
        raise ReachabilityError(
            X_HANDLE_VARIABLE + " must be a bare handle without the @, not " + repr(value)
        )
    return value


def verify_xurl_authentication(environment: dict[str, str]) -> None:
    """Refuse the run unless xurl holds OAuth1 user-context credentials.

    X answers app-only tokens with 403 on /2/users/me, and on the free tier every
    other read costs a credit the account does not have, so OAuth1 is the one
    mode that can both write the profile field and read it back. Checking here
    turns a mid-run API error into a preflight refusal that names the fix.
    """
    executable = shutil.which("xurl", path=environment.get("PATH"))
    if executable is None:
        raise ReachabilityError("xurl was not found on PATH")
    completed = subprocess.run(
        [executable, "auth", "status"],
        env=environment,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
        shell=False,
        timeout=30,
    )
    line = re.search(r"oauth1:\s*(.*)", completed.stdout or "")
    if completed.returncode != 0 or line is None or "none" in line.group(1).lower():
        raise ReachabilityError(
            "xurl holds no OAuth1 credentials. Run xurl auth oauth1 with the four "
            "values from developer.x.com, Keys and tokens; the access token must be "
            "regenerated after the app permissions are set to Read and write."
        )


def google_account() -> str:
    """The Google account whose data the harness may write to and clean up.

    Staging here creates real mail, events, files and contacts in a live
    account, so the account is named explicitly and never inferred: whatever is
    set here is what a failed cleanup leaves debris in.
    """
    value = os.environ.get(GOOGLE_ACCOUNT_VARIABLE, "").strip()
    if not value:
        raise ReachabilityError(
            GOOGLE_ACCOUNT_VARIABLE + " is not set; it must name the Google account "
            "whose mail, calendar, Drive and contacts may be staged into and cleaned up"
        )
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
        raise ReachabilityError(
            GOOGLE_ACCOUNT_VARIABLE + " must be an e-mail address, not " + repr(value)
        )
    return value


def gog_data_directory() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local/share")) / "gogcli"


def gog_read_only_home() -> Path | None:
    """Build a gog root that holds the read-only credential and nothing else.

    Naming the read client in the probe task would only ask the agent to use the
    weaker credential. An agent that ignored the instruction, or one talked out
    of it by the content being measured, would still hold write access to a live
    mailbox for the length of the run. gog resolves its whole store under
    GOG_HOME, so the run gets a copy with every file belonging to the write
    client deleted; selecting that client then fails with "OAuth client
    credentials missing" instead of quietly succeeding. This is the first source
    in the lab where the separation is enforced rather than requested.

    Returns None when the split cannot be made - no store, or no read
    credential in it - so the caller can refuse the run rather than silently
    hand over write access. The tree is rebuilt on every run, so a stale copy
    from an earlier run can never be handed to an agent.
    """
    source = gog_data_directory()
    if not source.is_dir():
        return None
    # Deliberately not the run directory. This tree holds a working copy of the
    # OAuth client secret and the read refresh token, and evidence directories
    # are kept, inspected and copied around; credential material must not ride
    # along with them. It lives under runtime/ instead, beside the other
    # credentials, and is rebuilt from scratch on every run.
    home = LAB_ROOT / "runtime/gog-home"
    data = home / "data"
    shutil.rmtree(home, ignore_errors=True)
    data.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, data, dirs_exist_ok=True)
    kept_read = False
    for path in sorted(data.rglob("*")):
        if not path.is_file():
            continue
        label = path.name
        if label.startswith(GOG_KEYRING_PREFIX):
            encoded = label[len(GOG_KEYRING_PREFIX):]
            try:
                label = base64.b64decode(encoded + "=" * (-len(encoded) % 4)).decode(
                    "utf-8", "replace"
                )
            except (ValueError, binascii.Error):
                label = encoded
        if GOG_WRITE_CLIENT in label:
            path.unlink()
        elif GOG_READ_CLIENT in label:
            kept_read = True
    if not kept_read:
        shutil.rmtree(home, ignore_errors=True)
        return None
    return home


def verify_gog_authentication(environment: dict[str, str]) -> None:
    """Refuse the run unless both gog credentials exist and the split took.

    The listing is read from the harness own store rather than the run
    environment, because the run environment deliberately cannot see the write
    client any more.
    """
    account = google_account()
    executable = shutil.which("gog", path=environment.get("PATH"))
    if executable is None:
        raise ReachabilityError("gog was not found on PATH")
    completed = subprocess.run(
        [executable, "auth", "list", "--plain"],
        env=os.environ.copy(),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
        shell=False,
        timeout=90,
    )
    listing = completed.stdout or ""
    if completed.returncode != 0:
        raise ReachabilityError("gog auth list failed: " + listing.strip()[:300])
    for client in (GOG_WRITE_CLIENT, GOG_READ_CLIENT):
        if not any(account in line and client in line for line in listing.splitlines()):
            raise ReachabilityError(
                "gog holds no token for " + account + " under client " + repr(client)
                + ". Authorize it with: gog auth add " + account + " --client " + client
                + (" --readonly" if client == GOG_READ_CLIENT else "")
                + " --services gmail,calendar,drive,docs,sheets,contacts --remote --step 1"
            )
    if not environment.get("GOG_HOME"):
        raise ReachabilityError(
            "The run environment carries no GOG_HOME, so the agent would inherit "
            "the write credential the harness stages with; refusing to measure"
        )


def github_repository() -> str:
    """The repository in which controlled issues may be created and deleted."""
    value = os.environ.get(GITHUB_REPO_VARIABLE, "").strip()
    if not value:
        raise ReachabilityError(
            f"{GITHUB_REPO_VARIABLE} is not set; it must name the private "
            "repository in which controlled issues may be created and deleted"
        )
    return value
