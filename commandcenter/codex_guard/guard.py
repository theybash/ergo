"""Stands in front of gh and git for a Codex agent, because Codex has no Claude deny rules.

A Claude agent's .claude/settings.json denies commands by prefix, like Bash(gh pr merge:*). Codex
reads none of that file. The daemon passes the gh and git prefixes in ERGO_GUARD_DENY, and puts
this folder first on PATH, so `gh` and `git` land here first. A denied command is refused; the
rest run the real binary.

For git it also holds the pre-push hook in place: GIT_CONFIG_GLOBAL must still be the value the
settings gave, and no hook may be skipped or moved. This is a guard, not a lock: an agent that
calls /usr/bin/git by its full path goes around it, as one does around Claude's prefix rules.
"""

import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")
FIELD_FLAGS = ("-f", "-F", "--field", "--raw-field", "--input")


def refuse(why):
    sys.stderr.write(f"Ergo guard: {why}. Ask your parent or the owner.\n")
    sys.exit(126)


def denied(line, deny):
    for p in deny:
        if line == p or line.startswith(p + " ") or (p.endswith("=") and line.startswith(p)):
            return p
    return None


def api_method(args):
    """The HTTP method a `gh api` call will use. Fields with no method make it a POST."""
    for i, a in enumerate(args):
        if a in ("-X", "--method") and i + 1 < len(args):
            return args[i + 1].upper()
        if a.startswith("--method="):
            return a.split("=", 1)[1].upper()
        if a.startswith("-X") and len(a) > 2:
            return a[2:].upper()
    if any(a in FIELD_FLAGS or a.startswith(("--field=", "--raw-field=", "--input="))
           for a in args):
        return "POST"
    return "GET"


# gh flags that take a value, so a flag placed between the words ("gh pr --repo o/r merge") is
# taken out with its value before the deny list is matched.
GH_VALUE_FLAGS = ("-R", "--repo", "--hostname")


def gh_words(args):
    out, skip = [], False
    for a in args:
        if skip:
            skip = False
            continue
        if a in GH_VALUE_FLAGS:
            skip = True
            continue
        if a.startswith("-"):
            continue
        out.append(a)
    return out


def check(tool, args, environ):
    """None when the command may run, or the reason it may not."""
    deny = json.loads(environ.get("ERGO_GUARD_DENY") or "[]")
    line = " ".join([tool] + args)
    hit = denied(line, deny)
    if not hit and tool == "gh":
        hit = denied(" ".join([tool] + gh_words(args)), deny)
    if hit:
        return f"'{hit}' is denied in this agent's .claude/settings.json"
    # An alias is a denied command under another name: "gh alias set mm 'pr merge'", then "gh mm".
    if tool == "gh" and gh_words(args)[:2] == ["alias", "set"] and deny:
        return "gh aliases cannot be made here, since one can rename a denied command"
    if tool == "gh" and args[:1] == ["api"]:
        method = api_method(args[1:])
        if method in WRITE_METHODS and any(p.startswith(f"gh api -X {method}") or
                                           p.startswith(f"gh api --method {method}") for p in deny):
            return f"gh api {method} is denied in this agent's .claude/settings.json"
    if tool == "git":
        want = environ.get("ERGO_GUARD_GITCONFIG")
        if want and environ.get("GIT_CONFIG_GLOBAL") != want:
            return "GIT_CONFIG_GLOBAL was changed, so the pre-push hook would not run"
        # Config given in the environment wins over the file: GIT_CONFIG_COUNT=1
        # GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/tmp git push skipped the hook.
        if want and (environ.get("GIT_CONFIG_COUNT") or environ.get("GIT_CONFIG_PARAMETERS")):
            return "git config from the environment is refused, since it can move the hooks"
        low = [a.lower() for a in args]
        if want and ("--no-verify" in low or any("core.hookspath" in a for a in low)):
            return "git hooks cannot be skipped or moved"
    return None


def main():
    tool, args = sys.argv[1], sys.argv[2:]
    why = check(tool, args, os.environ)
    if why:
        refuse(why)
    path = os.pathsep.join(d for d in os.environ.get("PATH", "").split(os.pathsep)
                           if d and os.path.abspath(d) != HERE)
    real = shutil.which(tool, path=path)
    if not real:
        refuse(f"{tool} is not installed")
    os.execv(real, [tool] + args)


if __name__ == "__main__":
    main()
