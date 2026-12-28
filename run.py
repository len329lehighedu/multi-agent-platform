"""Start Module Foundry on macOS, Windows or Linux:  python3 run.py   (on Windows:  python run.py)

The first start makes the .venv folder, installs the packages and creates .env, where your API key goes. Later starts take
a second, and install again only when requirements.lock.txt changed, so after `git pull` the same command is enough.

    --port 8090    use another port (else PORT in .env, else 8080)
    --check        say what is ready and what is missing; changes nothing

Written for any Python, old ones included, so that a wrong version gets a plain message and not a syntax error:
standard library only, no f-strings, no annotations.
"""

from __future__ import print_function

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
NEEDED = (3, 12)  # scipy and contourpy in requirements.lock.txt have no builds for older versions
NEWEST = (3, 14)  # and numpy none for newer ones: pip then tries to compile it, which fails on most computers
NO_WAY_ROUND = ("numpy", "bokeh", "anthropic")  # blocked by the computer, these leave nothing to work with
KEYS = {"claude": "CLAUDE_API_KEY", "openai": "OPENAI_API_KEY"}
WINDOWS = sys.platform == "win32"


def path(*parts):
    return os.path.join(ROOT, *parts)


def say(text):
    try:
        print(text)
    except UnicodeEncodeError:  # a name or folder with accents, in a Windows terminal or log that has no such letters
        print(text.encode("ascii", "replace").decode("ascii"))
    sys.stdout.flush()  # before the output of the programs started here


def stop(text):
    say("\n" + text)
    sys.exit(1)


# -- what is there ---------------------------------------------------------------


def venv_python():
    return path(".venv", "Scripts", "python.exe") if WINDOWS else path(".venv", "bin", "python")


def ask(command):
    """The output of a short command, or None when it cannot run."""
    try:
        process = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment())
        output = process.communicate()[0]
    except (OSError, ValueError):
        return None
    return output.decode("utf-8", "replace").strip() if process.returncode == 0 else None


def version_of(python):
    """(3, 13) for an interpreter that runs, else None: a moved folder or a removed Python leaves a .venv that does not."""
    if not os.path.exists(python):
        return None
    answer = ask([python, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"])
    try:
        return tuple(int(part) for part in answer.split("."))
    except (AttributeError, ValueError):
        return None


def venv_ready():
    version = version_of(venv_python())
    return bool(version) and NEEDED <= version <= NEWEST


def other_python():
    """The name of a Python on this computer that fits, for the message to someone who started with another."""
    for minor in range(NEWEST[1], NEEDED[1] - 1, -1):
        command = ["py", "-3.%d" % minor] if WINDOWS else ["python3.%d" % minor]
        if ask(command + ["-c", "print(1)"]) == "1":
            return " ".join(command)
    return None


def python_problem():
    """Why this Python cannot make the environment, or None."""
    if NEEDED <= sys.version_info[:2] <= NEWEST:
        return None
    text = "Module Foundry needs Python %d.%d to %d.%d; this is Python %d.%d." % (NEEDED + NEWEST + tuple(sys.version_info[:2]))
    if sys.version_info[:2] > NEWEST:
        text += " It is too new: numpy is not ready for it."
    other = other_python()
    if other:
        return text + "\nYou have one that fits. Type:  " + other + " run.py"
    return text + "\nInstall Python %d.%d from https://www.python.org/downloads/ (it can stay beside the other one), open a new terminal, and run this again." % NEWEST


def lock_hash():
    with open(path("requirements.lock.txt"), "rb") as handle:  # line endings differ between systems, the packages do not
        return hashlib.sha256(handle.read().replace(b"\r\n", b"\n")).hexdigest()


def stamp():
    """Where the installed list is remembered: inside .venv, so it goes when the environment does."""
    return path(".venv", "module-foundry-packages.txt")


def packages_ready():
    try:
        with open(stamp()) as handle:
            return handle.read().strip() == lock_hash()
    except (IOError, OSError):
        return False


def settings():
    """What .env and the shell set, the shell first, as the platform itself reads them. Never print the values: keys are here."""
    found = {}
    try:
        with open(path(".env"), "rb") as handle:
            lines = handle.read().decode("utf-8-sig", "replace").splitlines()
    except (IOError, OSError):
        lines = []
    for line in lines:
        name, separator, value = line.strip().partition("=")
        name = name.strip()
        if name.startswith("export "):
            name = name[len("export "):].strip()
        if separator and not name.startswith("#"):
            value = value.strip()
            found[name] = value[1:-1] if value[:1] in ("'", '"') and value[-1:] == value[:1] else value.split(" #")[0].strip()
    found.update(os.environ)
    return found


def key_problem(values):
    """What to do to get live agents, or None when a key is there or none is wanted."""
    provider = values.get("MODULE_FOUNDRY_PROVIDER", "").strip().lower() or "replay"
    if provider not in KEYS or values.get(KEYS[provider], "").strip():
        return None
    return "no API key. Open %s in a text editor and put your key after %s=" % (path(".env"), KEYS[provider])


def port_taken(port):
    sock = socket.socket()
    try:
        if not WINDOWS:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        elif hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", port))
        return False
    except (OSError, socket.error):
        return True
    finally:
        sock.close()


def git_identity():
    """(is git installed, "Name <email>" as commits from this folder would carry it, or None)."""
    # On a Mac without the developer tools, /usr/bin/git exists only to open an install window: do not call it then.
    if (sys.platform == "darwin" and ask(["xcode-select", "-p"]) is None) or ask(["git", "--version"]) is None:
        return False, None
    name, email = ask(["git", "config", "user.name"]), ask(["git", "config", "user.email"])
    return True, "%s <%s>" % (name, email) if name and email else None


def environment():
    """For every program started here. UTF-8 because Windows would otherwise read and print in its own code page."""
    values = dict(os.environ)
    values["PYTHONUTF8"] = "1"
    values["PYTHONPATH"] = os.pathsep.join([path("src")] + [p for p in [values.get("PYTHONPATH")] if p])
    return values


# -- --check -----------------------------------------------------------------------


def check(port):
    """Print one line per item. 0 when the platform can start with live agents, 1 when something is left for the user."""
    values, todo = settings(), []

    def line(good, name, text, blocks=True):
        say("%-6s %-9s %s" % ("ready" if good else "to do" if blocks else "note", name, text))
        if blocks and not good:
            todo.append(name)

    ready = venv_ready()
    if ready:
        line(True, "Python", "%d.%d in .venv" % version_of(venv_python()))
    else:
        problem = python_problem()
        line(not problem, "Python", (problem or "%d.%d" % tuple(sys.version_info[:2])).replace("\n", " "))
    if ready and packages_ready():
        line(True, "packages", "installed, as listed in requirements.lock.txt")
        try:
            blocked = json.loads(ask([venv_python(), "-B", "-m", "module_platform.native"]) or "{}")
        except ValueError:
            blocked = {}
        for name in sorted(blocked):
            line(False, name, "installed, but this computer refuses to load it: %s   See \"When Windows blocks a file\" in docs/user-guide.md" % blocked[name], blocks=name in NO_WAY_ROUND)
        browser = ask([venv_python(), "-B", "-c", "from module_platform import visual; print(visual.available())"]) == "True"
        line(browser, "browser", "found, for the check after each build" if browser else
             "no Chrome, Edge or Chromium, so modules are built but not looked at. Install one, or run: "
             + os.path.relpath(venv_python(), ROOT) + " -m playwright install chromium", blocks=False)
    else:
        line(False, "packages", "the next start installs them (a few minutes, needs the internet)", blocks=False)
    if os.path.exists(path(".env")):
        problem = key_problem(values)
        wanted = values.get("MODULE_FOUNDRY_PROVIDER", "").strip().lower() or "replay"
        line(not problem, "API key", problem or ("set, for " + wanted if wanted in KEYS else "not needed: the recorded demo is chosen in .env"))
    else:
        line(False, "API key", "the next start creates .env; your key goes there")
    taken = port_taken(port)
    line(not taken, "port", "%d is %s" % (port, "in use. Is the platform already running? If not, choose another port with --port or PORT in .env" if taken else "free"))
    installed, identity = git_identity()
    if not installed:
        line(False, "git", "not installed; needed to work on a module with a team (GitHub Desktop alone is not enough): https://git-scm.com/downloads", blocks=False)
    elif not identity:
        line(False, "git", "installed, but it does not know who you are. Run: git config --global user.name \"Your Name\"   "
             "and: git config --global user.email you@example.com", blocks=False)
    else:
        line(True, "git", "commits carry the name " + identity)
    say("\n" + ("Something is left for you: " + ", ".join(todo) + "." if todo else "Nothing is left for you. Start with: %s run.py" % ("python" if WINDOWS else "python3")))
    return 1 if todo else 0


# -- start -------------------------------------------------------------------------


def has_pip():
    """Tries to add it when missing: Debian's Python makes environments without pip, and so does uv."""
    return ask([venv_python(), "-m", "pip", "--version"]) is not None or ask([venv_python(), "-m", "ensurepip"]) is not None


def make_venv():
    if venv_ready() and (packages_ready() or has_pip()):
        return
    problem = python_problem()
    if problem:
        stop(problem)
    again = os.path.isdir(path(".venv"))
    say("The .venv folder does not work with this computer's Python; making it again..." if again else "Making the .venv folder...")
    if subprocess.call([sys.executable, "-m", "venv"] + (["--clear"] if again else []) + [path(".venv")], cwd=ROOT) or not (venv_ready() and has_pip()):
        stop("Python could not make an environment (see above)."
             + ("\nOn Debian and Ubuntu run:  sudo apt install python%d.%d-venv   and then this again." % tuple(sys.version_info[:2])
                if sys.platform.startswith("linux") else ""))


def install():
    if packages_ready():
        return
    say("Installing the packages (a few minutes the first time)...")
    if subprocess.call([venv_python(), "-m", "pip", "install", "--disable-pip-version-check", "-r", path("requirements.lock.txt")],
                       cwd=ROOT, env=environment()):
        stop("The packages could not be installed (see above). Check the internet connection and run this again; it goes on where it stopped.")
    with open(stamp(), "w") as handle:
        handle.write(lock_hash() + "\n")


def make_env_file():
    if os.path.exists(path(".env")):
        return
    shutil.copyfile(path(".env.example"), path(".env"))
    if not WINDOWS:
        os.chmod(path(".env"), 0o600)  # it will hold a key
    say("Created .env")


def start(port):
    make_venv()
    install()
    make_env_file()
    problem = key_problem(settings())
    if problem:
        say("\nThere is " + problem + "\nthen stop this with Ctrl+C and start it again. Until then you see a free recorded demo.\n")
    values = environment()
    if port:
        values["PORT"] = str(port)
    command = [venv_python(), "-m", "module_platform"]
    if not WINDOWS:
        os.chdir(ROOT)
        os.execve(command[0], command, values)  # becomes the platform, so Ctrl+C, kill and a closed terminal reach it directly
    process = subprocess.Popen(command, cwd=ROOT, env=values)
    while True:
        try:
            return process.wait()
        except KeyboardInterrupt:
            continue  # Windows sends Ctrl+C to both: let the platform stop its previews first


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Set up and start Module Foundry.")
    parser.add_argument("--port", type=int, help="port to use (else PORT in .env, else 8080)")
    parser.add_argument("--check", action="store_true", help="say what is ready and what is missing; change nothing")
    options = parser.parse_args(arguments)
    if options.port is not None and not 0 < options.port < 65536:
        parser.error("--port must be between 1 and 65535")
    if options.check:
        written = settings().get("PORT", "").strip()
        return check(options.port or (int(written) if written.isdigit() else 8080))
    return start(options.port)


if __name__ == "__main__":
    sys.exit(main())
