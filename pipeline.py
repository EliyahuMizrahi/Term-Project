"""Concurrency subsystem, part 2: cmd1 | cmd2 as a producer-consumer pipeline (HW4).

The two programs never share a pipe. A producer thread reads cmd1's output into
arena chunks and puts their handles in a bounded buffer; a consumer thread takes
them out, writes the bytes to cmd2's input and frees the chunk.
"""
import os
import queue
import threading

from jobctl import spawn

CHUNK = 1024  # biggest single read, always fits in the arena
CAPACITY = 8  # handles the bounded buffer holds, like HW4's --capacity
STOP = None  # same shutdown signal as HW4


def write_all(fd, data):
    while data:
        data = data[os.write(fd, data):]


def run_pipeline(left, right, arena, jobs):
    out_r, out_w = os.pipe()  # left writes, producer reads
    in_r, in_w = os.pipe()  # consumer writes, right reads
    # os.pipe fds close on exec, so each child only keeps the end it dup2'd
    p1 = spawn(left, stdout=out_w, foreground=jobs.interactive, ignore_stop=True)
    p2 = spawn(right, pgid=p1, stdin=in_r, ignore_stop=True)  # same group, so ctrl-c hits both
    jobs.give_terminal(p1)
    os.close(out_w)
    os.close(in_r)

    buf = queue.Queue(maxsize=CAPACITY)  # has its own lock and not-full/not-empty conditions
    reader_gone = threading.Event()  # right quit early (like head), stop copying

    def producer():
        try:
            while not reader_gone.is_set():
                data = os.read(out_r, CHUNK)
                if not data:
                    break  # left closed its output
                buf.put(arena.put(data))  # waits for arena space, then for buffer space
        finally:
            os.close(out_r)  # if left keeps writing it now gets SIGPIPE, like with a real pipe
            buf.put(STOP)

    def consumer():
        try:
            while (handle := buf.get()) is not STOP:
                data = arena.take(handle)  # always freed, even once nobody reads anymore
                if not reader_gone.is_set():
                    try:
                        write_all(in_w, data)
                    except BrokenPipeError:
                        reader_gone.set()
        finally:
            os.close(in_w)  # right sees end of input

    threads = [threading.Thread(target=producer), threading.Thread(target=consumer)]
    for t in threads:
        t.start()
    status = 0
    for pid in (p1, p2):
        try:
            status = os.waitpid(pid, 0)[1]
        except ChildProcessError:
            pass
    for t in threads:
        t.join()
    jobs.take_terminal()
    return status
