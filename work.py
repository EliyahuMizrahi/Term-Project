#!/usr/bin/env python3
"""CPU-bound test job for the scheduler: spins until it has used N seconds of CPU time."""
import sys
import time

seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 1.0
end = time.process_time() + seconds  # CPU time, so time spent stopped by RR doesn't count
loops = 0
while time.process_time() < end:
    loops += 1
print(f"work.py {seconds}s done, {loops} loops")
