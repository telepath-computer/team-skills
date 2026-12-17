"""Used by the hc wrapper beside it: exit 2 with a message if `hc run <args>` would start a coding agent, else 0."""
import json, os, re, shlex, subprocess, sys

AGENTS = {"claude", "codex", "pi", "gemini", "opencode", "aider", "cursor-agent", "amp", "goose", "qwen", "crush", "droid"}
SHELLS = {"bash", "sh", "zsh", "dash", "fish"}
PREFIXES = {"env", "exec", "nohup", "command", "time", "nice", "stdbuf", "timeout", "npx", "bunx", "pnpx", "node", "bun", "deno"}
VALUE_OPTIONS = {"--name", "--cwd", "--on", "--label", "--parent", "--timeout"}
KIND = {"claude": "claude", "codex": "codex", "pi": "pi"}


def agent_in_command(tokens):
    i = 0
    while i < len(tokens) and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[i])):
        i += 1
    while i < len(tokens) and os.path.basename(tokens[i]) in PREFIXES:
        if os.path.basename(tokens[i]) == "command" and i + 1 < len(tokens) and tokens[i + 1] in {"-v", "-V"}:
            return None  # `command -v codex` looks codex up; it does not start it
        i += 1
        while i < len(tokens) and (tokens[i].startswith("-") or "=" in tokens[i] or tokens[i].isdigit()):
            i += 1
    if i >= len(tokens):
        return None
    prog = os.path.basename(tokens[i])
    if prog in AGENTS:
        return prog
    if prog in SHELLS:
        for j in range(i + 1, len(tokens) - 1):
            if tokens[j].startswith("-") and "c" in tokens[j].lstrip("-"):
                return agent_in_string(tokens[j + 1])
    return None


def agent_in_string(text):
    for part in re.split(r"&&|\|\||[;|&\n()]", text):
        try:
            tokens = shlex.split(part)
        except ValueError:
            tokens = part.split()
        found = agent_in_command(tokens)
        if found:
            return found
    return None


def templates():
    try:
        out = subprocess.run([os.environ["HC_REAL"], "templates", "--json"], capture_output=True, text=True, timeout=5).stdout
        return {t.get("name") for t in json.loads(out).get("templates", []) if isinstance(t, dict)}
    except Exception:
        return set()


def main(args):
    i, want_json = 0, False
    while i < len(args):
        a = args[i]
        if a == "--":
            i += 1
            break
        if not a.startswith("-"):
            break
        name = a.split("=", 1)[0]
        want_json |= name == "--json"
        i += 2 if name in VALUE_OPTIONS and "=" not in a else 1
    rest = args[i:]
    if not rest:
        return 0  # a plain shell
    agent = agent_in_string(rest[0]) if len(rest) == 1 and re.search(r"\s|&&|;|\|", rest[0]) else agent_in_command(rest)
    what = agent
    if not agent and rest[0] in templates():
        what = f"template '{rest[0]}'"
    if not what:
        return 0
    kind = KIND.get(agent, "<kind>")
    message = (f"hc run: not starting {what} this way. An agent started with plain `hc run` misses the launch "
               f"settings supervision relies on (skip-permissions or --yolo, model, effort, Codex's --no-daemon) "
               f"and is not recorded as anyone's worker.")
    hint = (f"Start it with: supervisr dispatch <name> --kind {kind} --cwd <folder> --prompt \"<task>\". "
            f"`hc run` for builds, tests and servers is unaffected. To start an agent with plain `hc run` anyway, "
            f"accepting the above, put HC_RUN_AGENT_WITHOUT_DISPATCH=1 in front of that one command.")
    if want_json:
        print(json.dumps({"error": {"kind": "use_supervisr_dispatch", "message": message, "hint": hint}}))
    else:
        print(f"{message}\n{hint}", file=sys.stderr)
    return 2


sys.exit(main(sys.argv[1:]))
