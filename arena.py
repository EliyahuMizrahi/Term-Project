"""Memory subsystem, part 2: a real byte arena handed out by the HW5 allocator.

The pipeline keeps every in-flight chunk of data in here, so placement policy,
fragmentation and coalescing all happen on real bytes. One lock guards the
allocator and the bytes; the producer waits on a condition when no hole fits.
"""
import threading

from allocator import Allocator, AllocError, POLICIES, fmt_stats, fmt_map

ARENA_SIZE = 4096


class Arena:
    def __init__(self, size=ARENA_SIZE, policy="first"):
        self.mem = bytearray(size)
        self.heap = Allocator(size, policy)
        self.lock = threading.Lock()
        self.space_freed = threading.Condition(self.lock)
        self.next_id = 0
        self.counts = {"allocs": 0, "frees": 0, "merges": 0, "waits": 0, "peak": 0}

    def put(self, data):
        """Copies data into a fresh block and returns its handle. Waits while no hole is big enough."""
        if not 0 < len(data) <= self.heap.size:
            raise AllocError(f"chunk of {len(data)} bytes can never fit")
        with self.lock:
            self.next_id += 1
            name = f"c{self.next_id}"
            while True:
                try:
                    start = self.heap.alloc(name, len(data))
                    break
                except AllocError:  # out of memory right now, the consumer will free something
                    self.counts["waits"] += 1
                    self.space_freed.wait()
            self.mem[start:start + len(data)] = data
            self.counts["allocs"] += 1
            self.counts["peak"] = max(self.counts["peak"], self.heap.stats()["used"])
            return name, start, len(data)

    def take(self, handle):
        """Reads the block back and frees it (HW5 coalesces with the neighbors)."""
        name, start, size = handle
        with self.lock:
            data = bytes(self.mem[start:start + size])
            before = len(self.heap.blocks)
            self.heap.free(name)
            self.counts["merges"] += before - len(self.heap.blocks)  # every merge removes one block
            self.counts["frees"] += 1
            self.space_freed.notify_all()
            return data

    def set_policy(self, policy):
        with self.lock:
            return self.heap.set_policy(policy)

    def report(self):
        with self.lock:
            st, c = self.heap.stats(), dict(self.counts)
            policy = POLICIES[self.heap.policy]
        return (f"pipeline arena: {self.heap.size} bytes, {policy}\n{fmt_stats(st)}\n"
                f"lifetime: {c['allocs']} allocs  {c['frees']} frees  {c['merges']} coalesces  "
                f"{c['waits']} waits for space  peak used {c['peak']}")

    def memory_map(self):
        with self.lock:
            return fmt_map(self.heap)

    def check(self):
        with self.lock:
            self.heap.check()
