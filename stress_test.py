#!/usr/bin/env python3
"""Repeated concurrency stress test. Run: python3 stress_test.py [rounds]   (default 10)

Every round: many real jobs through the shared JobQueue with 4 workers under all three
policies, 8 threads appending to the toy FS at once, and a big pipeline through the arena
under all three placement policies. Checks nothing is lost or doubled, nothing deadlocks,
the FS and arena invariants hold, and no zombie children are left.
"""
import os
import sys
import tempfile
import threading
import time

from arena import Arena
from jobctl import JobControl
from pipeline import run_pipeline
from scheduler import Scheduler
from storage import Storage

JOBS = 12
TIMEOUT = 60  # a deadlock shows up as a round that never finishes


def with_timeout(fn, what):
    result = []
    t = threading.Thread(target=lambda: result.append(fn()), daemon=True)
    t.start()
    t.join(TIMEOUT)
    assert not t.is_alive(), f"DEADLOCK? {what} still running after {TIMEOUT}s"
    return result[0]


def zombies():
    me, found = str(os.getpid()), []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/stat") as f:
                fields = f.read().rsplit(")", 1)[1].split()
        except OSError:
            continue
        if fields[1] == me and fields[0] == "Z":  # fields[0] = state, fields[1] = parent pid
            found.append(pid)
    return found


def main():
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    tmp = tempfile.mkdtemp()
    storage = Storage(os.path.join(tmp, "stress.img"))
    sched = Scheduler(storage)
    sched.workers, sched.quantum = 4, 0.02
    arena = Arena()
    jobs = JobControl(storage)
    jobs.interactive = False
    start = time.time()

    for r in range(1, rounds + 1):
        for policy in ("fcfs", "rr", "priority"):
            sched.policy = policy
            for i in range(JOBS):
                sched.submit(["sh", "-c", f"echo job{i}; sleep 0.0{i % 4}"], f"job{i}", prio=i % 3)
            # run() installs a signal handler, so it has to stay on the main thread
            results = sched.run()
            ids = [j.id for j in results]
            assert len(ids) == JOBS == len(set(ids)), f"{policy}: lost or doubled jobs {ids}"
            assert all(j.status == 0 for j in results), f"{policy}: a job failed"
            assert not sched.queue.snapshot() and sched.queue.running == 0
        storage.check()

        def appender(t):
            for n in range(25):
                storage.append_line("/stress.log", f"r{r} t{t} n{n}", keep=1000)
        threads = [threading.Thread(target=appender, args=(t,)) for t in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(TIMEOUT)
        lines = storage.read_text("/stress.log").splitlines()
        assert len(lines) == len(set(lines)) == 200, f"lost FS appends: {len(lines)}"
        storage.command("rm /stress.log")
        storage.check()

        for policy in ("first", "best", "worst"):
            arena.set_policy(policy)
            out = os.path.join(tmp, "count")
            with_timeout(lambda: run_pipeline(["seq", "1", "50000"], ["sh", "-c", f"wc -l > {out}"],
                                              arena, jobs), f"pipeline ({policy})")
            with open(out) as f:
                assert f.read().strip() == "50000", "pipeline lost or reordered data"
            arena.check()
            assert arena.heap.stats()["used"] == 0, "arena leaked a chunk"

        assert not zombies(), f"zombie children: {zombies()}"
        print(f"round {r}/{rounds} ok   ({3 * JOBS} scheduled jobs, 200 FS appends, 3 pipelines)")

    print(arena.report())
    print(f"all {rounds} rounds passed in {time.time() - start:.1f}s: no lost jobs, no deadlock, "
          f"FS and arena consistent, no zombies")


if __name__ == "__main__":
    main()
