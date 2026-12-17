"""Scheduling + concurrency subsystems (HW3 policies, HW4 producer-consumer, on real processes).

submit puts jobs on a shared JobQueue (the shell is the producer). schedule starts
worker threads (the consumers); each one picks the next job by policy, fork/execs it
and measures it. Round robin really stops and resumes the process with SIGSTOP/SIGCONT.
"""
import os
import signal
import tempfile
import threading
import time

from jobctl import spawn, describe
from storage import OUTPUT_MAX

POLICIES = ("fcfs", "rr", "priority")


class SchedJob:
    def __init__(self, job_id, args, command, prio):
        self.id = job_id
        self.args = args
        self.command = command
        self.prio = prio  # lower number runs first, like HW3
        self.pid = None
        self.out = None  # temp file that catches the job's output
        self.arrival = self.start = self.finish = None
        self.run_time = 0.0  # time it actually held a worker, summed over every slice
        self.status = 0
        self.worker = None

    @property
    def turnaround(self):
        return self.finish - self.arrival

    @property
    def wait(self):
        return max(0.0, self.turnaround - self.run_time)


class JobQueue:
    """Shared by the shell and every worker. One lock, one condition, nothing touched outside it."""

    def __init__(self):
        self.lock = threading.Lock()
        self.changed = threading.Condition(self.lock)
        self.ready = []
        self.running = 0  # jobs a worker holds right now, an RR job might still come back
        self.finished = []

    def put(self, job):
        with self.lock:
            self.ready.append(job)
            self.changed.notify()

    def start_batch(self, now):
        with self.lock:
            for job in self.ready:
                job.arrival = now
            self.finished = []
            return list(self.ready)

    def get(self, policy):
        """Next job by policy, or None once nothing is ready and nothing can come back."""
        with self.lock:
            while not self.ready and self.running:
                self.changed.wait()
            if not self.ready:
                return None
            if policy == "priority":
                job = min(self.ready, key=lambda j: (j.prio, j.id))  # ties go to the earlier submit
                self.ready.remove(job)
            else:
                job = self.ready.pop(0)  # fcfs and rr take the front, rr puts jobs back at the end
            self.running += 1
            return job

    def requeue(self, job):
        with self.lock:
            self.ready.append(job)
            self.running -= 1
            self.changed.notify_all()

    def done(self, job):
        with self.lock:
            self.finished.append(job)
            self.running -= 1
            self.changed.notify_all()

    def clear(self):
        with self.lock:
            dropped, self.ready = self.ready, []
            self.changed.notify_all()
            return dropped

    def snapshot(self):
        with self.lock:
            return list(self.ready)

    def take_finished(self):
        with self.lock:
            done, self.finished = self.finished, []
            return done


class Scheduler:
    def __init__(self, storage):
        self.storage = storage
        self.queue = JobQueue()
        self.policy = "fcfs"
        self.quantum = 0.5
        self.workers = 1
        self.next_id = 1  # only the main thread submits, so no lock needed
        self.active = set()  # pids that are alive, so ctrl-c can kill them
        self.active_lock = threading.Lock()

    def submit(self, args, command, prio):
        job = SchedJob(self.next_id, args, command, prio)
        self.next_id += 1
        self.queue.put(job)
        return job

    def run(self):
        """Runs everything queued, blocks until done. Returns the finished jobs, or None if empty."""
        if not self.queue.start_batch(time.time()):
            return None
        threads = [threading.Thread(target=self._worker, args=(i + 1,), daemon=True)
                   for i in range(self.workers)]
        for t in threads:
            t.start()
        old = signal.signal(signal.SIGINT, signal.default_int_handler)  # ctrl-c cancels the batch
        # poll with sleep instead of join: a ctrl-c that lands inside Thread.join can leave
        # the thread looking finished while it still runs (CPython bug)
        try:
            try:
                while any(t.is_alive() for t in threads):
                    time.sleep(0.05)
            except KeyboardInterrupt:
                print("\npysh: schedule: interrupted, killing the batch")
                self._cancel()
                while any(t.is_alive() for t in threads):
                    time.sleep(0.05)
        finally:
            signal.signal(signal.SIGINT, old)
        return self.queue.take_finished()

    def _worker(self, wid):
        while True:
            job = self.queue.get(self.policy)
            if job is None:
                return
            try:
                if self._run_slice(job, wid):
                    self._record(job)
                    self.queue.done(job)
                else:
                    self.queue.requeue(job)  # rr: quantum used up, back of the line
            except Exception as e:  # never leave a job "running", the other workers would wait forever
                job.finish = job.finish or time.time()
                job.status = 127 << 8
                print(f"pysh: worker {wid}: {job.command}: {e}")
                self.queue.done(job)

    def _run_slice(self, job, wid):
        """Runs the job until it exits (fcfs/priority) or for one quantum (rr). True if it exited."""
        job.worker = wid
        if job.pid is None:
            job.out = tempfile.TemporaryFile()
            devnull = os.open(os.devnull, os.O_RDONLY)
            try:
                job.pid = spawn(job.args, stdin=devnull, stdout=job.out.fileno(), stderr=job.out.fileno())
            finally:
                os.close(devnull)
            job.start = time.time()
            with self.active_lock:
                self.active.add(job.pid)
        else:
            try:
                os.killpg(job.pid, signal.SIGCONT)
            except ProcessLookupError:
                pass
        resumed = time.time()

        if self.policy == "rr":
            deadline = resumed + self.quantum
            while True:
                pid, status = os.waitpid(job.pid, os.WNOHANG)
                if pid:
                    break
                if time.time() >= deadline:
                    try:
                        os.killpg(job.pid, signal.SIGSTOP)
                    except ProcessLookupError:
                        pass  # it exited right at the deadline, the next slice reaps it
                    job.run_time += time.time() - resumed
                    return False
                time.sleep(0.005)
        else:
            _, status = os.waitpid(job.pid, 0)  # blocks this worker only

        job.finish = time.time()
        job.run_time += job.finish - resumed
        job.status = status
        with self.active_lock:
            self.active.discard(job.pid)
        return True

    def _record(self, job):
        # called with no lock held, storage takes its own lock: no two locks are ever held at once
        job.out.seek(0)
        data = job.out.read(OUTPUT_MAX)  # only what gets saved, a chatty job can't fill our memory
        job.out.close()
        self.storage.save_output(job.id, data)
        self.storage.log_job(
            f"sched  #{job.id} pid {job.pid}  {job.command}  {self.policy} prio {job.prio}  "
            f"wait {job.wait:.2f}s  run {job.run_time:.2f}s  turnaround {job.turnaround:.2f}s  "
            f"{describe(job.status)}")

    def _cancel(self):
        dropped = self.queue.clear()
        with self.active_lock:
            pids = list(self.active)
        for pid in pids:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        for job in dropped:  # stopped rr jobs nobody will pick up again: reap them here
            if job.pid is not None:
                try:
                    os.waitpid(job.pid, 0)
                except ChildProcessError:
                    pass
                job.out.close()
                with self.active_lock:
                    self.active.discard(job.pid)


def table(columns, rows):
    # same idea as HW3's print_table
    widths = [max(len(name), *(len(row[i]) for row in rows)) + 2 for i, name in enumerate(columns)]
    return "\n".join("".join(v.ljust(w) for v, w in zip(row, widths)).rstrip() for row in [columns] + rows)


def report(results, policy, workers, quantum):
    head = f"policy {policy}" + (f" (quantum {quantum}s)" if policy == "rr" else "") + f"   workers {workers}"
    rows = [[f"#{j.id}", str(j.worker), str(j.prio), f"{j.wait:.2f}s", f"{j.run_time:.2f}s",
             f"{j.turnaround:.2f}s", describe(j.status), j.command]
            for j in sorted(results, key=lambda j: j.finish)]
    n = len(results)
    avg = (f"avg wait {sum(j.wait for j in results) / n:.2f}s   "
           f"avg turnaround {sum(j.turnaround for j in results) / n:.2f}s   "
           f"(output saved to /logs/job<N>.out)")
    cols = ["JOB", "W", "PRIO", "WAIT", "RUN", "TURNAROUND", "STATUS", "COMMAND"]
    return f"{head}\n{table(cols, rows)}\n{avg}"
