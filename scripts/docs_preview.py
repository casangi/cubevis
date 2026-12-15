#!/usr/bin/env python3
"""Create or update the documentation preview of a development branch.

The documentation workflow (``.github/workflows/docs.yml``) builds a preview
of every ``docs-*`` branch at::

    https://casangi.github.io/cubevis/dev/docs-<branch>/

This script makes the remote's ``docs-<branch>`` the very same commit as the
remote's ``<branch>`` -- what has been pushed, nothing else -- so the preview
shows that branch's documentation as it is.  It never checks anything out and
never touches your working tree: it pushes a commit that is already on the
remote to the preview branch's name.

Usage::

    python scripts/docs_preview.py [BRANCH]          # create or update
    python scripts/docs_preview.py --delete [BRANCH] # remove the preview
    python scripts/docs_preview.py --url [BRANCH]    # print the preview's address

BRANCH defaults to the branch checked out.  Options: ``--dry-run`` (say what
would be done, change nothing), ``--yes`` (do not ask before pushing; errors
still stop it), ``--remote R`` (default ``origin``), ``--name NAME`` (the
preview branch; default ``docs-BRANCH``), ``--discard`` (allow throwing away
commits that are only on the preview branch, which are listed first).

Refused, with the reason and what to do instead:

* not in a git repository; a detached HEAD; an unknown remote;
* BRANCH ``main`` / ``master`` / ``gh-pages``, or a ``docs-*`` branch itself;
* BRANCH not on the remote, or your local BRANCH ahead of it or diverged
  from it (push or pull first: the preview is of what is pushed);
* a preview name that is not ``docs-*`` or not a valid branch name;
* commits on the preview branch that BRANCH does not have, unless
  ``--discard``.  Commits BRANCH had before a rebase or an amend are not
  counted, as far as this clone's reflogs remember them;
* the preview branch changed on the remote while this ran (the push leases
  the exact commit it saw);
* no terminal to ask on, without ``--yes``.

Warned about, not refused: uncommitted changes (not in the preview), and
your local BRANCH behind the remote (the preview uses the remote's).

A local branch named like the preview follows the remote one, unless it is
checked out somewhere or has commits of its own (then it is left alone, and
the script says how to update it).

Exit status: 0 done (or nothing to do), 1 refused or failed, 2 usage.
Standard library only; needs git.  Tests: ``scripts/test_docs_preview.py``.
"""

import argparse
import re
import shutil
import subprocess
import sys

SITE = "https://casangi.github.io/cubevis/dev/"
ACTIONS = "https://github.com/casangi/cubevis/actions/workflows/docs.yml"
NOT_PREVIEWED = {"main": "it is published as the latest documentation already",
                 "master": "it is published as the latest documentation already",
                 "gh-pages": "it is the published site itself"}


class Refused(Exception):
    """A check failed: the message says why, and what to do."""


class Git:
    def __init__(self, cwd=None):
        self.cwd = cwd

    def run(self, *args, check=True):
        p = subprocess.run(["git", *args], cwd=self.cwd, capture_output=True, text=True)
        if check and p.returncode != 0:
            raise Refused(f"git {' '.join(args)} failed: {p.stderr.strip() or p.stdout.strip()}")
        return p

    def out(self, *args):
        return self.run(*args).stdout.strip()

    def ok(self, *args):
        return self.run(*args, check=False).returncode == 0

    def lines(self, *args):
        return [ln for ln in self.out(*args).splitlines() if ln.strip()]


def preview_url(name):
    """As docs/publish_site.py names the directory (dev_dir)."""
    return SITE + re.sub(r"[^A-Za-z0-9._-]", "-", name) + "/"


def main(argv=None, *, cwd=None, out=print, err=None, ask=None, isatty=None):
    """The command; the keywords are for the tests (a repository directory,
    where messages go, and the answer to the question)."""
    err = err or (lambda m: print(m, file=sys.stderr))
    ask = ask or input
    isatty = sys.stdin.isatty() if isatty is None else isatty

    ap = argparse.ArgumentParser(prog="docs_preview.py",
                                 description="Create, update or delete the documentation "
                                             "preview (docs-BRANCH) of a development branch.")
    ap.add_argument("branch", nargs="?", help="the development branch (default: the one checked out)")
    ap.add_argument("-n", "--dry-run", action="store_true", help="say what would be done; change nothing")
    ap.add_argument("-y", "--yes", action="store_true", help="do not ask before pushing")
    ap.add_argument("-r", "--remote", default="origin", help="the remote (default: origin)")
    ap.add_argument("--name", help="the preview branch (default: docs-BRANCH)")
    ap.add_argument("--discard", action="store_true",
                    help="allow throwing away commits that are only on the preview branch")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--delete", action="store_true", help="delete the preview branch (removes the preview)")
    mode.add_argument("--url", action="store_true",
                      help="print the preview's address and stop (changes nothing)")
    args = ap.parse_args(argv)

    try:
        return _run(args, Git(cwd), out, err, ask, isatty)
    except Refused as exc:
        err(f"docs_preview: error: {exc}")
        return 1


def _run(a, git, out, err, ask, isatty):
    warn = lambda m: err(f"docs_preview: warning: {m}")      # noqa: E731

    # ------------------------------------------------------------ repository
    if shutil.which("git") is None:
        raise Refused("git is not installed")
    if not git.ok("rev-parse", "--is-inside-work-tree"):
        raise Refused("not inside a git repository")

    # ------------------------------------------------------------ branches
    current = git.run("symbolic-ref", "--quiet", "--short", "HEAD", check=False).stdout.strip()
    branch = a.branch or current
    if not branch:
        raise Refused("HEAD is detached: check out the development branch, or name it "
                      "(docs_preview.py BRANCH)")
    if not git.ok("check-ref-format", "--branch", branch):
        raise Refused(f"'{branch}' is not a valid branch name")
    if branch in NOT_PREVIEWED:
        raise Refused(f"'{branch}': {NOT_PREVIEWED[branch]}; previews are for development branches")
    if branch.startswith("docs-"):
        raise Refused(f"'{branch}' is a preview branch; name the development branch it previews")
    name = a.name or f"docs-{branch}"
    if not git.ok("check-ref-format", "--branch", name):
        raise Refused(f"'{name}' is not a valid branch name")
    if not name.startswith("docs-"):
        raise Refused(f"the preview branch must be named docs-...; '{name}' would not be built")

    if a.url:
        # only the address: no fetch, no push (the preview may not exist yet)
        out(preview_url(name))
        return 0

    if not git.ok("remote", "get-url", a.remote):
        raise Refused(f"no remote named '{a.remote}' (git remote -v lists them)")
    url = git.out("remote", "get-url", a.remote)
    if "casangi/cubevis" not in url:
        warn(f"remote '{a.remote}' is {url}, not casangi/cubevis: the preview is published "
             "wherever that repository's own workflow publishes")

    out(f"Fetching {a.remote} ...")
    tracking = f"refs/remotes/{a.remote}/{branch}"
    if not git.ok("fetch", "--quiet", a.remote, f"+refs/heads/{branch}:{tracking}"):
        raise Refused(f"'{branch}' is not on {a.remote}: push it first (git push -u {a.remote} {branch})")
    src = git.out("rev-parse", "--verify", f"{tracking}^{{commit}}")

    listed = git.out("ls-remote", "--heads", a.remote, f"refs/heads/{name}").split()
    old = listed[0] if listed else ""
    if old:
        git.run("fetch", "--quiet", a.remote, f"+refs/heads/{name}:refs/remotes/{a.remote}/{name}")

    if git.ok("show-ref", "--verify", "--quiet", f"refs/heads/{branch}"):
        local = git.out("rev-parse", f"refs/heads/{branch}")
        if local != src:
            ahead = int(git.out("rev-list", "--count", f"{src}..{local}"))
            behind = int(git.out("rev-list", "--count", f"{local}..{src}"))
            if ahead and behind:
                raise Refused(f"your {branch} and {a.remote}/{branch} have diverged ({ahead} and "
                              f"{behind} commits): pull and push first, so the preview is of what you mean")
            if ahead:
                raise Refused(f"your {branch} has {ahead} commit(s) not pushed to {a.remote}: push first "
                              f"(git push {a.remote} {branch}); the preview is of what is pushed")
            warn(f"your {branch} is {behind} commit(s) behind {a.remote}/{branch}; the preview "
                 f"uses {a.remote}/{branch}, which has them")
    if current == branch and not git.ok("diff", "--quiet", "HEAD", "--"):
        warn("you have uncommitted changes; they are not in the preview "
             "(commit and push them first if they should be)")

    def short(c):
        return git.out("rev-parse", "--short", c)

    def subject(c):
        return git.out("log", "-1", "--format=%s", c)

    def seen_on_branch():
        """Commits BRANCH (or its remote copy) once was, by this clone's reflogs:
        a rebase or an amend leaves them behind on the preview, and they are
        not anyone's work to lose."""
        seen = set()
        for ref in (tracking, f"refs/heads/{branch}"):
            p = git.run("reflog", "--format=%H", ref, check=False)
            if p.returncode == 0:
                seen.update(ln.strip() for ln in p.stdout.splitlines() if ln.strip())
        return sorted(seen)

    def only_on(tip):
        """Commits of *tip* that BRANCH does not have (nor had), newest first."""
        if not tip:
            return []
        return git.lines("rev-list", tip, "--not", src, *seen_on_branch())

    def listing(commits, indent):
        for c in commits:
            out(f"{indent}{short(c)} {subject(c)}")

    url = preview_url(name)

    def confirm(question):
        if a.dry_run:
            out("(dry run: nothing changed)")
            return False
        if a.yes:
            return True
        if not isatty:
            raise Refused("no terminal to ask on: run with --yes to go ahead without asking")
        if ask(f"{question} [y/N] ").strip().lower() in ("y", "yes"):
            return True
        out("Nothing changed.")
        raise SystemExit(1)

    def pushed_is(expected):
        now = git.out("ls-remote", "--heads", a.remote, f"refs/heads/{name}").split()
        return (now[0] if now else "") == expected

    # ------------------------------------------------------------ --delete
    if a.delete:
        if not old:
            out(f"{a.remote} has no branch {name}: nothing to delete.")
            return 0
        lost = only_on(old)
        out("")
        out(f"Delete {a.remote}/{name} ({short(old)} {subject(old)})")
        out(f"  which removes the preview {url}")
        if lost:
            out(f"  {name} has {len(lost)} commit(s) that {branch} does not have; they are deleted with it:")
            listing(lost, "    ")
            if not a.discard:
                raise Refused(f"refusing to delete commits that are only on {name}: "
                              "run again with --discard if they should go")
        if not confirm(f"Delete {a.remote}/{name}?"):
            return 0
        if not git.ok("push", "--quiet", f"--force-with-lease=refs/heads/{name}:{old}",
                      a.remote, f":refs/heads/{name}"):
            raise Refused(f"the delete was refused ({name} changed on {a.remote} since this looked: "
                          "run again to see what is there)")
        if not pushed_is(""):
            raise Refused(f"{a.remote}/{name} is still there after the delete: check it by hand")
        git.run("update-ref", "-d", f"refs/remotes/{a.remote}/{name}", check=False)
        out(f"Deleted {a.remote}/{name}; the workflow removes its preview.")
        return 0

    # ------------------------------------------------------------ create / update
    if old == src:
        out(f"{a.remote}/{name} is already {a.remote}/{branch} ({short(src)} {subject(src)}): nothing to push.")
        out(f"Preview: {url}")
        out(f"To build it again anyway: gh workflow run docs.yml --ref {name}   (or Run workflow on {ACTIONS})")
        return 0

    out("")
    out(f"Preview branch:  {a.remote}/{name}")
    out(f"Development:     {a.remote}/{branch}  {short(src)}  {subject(src)}")
    replaced = False
    if not old:
        out(f"Action:          create {name} at that commit")
    elif git.ok("merge-base", "--is-ancestor", old, src):
        n = git.out("rev-list", "--count", f"{old}..{src}")
        out(f"Action:          move {name} forward {n} commit(s), from {short(old)}")
    else:
        replaced = True
        out(f"Action:          move {name} from {short(old)} to {short(src)} (not a fast-forward)")
        lost = only_on(old)
        if lost:
            out(f"                 {name} has {len(lost)} commit(s) that {branch} does not have; "
                "they would be lost:")
            listing(lost, "                   ")
            if not a.discard:
                raise Refused(f"refusing to throw away commits that are only on {name}: put them on "
                              f"{branch} (git cherry-pick), or run again with --discard if they should go")
    out(f"Preview:         {url}")
    if not confirm("Push?"):
        return 0

    # an empty expected value: the branch must not exist yet
    lease = f"refs/heads/{name}:{old}"
    if not git.ok("push", "--quiet", f"--force-with-lease={lease}", a.remote, f"{src}:refs/heads/{name}"):
        raise Refused(f"the push was refused ({name} changed on {a.remote} since this looked: "
                      "run again to see what is there)")
    if not pushed_is(src):
        raise Refused(f"after the push {a.remote}/{name} is not {short(src)}: check it by hand")
    git.run("update-ref", f"refs/remotes/{a.remote}/{name}", src)

    # a local branch of that name follows, unless checked out or with its own commits
    if git.ok("show-ref", "--verify", "--quiet", f"refs/heads/{name}"):
        checked_out = f"branch refs/heads/{name}" in git.out("worktree", "list", "--porcelain").splitlines()
        if checked_out:
            warn(f"your local {name} is checked out, so it was left as it is; to match: "
                 f"git checkout {name} && git reset --hard {a.remote}/{name}")
        elif only_on(f"refs/heads/{name}"):
            warn(f"your local {name} has commits {branch} does not; it was left as it is "
                 f"(git log {a.remote}/{branch}..{name} shows them)")
        else:
            git.run("branch", "--quiet", "-f", name, src)
            out(f"Your local {name} now matches.")

    out(f"Pushed: {a.remote}/{name} is {short(src)}{' (replaced)' if replaced else ''}.")
    out(f"The preview builds in a minute or two: {url}")
    out(f"  (progress: {ACTIONS}).  The workflow runs when the push changes the")
    out("  documentation or the sources it includes; otherwise the preview is already")
    out(f"  current, or: gh workflow run docs.yml --ref {name}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrupted; nothing changed after the last message.", file=sys.stderr)
        sys.exit(1)
