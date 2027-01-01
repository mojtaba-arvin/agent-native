#!/usr/bin/env python3
"""Validate commit authors, committers, and co-author trailers for a GitHub PR."""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from urllib.parse import quote

NAME = "Mojtaba Arvin"
EMAIL = "m.arvin@live.com"
MARKER = "<!-- maintainer-directed-ai-work -->"
AUTO_LABEL = "allow-automation-commits"
# Gateway GH-020 statically reads this set; the validator below keeps the Gateway login on its exact provenance-only path.
AUTO_LOGINS = {"github-actions[bot]", "dependabot[bot]", "mojtaba-repository-automation[bot]"}
GATEWAY_LOGIN = "mojtaba-repository-automation[bot]"
GATEWAY_ACCOUNT_ID = 365439602
BOT_MARKERS = (
    "[bot]", "ai agent", "ai-agent", "agent bot", "copilot", "claude",
    "cursor", "windsurf", "codex", "chatgpt", "gemini", "openai", "gpt",
    "ai assistant", "assistant bot", "anthropic", "devin", "swe-agent",
    "aider", "cline", "roo code", "deepseek", "qwen",
)


def is_bot(name, email, login=None, account_type=None):
    if (account_type or "").lower() == "bot":
        return True
    if login and login.lower().endswith("[bot]"):
        return True
    value = (name + " " + email + " " + (login or "")).lower()
    return any(marker in value for marker in BOT_MARKERS)


def approved_automation(item, allow_auto):
    """Require matching, allowlisted bot author and committer metadata."""
    author_account = item.get("author") or {}
    committer_account = item.get("committer") or {}
    commit = item.get("commit") or {}
    author = commit.get("author") or {}
    committer = commit.get("committer") or {}
    login = author_account.get("login")
    return (
        allow_auto
        and login in AUTO_LOGINS
        and login != GATEWAY_LOGIN
        and author_account.get("type") == "Bot"
        and committer_account.get("login") == login
        and committer_account.get("type") == "Bot"
        and bool(author.get("name"))
        and bool(author.get("email"))
        and bool(committer.get("name"))
        and bool(committer.get("email"))
        and author.get("name") == committer.get("name")
        and author.get("email", "").lower() == committer.get("email", "").lower()
    )

def approved_gateway_branch_update(item, allow_auto, pr, commits, base_history_shas):
    """Accept only exact sequential GitHub-generated merge commits from Gateway GH-020."""
    if not allow_auto or MARKER not in (pr.get("body") or ""):
        return False
    author_account = item.get("author") or {}
    committer_account = item.get("committer") or {}
    commit = item.get("commit") or {}
    author = commit.get("author") or {}
    committer = commit.get("committer") or {}
    parents = item.get("parents") or []
    base = pr.get("base") or {}
    head = pr.get("head") or {}
    base_repo = base.get("repo") or {}
    head_repo = head.get("repo") or {}
    try:
        index = next(
            i for i, candidate in enumerate(commits)
            if candidate.get("sha") == item.get("sha")
        )
    except StopIteration:
        return False
    if (
        not base_repo.get("full_name")
        or base_repo.get("id") != head_repo.get("id")
        or base_repo.get("full_name", "").casefold() != head_repo.get("full_name", "").casefold()
        or author_account.get("login") != GATEWAY_LOGIN
        or author_account.get("id") != GATEWAY_ACCOUNT_ID
        or author_account.get("type") != "Bot"
        or author.get("name") != GATEWAY_LOGIN
        or author.get("email", "").lower()
        != "365439602+mojtaba-repository-automation[bot]@users.noreply.github.com"
        or committer_account.get("login") != "web-flow"
        or committer_account.get("type") != "User"
        or committer.get("name") != "GitHub"
        or committer.get("email", "").lower() != "noreply@github.com"
        or len(parents) != 2
        or index == 0
        or parents[0].get("sha") != commits[index - 1].get("sha")
        or parents[1].get("sha") not in base_history_shas
        or not base.get("ref")
        or not head.get("ref")
        or (commit.get("message") or "").splitlines()[0]
        != f"Merge branch '{base['ref']}' into {head['ref']}"
    ):
        return False
    return True


def validate(pr, commits, base_history_shas=None):
    errors = []
    base_history_shas = set(base_history_shas or ())
    head = pr.get("head") or {}
    if head.get("sha") and commits and commits[-1].get("sha") != head.get("sha"):
        errors.append("PR commit list does not terminate at the current head SHA")
    labels = {x.get("name", "") for x in pr.get("labels", [])}
    allow_auto = AUTO_LABEL in labels
    maintainer_work = MARKER in (pr.get("body") or "")
    maintainer_commit_seen = False

    for item in commits:
        commit = item.get("commit") or {}
        author = commit.get("author") or {}
        committer = commit.get("committer") or {}
        author_account = item.get("author") or {}
        committer_account = item.get("committer") or {}
        name, email = author.get("name") or "", author.get("email") or ""
        login, account_type = author_account.get("login"), author_account.get("type")
        committer_login = committer_account.get("login")
        committer_type = committer_account.get("type")
        sha = (item.get("sha") or "unknown")[:12]

        if not name or not email:
            errors.append(sha + ": missing author name/email")
        if not committer.get("name") or not committer.get("email"):
            errors.append(sha + ": missing committer name/email")

        author_is_bot = is_bot(name, email, login, account_type)
        committer_is_bot = is_bot(
            committer.get("name") or "",
            committer.get("email") or "",
            committer_login,
            committer_type,
        )
        automation_allowed = approved_automation(item, allow_auto) or approved_gateway_branch_update(item, allow_auto, pr, commits, base_history_shas)
        if author_is_bot and not automation_allowed:
            errors.append(
                f"{sha}: bot/agent author rejected or automation provenance incomplete: "
                f"{name!r} <{email}> login={login!r}"
            )
        if committer_is_bot and not automation_allowed:
            errors.append(
                f"{sha}: bot/agent committer rejected or automation provenance incomplete: "
                f"{committer.get('name')!r} <{committer.get('email')}> "
                f"login={committer_login!r}"
            )

        if login and login.lower() == "mojtaba-arvin":
            maintainer_commit_seen = True
            if name != NAME or email.lower() != EMAIL.lower():
                errors.append(
                    f"{sha}: maintainer account must use {NAME} <{EMAIL}>, "
                    f"got {name!r} <{email}>"
                )
        elif email.lower() == EMAIL.lower():
            errors.append(
                f"{sha}: maintainer email must resolve to mojtaba-arvin, "
                f"not {login!r}"
            )

        for line in (commit.get("message") or "").splitlines():
            if re.match(r"^\s*Co-authored-by\s*:", line, re.IGNORECASE):
                identity = line.split(":", 1)[1].strip()
                if is_bot(identity, ""):
                    errors.append(
                        f"{sha}: bot/AI Co-authored-by trailer rejected: {identity!r}"
                    )

    if maintainer_work and not maintainer_commit_seen:
        errors.append(
            "maintainer-directed AI work marker requires at least one commit "
            "authored by mojtaba-arvin"
        )
    return errors


def get_json(url, token):
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + token,
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "commit-identity-policy-check"})
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.loads(response.read().decode())


def self_test():
    def item(name, email, login, account_type, message="feat: test",
             committer_login=None, committer_type=None,
             committer_name=None, committer_email=None, sha=None, parents=None,
             author_id=None):
        return {
            "sha": sha or "a" * 40,
            "parents": parents or [],
            "commit": {
                "author": {"name": name, "email": email},
                "committer": {
                    "name": committer_name if committer_name is not None else name,
                    "email": committer_email if committer_email is not None else email,
                },
                "message": message,
            },
            "author": {
                "login": login,
                "type": account_type,
                **({"id": author_id} if author_id is not None else {}),
            },
            "committer": {
                "login": committer_login if committer_login is not None else login,
                "type": committer_type if committer_type is not None else account_type,
            },
        }

    assert not validate(
        {"body": "", "labels": []},
        [item(NAME, EMAIL, "mojtaba-arvin", "User")],
    )
    assert not validate(
        {"body": "", "labels": []},
        [item("External Human", "x@example.org", "human", "User")],
    )
    assert not validate(
        {"body": "", "labels": []},
        [item("External Human", "x@example.org", "human", "User",
              committer_login="web-flow", committer_type="User",
              committer_name="GitHub", committer_email="noreply@github.com")],
    )
    assert validate(
        {"body": "", "labels": []},
        [item("Copilot", "bot@example.org", "copilot[bot]", "Bot")],
    )
    message = (
        "feat: test\n"
        "Co-authored-by: Copilot <copilot[bot]@users.noreply.github.com>"
    )
    assert validate(
        {"body": "", "labels": []},
        [item("Human", "h@example.org", "human", "User", message)],
    )
    assert not validate(
        {"body": MARKER, "labels": []},
        [item(NAME, EMAIL, "mojtaba-arvin", "User")],
    )
    assert not validate(
        {"body": MARKER, "labels": []},
        [
            item(NAME, EMAIL, "mojtaba-arvin", "User"),
            item("Other Human", "x@example.org", "human", "User"),
        ],
    )
    assert validate(
        {"body": MARKER, "labels": []},
        [item("Other Human", "x@example.org", "human", "User")],
    )
    assert validate(
        {"body": "", "labels": []},
        [item("Wrong Name", "wrong@example.org", "mojtaba-arvin", "User")],
    )
    assert validate(
        {"body": "", "labels": []},
        [item(NAME, EMAIL, None, "User")],
    )
    automation = item(
        "github-actions[bot]", "bot@users.noreply.github.com",
        "github-actions[bot]", "Bot",
    )
    assert validate({"body": "", "labels": []}, [automation])
    assert not validate(
        {"body": "", "labels": [{"name": AUTO_LABEL}]},
        [automation],
    )
    mismatched_committer = item(
        "github-actions[bot]", "bot@users.noreply.github.com",
        "github-actions[bot]", "Bot",
        committer_login="mojtaba-arvin", committer_type="User",
        committer_name=NAME, committer_email=EMAIL,
    )
    assert validate(
        {"body": "", "labels": [{"name": AUTO_LABEL}]},
        [mismatched_committer],
    )
    bot_committer = item(
        "Human", "human@example.org", "human", "User",
        committer_login="github-actions[bot]", committer_type="Bot",
        committer_name="github-actions[bot]",
        committer_email="bot@users.noreply.github.com",
    )
    assert validate({"body": "", "labels": []}, [bot_committer])

    assert GATEWAY_LOGIN in AUTO_LOGINS
    gateway_automation = item(
        "mojtaba-repository-automation[bot]",
        "365439602+mojtaba-repository-automation[bot]@users.noreply.github.com",
        "mojtaba-repository-automation[bot]", "Bot",
    )
    assert validate({"body": "", "labels": []}, [gateway_automation])
    assert validate(
        {"body": "", "labels": [{"name": AUTO_LABEL}]},
        [gateway_automation],
    )
    mismatched_gateway = item(
        "mojtaba-repository-automation[bot]",
        "365439602+mojtaba-repository-automation[bot]@users.noreply.github.com",
        "mojtaba-repository-automation[bot]", "Bot",
        committer_login="other-automation[bot]", committer_type="Bot",
        committer_name="other-automation[bot]",
        committer_email="other-automation@users.noreply.github.com",
    )
    assert validate(
        {"body": "", "labels": [{"name": AUTO_LABEL}]},
        [mismatched_gateway],
    )

    gateway_parent = "a" * 40
    gateway_base = "c" * 40
    gateway_head = "d" * 40
    gateway_human = item(NAME, EMAIL, "mojtaba-arvin", "User", sha=gateway_parent)
    gateway_merge = item(
        "mojtaba-repository-automation[bot]",
        "365439602+mojtaba-repository-automation[bot]@users.noreply.github.com",
        GATEWAY_LOGIN, "Bot",
        message="Merge branch 'research/reboot-core' into chore/issue-851-template-update-537eb3b35929",
        committer_login="web-flow", committer_type="User",
        committer_name="GitHub", committer_email="noreply@github.com",
        sha=gateway_head,
        parents=[{"sha": gateway_parent}, {"sha": gateway_base}],
        author_id=GATEWAY_ACCOUNT_ID,
    )
    gateway_pr = {
        "body": MARKER,
        "labels": [{"name": AUTO_LABEL}],
        "base": {
            "sha": gateway_base,
            "ref": "research/reboot-core",
            "repo": {"id": 1, "full_name": "mojtaba-arvin/agent-native"},
        },
        "head": {
            "sha": gateway_head,
            "ref": "chore/issue-851-template-update-537eb3b35929",
            "repo": {"id": 1, "full_name": "mojtaba-arvin/agent-native"},
        },
    }
    assert not validate(gateway_pr, [gateway_human, gateway_merge], {gateway_base})
    assert validate(
        {"body": MARKER, "labels": [], "base": gateway_pr["base"], "head": gateway_pr["head"]},
        [gateway_human, gateway_merge], {gateway_base},
    )
    assert validate(
        {"body": "", "labels": [{"name": AUTO_LABEL}], "base": gateway_pr["base"], "head": gateway_pr["head"]},
        [gateway_human, gateway_merge], {gateway_base},
    )
    missing_gateway_id = dict(gateway_merge)
    missing_gateway_id["author"] = dict(gateway_merge["author"])
    missing_gateway_id["author"].pop("id")
    assert validate(gateway_pr, [gateway_human, missing_gateway_id], {gateway_base})
    wrong_parent = dict(gateway_merge)
    wrong_parent["parents"] = [{"sha": gateway_parent}, {"sha": "b" * 40}]
    assert validate(gateway_pr, [gateway_human, wrong_parent], {gateway_base})
    wrong_parent_order = dict(gateway_merge)
    wrong_parent_order["parents"] = [{"sha": gateway_base}, {"sha": gateway_parent}]
    assert validate(gateway_pr, [gateway_human, wrong_parent_order], {gateway_base})
    wrong_committer = dict(gateway_merge)
    wrong_committer["committer"] = {"login": GATEWAY_LOGIN, "type": "Bot"}
    assert validate(gateway_pr, [gateway_human, wrong_committer], {gateway_base})
    wrong_refs = dict(gateway_merge)
    wrong_refs["commit"] = dict(gateway_merge["commit"])
    wrong_refs["commit"]["message"] = "Merge branch 'main' into 'chore/issue-851-template-update-537eb3b35929'"
    assert validate(gateway_pr, [gateway_human, wrong_refs], {gateway_base})
    quoted_head = dict(gateway_merge)
    quoted_head["commit"] = dict(gateway_merge["commit"])
    quoted_head["commit"]["message"] = "Merge branch 'research/reboot-core' into 'chore/issue-851-template-update-537eb3b35929'"
    assert validate(gateway_pr, [gateway_human, quoted_head], {gateway_base})
    fork_pr = dict(gateway_pr)
    fork_pr["head"] = dict(gateway_pr["head"])
    fork_pr["head"]["repo"] = {"id": 2, "full_name": "someone/agent-native"}
    assert validate(fork_pr, [gateway_human, gateway_merge], {gateway_base})
    intermediate = item(NAME, EMAIL, "mojtaba-arvin", "User", sha="e" * 40)
    stale_first_parent = dict(gateway_merge)
    stale_first_parent["parents"] = [{"sha": gateway_parent}, {"sha": gateway_base}]
    assert validate(gateway_pr, [gateway_human, intermediate, stale_first_parent], {gateway_base})

    gateway_base_2 = "f" * 40
    gateway_base_3 = "b" * 40
    gateway_head_2 = "9" * 40
    gateway_head_3 = "8" * 40
    gateway_merge_2 = item(
        GATEWAY_LOGIN,
        "365439602+mojtaba-repository-automation[bot]@users.noreply.github.com",
        GATEWAY_LOGIN, "Bot",
        message="Merge branch 'research/reboot-core' into chore/issue-851-template-update-537eb3b35929",
        committer_login="web-flow", committer_type="User",
        committer_name="GitHub", committer_email="noreply@github.com",
        sha=gateway_head_2,
        parents=[{"sha": gateway_head}, {"sha": gateway_base_2}],
        author_id=GATEWAY_ACCOUNT_ID,
    )
    gateway_merge_3 = item(
        GATEWAY_LOGIN,
        "365439602+mojtaba-repository-automation[bot]@users.noreply.github.com",
        GATEWAY_LOGIN, "Bot",
        message="Merge branch 'research/reboot-core' into chore/issue-851-template-update-537eb3b35929",
        committer_login="web-flow", committer_type="User",
        committer_name="GitHub", committer_email="noreply@github.com",
        sha=gateway_head_3,
        parents=[{"sha": gateway_head_2}, {"sha": gateway_base_3}],
        author_id=GATEWAY_ACCOUNT_ID,
    )
    gateway_chain_pr = dict(gateway_pr)
    gateway_chain_pr["base"] = dict(gateway_pr["base"])
    gateway_chain_pr["base"]["sha"] = gateway_base_3
    gateway_chain_pr["head"] = dict(gateway_pr["head"])
    gateway_chain_pr["head"]["sha"] = gateway_head_3
    assert not validate(
        gateway_chain_pr,
        [gateway_human, gateway_merge, gateway_merge_2, gateway_merge_3],
        {gateway_base, gateway_base_2, gateway_base_3},
    )
    assert validate(
        gateway_chain_pr,
        [gateway_human, gateway_merge, gateway_merge_2, gateway_merge_3],
        {gateway_base, gateway_base_3},
    )

    print("PASS: commit identity policy self-tests")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repository", default=os.getenv("GITHUB_REPOSITORY"))
    parser.add_argument("--pr-number", type=int, default=int(os.getenv("PR_NUMBER", "0")))
    parser.add_argument("--token", default=os.getenv("GITHUB_TOKEN"))
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    if not (args.repository and args.pr_number and args.token):
        if args.self_test and not args.pr_number:
            return 0
        parser.error("--repository, --pr-number and --token are required")

    base = "https://api.github.com/repos/" + args.repository
    pr = get_json(base + "/pulls/" + str(args.pr_number), args.token)
    issue = get_json(base + "/issues/" + str(args.pr_number), args.token)
    pr["labels"] = issue.get("labels") or []
    base_info = pr.get("base") or {}
    base_ref = base_info.get("ref")
    base_repo = base_info.get("repo") or {}
    if not isinstance(base_ref, str) or not base_ref or base_repo.get("full_name", "").casefold() != args.repository.casefold():
        print("ERROR: PR base repository/ref does not match the requested repository")
        return 2
    live_base = get_json(
        base + "/git/ref/heads/" + quote(base_ref, safe="/"),
        args.token,
    )
    live_base_sha = ((live_base.get("object") or {}).get("sha"))
    if not isinstance(live_base_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", live_base_sha):
        print("ERROR: GitHub did not return a valid live base branch SHA")
        return 2
    pr["base"]["sha"] = live_base_sha
    commits, page = [], 1
    while True:
        batch = get_json(
            base + f"/pulls/{args.pr_number}/commits?per_page=100&page={page}",
            args.token,
        )
        if not isinstance(batch, list):
            raise RuntimeError("GitHub API returned a non-list commit response")
        commits.extend(batch)
        if len(batch) < 100:
            break
        page += 1

    if not commits:
        print("ERROR: empty PR commit list; refusing to pass")
        return 2
    gateway_base_parents = {
        (item.get("parents") or [None, {}])[1].get("sha")
        for item in commits
        if (item.get("author") or {}).get("login") == GATEWAY_LOGIN
        and len(item.get("parents") or []) == 2
        and (item.get("parents") or [None, {}])[1].get("sha")
    }
    base_history_shas = {live_base_sha}
    page = 1
    while not gateway_base_parents.issubset(base_history_shas) and page <= 10:
        batch = get_json(
            base + f"/commits?sha={live_base_sha}&per_page=100&page={page}",
            args.token,
        )
        if not isinstance(batch, list):
            raise RuntimeError("GitHub API returned a non-list base history response")
        base_history_shas.update(
            item.get("sha") for item in batch
            if isinstance(item.get("sha"), str)
        )
        if len(batch) < 100:
            break
        page += 1
    if not gateway_base_parents.issubset(base_history_shas):
        print("ERROR: Gateway branch-update parent is not in the live base history")
        return 2
    errors = validate(pr, commits, base_history_shas)
    print(f"Checked {len(commits)} commits in {args.repository}#{args.pr_number}")
    if errors:
        print("\n".join("ERROR: " + error for error in errors))
        return 1
    print("PASS: no prohibited bot/agent authors, committers, or co-author trailers")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except urllib.error.HTTPError as error:
        print(f"ERROR: GitHub API HTTP {error.code}: {error.reason}", file=sys.stderr)
        sys.exit(2)
    except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError) as error:
        print(f"ERROR: identity validation incomplete: {error}", file=sys.stderr)
        sys.exit(2)
