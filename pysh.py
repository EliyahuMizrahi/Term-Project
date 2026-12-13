#!/usr/bin/env python3
"""PyShell OS: one shell, five subsystems. Run: python3 pysh.py   (Linux / WSL only)"""
import argparse
import os
import shlex
import sys
import warnings

import memstat
from allocator import AllocError
from arena import Arena
from jobctl import JobControl
from pipeline import run_pipeline
from scheduler import Scheduler, POLICIES, report
from storage import Storage

warnings.filterwarnings("ignore", message=".*fork.*")  # workers fork and exec right away, that's safe

HISTORY = "/history"
ALIASES = "/aliases"
HISTORY_KEEP = 500
DEFAULT_IMAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pyshell.img")

HELP = """PyShell OS builtins (anything else runs as a normal program)
shell        cmd &    jobs    fg [n]    bg [n]    kill [n]    cd [dir]    exit
             cmd1 | cmd2                  one pipe, goes through the producer-consumer buffer
             alias [name=value]   unalias name   history [n]
scheduling   submit [-p prio] cmd args    queue a job (lower prio number runs first, default 5)
             policy [fcfs|rr|priority] [quantum]    workers [n]    queue    schedule
memory       memstat                      /proc numbers for every job + the pipeline arena
             mempolicy first|best|worst   memmap
files        fsstat    fs ls|cat|stat|mkdir|write|rm /path ...    (the toy FS in pyshell.img)"""


def parse(line):
    """Returns (stages, background). stages is a list of argv lists, at most two."""
    lex = shlex.shlex(line, posix=True, punctuation_chars="|&")
    lex.whitespace_split = True
    tokens = list(lex)
    background = bool(tokens) and tokens[-1] == "&"
    if background:
        tokens.pop()
    stages = [[]]
    for tok in tokens:
        if tok == "|":
            stages.append([])
        elif set(tok) <= set("|&"):
            raise ValueError(f"'{tok}' is not supported")
        else:
            stages[-1].append(tok)
    if len(stages) > 2:
        raise ValueError("only one | per line is supported")
    if len(stages) == 2 and not all(stages):
        raise ValueError("empty command next to |")
    return [s for s in stages if s], background


class Shell:
    def __init__(self, image):
        self.storage = Storage(image)
        self.jobs = JobControl(self.storage)
        self.sched = Scheduler(self.storage)
        self.arena = Arena()
        self.aliases = {}
        for line in self.storage.read_text(ALIASES).splitlines():
            name, eq, value = line.partition("=")
            if eq:
                self.aliases[name] = value
        self.builtins = {
            "exit": lambda a: False, "help": lambda a: print(HELP), "cd": self.b_cd,
            "jobs": lambda a: self.jobs.list_jobs(), "fg": self.jobs.fg, "bg": self.jobs.bg,
            "kill": self.jobs.kill, "history": self.b_history, "alias": self.b_alias,
            "unalias": self.b_unalias, "submit": self.b_submit, "policy": self.b_policy,
            "workers": self.b_workers, "queue": self.b_queue, "schedule": self.b_schedule,
            "memstat": self.b_memstat, "mempolicy": self.b_mempolicy,
            "memmap": lambda a: print(self.arena.memory_map()),
            "fsstat": lambda a: print(self.storage.fsstat()), "fs": self.b_fs,
        }

    def expand_alias(self, line):
        parts = line.split(maxsplit=1)
        if parts and parts[0] in self.aliases:
            return self.aliases[parts[0]] + (" " + parts[1] if len(parts) > 1 else "")
        return line

    def execute(self, line):
        """Runs one line. Returns False when the shell should exit."""
        raw = line.strip()
        if not raw:
            return True
        self.storage.append_line(HISTORY, raw, keep=HISTORY_KEEP)
        line = self.expand_alias(raw)
        try:
            stages, background = parse(line)
        except ValueError as e:  # unclosed quote, ||, &&, two pipes
            print(f"pysh: parse error: {e}")
            return True
        if not stages:
            return True
        if len(stages) == 2:
            if background:
                print("pysh: background pipelines are not supported")
            else:
                run_pipeline(stages[0], stages[1], self.arena, self.jobs)
            return True
        args = stages[0]
        if args[0] in self.builtins:
            return self.builtins[args[0]](args) is not False
        self.jobs.run(args, line.strip().rstrip("&").strip(), background)
        return True

    def b_cd(self, args):
        target = os.path.expanduser(args[1]) if len(args) > 1 else os.environ.get("HOME", "/")
        try:
            os.chdir(target)  # has to run in the shell itself, a child would only change its own directory
        except OSError as e:
            print(f"pysh: cd: {target}: {e.strerror}")

    def b_history(self, args):
        lines = self.storage.read_text(HISTORY).splitlines()
        n = len(lines)
        if len(args) > 1 and args[1].isdigit():
            n = min(n, int(args[1]))
        for i, text in enumerate(lines[len(lines) - n:], len(lines) - n + 1):
            print(f"{i:>5}  {text}")

    def b_alias(self, args):
        if len(args) == 1:
            for name in sorted(self.aliases):
                print(f"alias {name}='{self.aliases[name]}'")
            return
        for arg in args[1:]:
            name, eq, value = arg.partition("=")
            if not eq:
                if name in self.aliases:
                    print(f"alias {name}='{self.aliases[name]}'")
                else:
                    print(f"pysh: alias: {name}: not found")
            elif not name or any(c in name for c in " /|&="):
                print(f"pysh: alias: invalid name '{name}'")
            else:
                self.aliases[name] = value
        self._save_aliases()

    def b_unalias(self, args):
        for name in args[1:]:
            if self.aliases.pop(name, None) is None:
                print(f"pysh: unalias: {name}: not found")
        self._save_aliases()

    def _save_aliases(self):
        self.storage.write_text(ALIASES, "".join(f"{n}={v}\n" for n, v in sorted(self.aliases.items())))

    def b_submit(self, args):
        rest, prio = args[1:], 5
        if len(rest) >= 2 and rest[0] == "-p":
            try:
                prio = int(rest[1])
            except ValueError:
                print("pysh: submit: priority must be an integer")
                return
            rest = rest[2:]
        if not rest:
            print("usage: submit [-p prio] command [args]")
            return
        job = self.sched.submit(rest, " ".join(rest), prio)
        print(f"#{job.id} queued   prio {prio}   {job.command}")

    def b_policy(self, args):
        if len(args) > 1:
            policy = args[1].lower()
            if policy not in POLICIES:
                print(f"pysh: policy: use one of {', '.join(POLICIES)}")
                return
            if len(args) > 2:
                try:
                    quantum = float(args[2])
                    assert quantum > 0
                except (ValueError, AssertionError):
                    print("pysh: policy: quantum must be a positive number of seconds")
                    return
                self.sched.quantum = quantum
            self.sched.policy = policy
        q = f"   quantum {self.sched.quantum}s" if self.sched.policy == "rr" else ""
        print(f"policy {self.sched.policy}{q}")

    def b_workers(self, args):
        if len(args) > 1:
            if not args[1].isdigit() or not 1 <= int(args[1]) <= 16:
                print("pysh: workers: use a number from 1 to 16")
                return
            self.sched.workers = int(args[1])
        print(f"workers {self.sched.workers}")

    def b_queue(self, args):
        waiting = self.sched.queue.snapshot()
        if not waiting:
            print("queue empty")
        for job in waiting:
            print(f"#{job.id}   prio {job.prio}   {job.command}")

    def b_schedule(self, args):
        results = self.sched.run()
        if results is None:
            print("pysh: schedule: queue is empty, submit something first")
        elif results:
            print(report(results, self.sched.policy, self.sched.workers, self.sched.quantum))

    def b_memstat(self, args):
        rows = [("pysh", os.getpid(), "pysh (this shell)")]
        rows += [(f"[{j.id}]", j.pid, j.command) for j in self.jobs.jobs.values()]
        print(memstat.report(rows))
        print(self.arena.report())

    def b_mempolicy(self, args):
        try:
            print(f"arena policy: {self.arena.set_policy(args[1].lower() if len(args) > 1 else '')}")
        except AllocError as e:
            print(f"pysh: mempolicy: {e}")

    def b_fs(self, args):
        if len(args) < 2:
            print("usage: fs ls|cat|stat|mkdir|write|rm /path [text]")
            return
        out = self.storage.command(" ".join(args[1:]))
        if out:
            print(out)


def main():
    ap = argparse.ArgumentParser(description="PyShell OS")
    ap.add_argument("--image", default=DEFAULT_IMAGE, help="toy FS disk image (default pyshell.img next to pysh.py)")
    image = ap.parse_args().image
    sys.stdout.reconfigure(line_buffering=True)  # keeps our output in order with the children's

    shell = Shell(image)
    shell.jobs.setup()
    if shell.storage.warning:
        print(f"pysh: {shell.storage.warning}")
    if shell.jobs.interactive:
        try:
            import readline  # arrow keys, and up-arrow reaches the history saved in the toy FS
            for text in shell.storage.read_text(HISTORY).splitlines():
                readline.add_history(text)
        except ImportError:
            pass
        print("PyShell OS - type help for commands")

    while True:
        shell.jobs.reap()
        try:
            if shell.jobs.interactive:
                line = input("pysh> ")
            else:  # reading a script (like demo.sh): echo each line so the output reads like a session
                line = sys.stdin.readline()
                if not line:
                    raise EOFError
                print(f"pysh> {line.rstrip()}")
        except EOFError:  # ctrl-d, same as exit
            print()
            break
        shell.jobs.reap()  # again right before running, so nothing sits as a zombie while you type
        if not shell.execute(line):
            break
    shell.jobs.hangup_all()


if __name__ == "__main__":
    main()
