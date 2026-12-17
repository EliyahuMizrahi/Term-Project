"""Shell subsystem (HW2, extended): fork/exec, process groups, job table, fg/bg/kill, reaping."""
import os
import shutil
import signal
import sys
import time

JOB_SIGNALS = (signal.SIGINT, signal.SIGQUIT, signal.SIGTSTP, signal.SIGTTIN, signal.SIGTTOU)


def spawn(args, pgid=0, stdin=None, stdout=None, stderr=None, foreground=False, ignore_stop=False):
    """fork + exec one program. pgid 0 = it leads a new process group. returns the child's pid."""
    sys.stdout.flush()  # otherwise the child inherits our unprinted output and prints it again
    sys.stderr.flush()
    pid = os.fork()
    if pid == 0:
        try:
            os.setpgid(0, pgid)
            if foreground:
                os.tcsetpgrp(0, os.getpgrp())  # SIGTTOU is still ignored here, so this can't stop us
            for target, fd in ((0, stdin), (1, stdout), (2, stderr)):
                if fd is not None:
                    os.dup2(fd, target)
            for sig in JOB_SIGNALS + (signal.SIGPIPE,):
                signal.signal(sig, signal.SIG_DFL)  # the shell ignores these, the program shouldn't
            if ignore_stop:
                signal.signal(signal.SIGTSTP, signal.SIG_IGN)
            if "/" not in args[0] and shutil.which(args[0]) is None:
                # check first: on WSL, PATH has Windows folders that fail with "permission denied"
                os.write(2, f"pysh: {args[0]}: command not found\n".encode())
                os._exit(127)
            os.execvp(args[0], args)
        except FileNotFoundError:
            os.write(2, f"pysh: {args[0]}: command not found\n".encode())
        except PermissionError:
            os.write(2, f"pysh: {args[0]}: permission denied\n".encode())
        except BaseException as e:
            os.write(2, f"pysh: {args[0]}: {e}\n".encode())
        os._exit(127)  # only reached if exec failed, without this the child keeps running the shell
    try:
        os.setpgid(pid, pgid or pid)  # set from both sides so it's done before anyone relies on it
    except OSError:
        pass  # the child already exec'd, so it already set its own group
    return pid


def describe(status):
    if os.WIFSIGNALED(status):
        try:
            return f"killed by {signal.Signals(os.WTERMSIG(status)).name}"
        except ValueError:
            return f"killed by signal {os.WTERMSIG(status)}"
    return f"exit {os.WEXITSTATUS(status)}"


def fmt(job_id, status, command):
    # pads the status so the command lines up: "[1]  Running    sleep 5"
    return f"[{job_id}]  {status}" + " " * max(2, 11 - len(status)) + command


class Job:
    def __init__(self, job_id, pid, command):
        self.id = job_id
        self.pid = pid  # also its process group id, spawn makes every job a group leader
        self.command = command
        self.status = "Running"  # Running or Stopped, finished jobs leave the table
        self.started = time.time()


class JobControl:
    """The shell's job table. Only the main thread touches it, so it needs no lock."""

    def __init__(self, storage):
        self.storage = storage
        self.jobs = {}  # job id -> Job
        self.interactive = os.isatty(0)
        self.shell_pgid = os.getpgrp()

    def setup(self):
        for sig in JOB_SIGNALS:
            signal.signal(sig, signal.SIG_IGN)  # ctrl-c / ctrl-z hit the foreground job, never the shell
        if self.interactive:
            try:
                os.setpgid(0, 0)
            except OSError:
                pass  # already a group leader
            self.shell_pgid = os.getpgrp()
            self.give_terminal(self.shell_pgid)

    def give_terminal(self, pgid):
        if self.interactive:
            try:
                os.tcsetpgrp(0, pgid)
            except OSError:
                pass  # that group is already gone

    def take_terminal(self):
        self.give_terminal(self.shell_pgid)

    def run(self, args, command, background):
        if background:
            devnull = os.open(os.devnull, os.O_RDONLY)  # background jobs never read the keyboard
            try:
                pid = spawn(args, stdin=devnull)
            finally:
                os.close(devnull)
            job = self._add(pid, command)
            print(f"[{job.id}] {pid} {command}")
        else:
            pid = spawn(args, foreground=self.interactive)
            self.give_terminal(pid)
            self.wait_foreground(pid, command)

    def wait_foreground(self, pid, command, job=None):
        try:
            _, status = os.waitpid(pid, os.WUNTRACED)  # WUNTRACED: also return when it's stopped (ctrl-z)
        except ChildProcessError:
            status = 0
        self.take_terminal()
        if os.WIFSTOPPED(status):
            if job is None:
                job = self._add(pid, command)
            job.status = "Stopped"
            print(f"\n{fmt(job.id, 'Stopped', job.command)}")
            return
        if os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGINT:
            print()
        if job is not None:
            self._finish(job, status, quiet=True)

    def reap(self):
        # runs before every prompt and every command. only waits on our own job pids,
        # so it never steals the exit status of a scheduler or pipeline child
        for job in list(self.jobs.values()):
            try:
                pid, status = os.waitpid(job.pid, os.WNOHANG | os.WUNTRACED | os.WCONTINUED)
            except ChildProcessError:
                pid, status = job.pid, 0
            if pid == 0:
                continue
            if os.WIFSTOPPED(status):
                job.status = "Stopped"
            elif os.WIFCONTINUED(status):
                job.status = "Running"
            else:
                self._finish(job, status)

    def _add(self, pid, command):
        job_id = max(self.jobs, default=0) + 1
        self.jobs[job_id] = Job(job_id, pid, command)
        return self.jobs[job_id]

    def _finish(self, job, status, quiet=False):
        del self.jobs[job.id]
        if not quiet:
            print(fmt(job.id, "Terminated" if os.WIFSIGNALED(status) else "Done", job.command))
        elapsed = time.time() - job.started
        self.storage.log_job(f"shell  [{job.id}] pid {job.pid}  {job.command}  {describe(status)}  {elapsed:.2f}s")

    def lookup(self, args, cmd):
        # "fg", "fg 2" and "fg %2" all work, no number means the newest job
        if len(args) < 2:
            if not self.jobs:
                print(f"pysh: {cmd}: no current job")
                return None
            return self.jobs[max(self.jobs)]
        try:
            job_id = int(args[1].lstrip("%"))
        except ValueError:
            print(f"pysh: {cmd}: {args[1]}: invalid job id")
            return None
        job = self.jobs.get(job_id)
        if job is None:
            print(f"pysh: {cmd}: {args[1]}: no such job")
        return job

    def list_jobs(self):
        for job_id in sorted(self.jobs):
            job = self.jobs[job_id]
            print(fmt(job_id, job.status, job.command))

    def fg(self, args):
        job = self.lookup(args, "fg")
        if job is None:
            return
        print(job.command)
        self.give_terminal(job.pid)
        if job.status == "Stopped":
            try:
                os.killpg(job.pid, signal.SIGCONT)
            except ProcessLookupError:
                pass
            job.status = "Running"
        self.wait_foreground(job.pid, job.command, job)

    def bg(self, args):
        job = self.lookup(args, "bg")
        if job is None:
            return
        if job.status != "Stopped":
            print(f"pysh: bg: job {job.id} is already running")
            return
        try:
            os.killpg(job.pid, signal.SIGCONT)
        except ProcessLookupError:
            pass
        job.status = "Running"
        print(f"[{job.id}] {job.command} &")

    def kill(self, args):
        job = self.lookup(args, "kill")
        if job is not None:
            self._finish(job, self._terminate(job))

    def _terminate(self, job):
        try:
            os.killpg(job.pid, signal.SIGTERM)
            os.killpg(job.pid, signal.SIGCONT)  # a stopped job only acts on SIGTERM once it runs again
        except ProcessLookupError:
            pass
        deadline = time.time() + 2
        while True:
            try:
                pid, status = os.waitpid(job.pid, os.WNOHANG)  # reap it right away, no zombie
            except ChildProcessError:
                return 0
            if pid:
                return status
            if time.time() > deadline:  # it ignored SIGTERM
                try:
                    os.killpg(job.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                return os.waitpid(job.pid, 0)[1]
            time.sleep(0.01)

    def hangup_all(self):
        # on exit: don't leave background jobs running with nobody to reap them
        for job in list(self.jobs.values()):
            self._finish(job, self._terminate(job), quiet=True)
