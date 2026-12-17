# PyShell OS

CISC 3320 term project. One Python shell that puts HW2 to HW6 together into one thing:

| Subsystem | What it does | Built on |
|---|---|---|
| Shell | `&`, `jobs`, `fg`, `bg`, `kill`, Ctrl-Z, Ctrl-C, no zombies. Real `fork`/`exec`/`waitpid`, process groups and signals | HW2 `myshell.py` |
| Scheduling | `submit` queues real commands, `schedule` runs them with FCFS, RR or priority and shows the measured wait and turnaround | HW3 `simulator.py` |
| Concurrency | worker threads pull real jobs off a locked shared queue, and `cmd1 \| cmd2` goes through a producer-consumer pipeline | HW4 `pc_threads.py` |
| Memory | `memstat` reads `/proc` for every running job, and the HW5 allocator (first/best/worst fit + coalescing) manages the pipeline's 4 KB arena | HW5 `allocator.py` |
| File system | history, aliases, job logs and job output get saved in the HW6 toy FS (`pyshell.img`) and are still there after a restart, plus `fsstat` | HW6 `toyfs.py` |

---

## 1. What you need

- **Linux, or WSL on Windows.** It uses `fork`, signals and `/proc`, so it won't run on native Windows or macOS.
- **Python 3.8 or newer.** I tested it on Python 3.12.3, Ubuntu 24.04 under WSL 2.
- No pip packages, it's all standard library.
- `ps` and `pkill` (from `procps`) are only used by `demo.sh`. Ubuntu already has them.

## 2. Install

### Windows (WSL)

1. Open **PowerShell as Administrator** and install Ubuntu (skip this if you already have it):
   ```powershell
   wsl --install -d Ubuntu
   ```
   Restart if it asks, then open **Ubuntu** from the Start menu and make a Linux username and password.
2. In the Ubuntu window, check you have Python and git:
   ```bash
   python3 --version        # needs 3.8+
   git --version            # if missing: sudo apt update && sudo apt install -y git python3
   ```
3. Clone it into your Linux home folder and go into it:
   ```bash
   cd ~
   git clone https://github.com/EliyahuMizrahi/Term-Project.git
   cd Term-Project
   ```
   If you already have the repo on Windows you can just use that copy from Ubuntu: `cd /mnt/c/Users/<you>/path/to/Term-Project`.

### Linux

```bash
git clone https://github.com/EliyahuMizrahi/Term-Project.git
cd Term-Project
python3 --version        # needs 3.8+
```

Nothing to build or install. Run everything below from the `Term-Project` folder.

## 3. Run

```bash
python3 pysh.py
```

You get a `pysh>` prompt. `help` lists the commands, `exit` (or Ctrl-D) quits.

- The first run makes `pyshell.img` next to `pysh.py`. That's the 64 KB toy disk, it gets saved after every change.
- To start over with a blank disk, quit and `rm pyshell.img`.
- To use a different disk file: `python3 pysh.py --image /path/to/other.img`.

## 4. Commands

Anything that isn't a builtin just runs as a normal Linux program, like `ls -l`, `python3 work.py 2` or `grep foo file.txt`.

### Shell / job control
| Command | What it does |
|---|---|
| `cmd args` | runs in the foreground (Ctrl-C kills it, Ctrl-Z stops it) |
| `cmd args &` | runs in the background, prints `[job] pid command` |
| `jobs` | lists background and stopped jobs |
| `fg [n]` | brings job `n` to the foreground and continues it if it was stopped (`n` or `%n`, no number = newest job) |
| `bg [n]` | continues a stopped job in the background |
| `kill [n]` | sends SIGTERM to the job's process group and reaps it right away (SIGKILL after 2 s if it ignores it) |
| `cmd1 \| cmd2` | pipe that goes through the producer-consumer buffer (one `\|` per line) |
| `cd [dir]`, `exit`, `help` | change directory, quit, list commands |
| `alias name='text'`, `alias`, `unalias name` | make, list or remove aliases, they're saved in the toy FS |
| `history [n]` | shows the last `n` commands, also saved in the toy FS |

### Scheduling / concurrency
| Command | What it does |
|---|---|
| `submit [-p prio] cmd args` | puts a real command on the shared job queue. Lower `prio` runs first, default 5 |
| `queue` | shows what's waiting |
| `policy fcfs\|rr\|priority [quantum]` | picks the policy. `rr` takes a time slice in seconds, default 0.5 |
| `workers n` | how many worker threads (CPUs), 1 to 16, default 1 |
| `schedule` | runs everything queued, waits for it, then prints each job's measured wait, run time and turnaround. Ctrl-C cancels the batch |

Each job's output gets saved to `/logs/job<N>.out` in the toy FS, and one line per job goes in `/logs/jobs.log`.
`work.py` is a CPU-heavy test job: `python3 work.py 1.5` spins for 1.5 s of CPU time.

### Memory
| Command | What it does |
|---|---|
| `memstat` | state, RSS and VSZ from `/proc/<pid>/status` for the shell and every background job, plus the arena's allocator stats |
| `mempolicy first\|best\|worst` | placement policy for the arena |
| `memmap` | every block in the arena |

### File system
| Command | What it does |
|---|---|
| `fsstat` | inodes and blocks used, number of files and dirs (same format as HW6) |
| `fs ls /path`, `fs cat /path`, `fs stat /path` | look inside the toy FS (paths are absolute) |
| `fs mkdir /path`, `fs write /path text`, `fs rm /path` | change stuff in it |

What the shell keeps in there: `/history`, `/aliases`, `/logs/jobs.log`, `/logs/job<N>.out` (newest 10).

## 5. Try it

```text
pysh> sleep 60 &                      # background job
pysh> sleep 100                       # now press Ctrl-Z
pysh> jobs                            # [1] Running sleep 60, [2] Stopped sleep 100
pysh> bg 2
pysh> kill 1
pysh> kill 2
pysh> submit -p 3 python3 work.py 1.5
pysh> submit -p 1 python3 work.py 0.5
pysh> policy priority
pysh> schedule                        # prio 1 job goes first, times are measured
pysh> seq 1 100000 | wc -l            # goes through the producer-consumer pipeline
pysh> memstat
pysh> alias hi='echo hello'
pysh> exit
$ python3 pysh.py                     # start it again
pysh> history 5                       # still there
pysh> hi                              # alias still works
pysh> fsstat
```

## 6. Reproduce the slides

```bash
bash demo.sh
```

Starts PyShell OS twice on a fresh disk (`demo.img`, so your `pyshell.img` doesn't get touched) and runs every command from the slides: job control, all three policies, workers, pipes, memstat, the FS, and a restart to show history, aliases and logs stick around. Times and PIDs will be a little different every run.

## 7. Tests

```bash
python3 stress_test.py        # repeated concurrency stress test, 10 rounds (or: python3 stress_test.py 50)
python3 allocator.py --test   # HW5 allocator tests (lecture trace + edge cases)
python3 toyfs.py --test       # HW6 file system tests (lecture examples + edge cases)
```

Every stress test round:
- runs 36 real jobs through the shared queue with 4 workers, under all three policies
- has 8 threads writing to the toy FS at the same time
- pushes 50,000 lines through the pipe under each placement policy

Then it checks no job got lost or ran twice, nothing deadlocked, the FS and arena checks pass, and there are no zombies left.

## 8. Files

| File | What's in it |
|---|---|
| `pysh.py` | the shell: prompt, parser, aliases, history, builtins. Start here |
| `jobctl.py` | job control: `spawn` (fork/exec), job table, `fg`/`bg`/`kill`, reaping |
| `scheduler.py` | shared `JobQueue`, worker threads, FCFS/RR/priority, measured times |
| `pipeline.py` | `cmd1 \| cmd2` producer-consumer threads |
| `arena.py` | 4 KB byte arena run by the HW5 allocator |
| `allocator.py` | HW5 allocator, unchanged |
| `memstat.py` | reads `/proc/<pid>/status` |
| `storage.py` | mounts the toy FS, one lock, crash-safe saves |
| `toyfs.py` | HW6 toy file system, same on-disk format |
| `work.py` | CPU-heavy test job |
| `stress_test.py`, `demo.sh` | stress test and the script that makes the slide output |
| `slideshow/PyShell_OS.pptx` | slides (PowerPoint) |
| `slideshow/PyShell_OS.pdf` | same slides as a PDF, opens right on GitHub |

## 9. What's shared and what locks it

| Shared thing | Who uses it | Locked by |
|---|---|---|
| Job queue (`JobQueue`) | shell (`submit`) and every worker | one `Lock` + `Condition` |
| Pipeline buffer | producer and consumer threads | `queue.Queue`, it has its own lock built in |
| Arena + allocator | producer allocs, consumer frees | one `Lock` + `Condition`, the producer waits if there's no space |
| Toy FS disk | shell (history, aliases) and workers (logs) | one `Lock` around every read, write and save |
| Shell job table | only the main thread | nothing, nobody else touches it |

Nothing ever holds two of these locks at once, so they can't deadlock each other.

## 10. Limitations

- Only one `|` per line, and no `<` `>` redirection, `&&`, `;` or `$VAR`. You can still do those with `sh -c '...'`.
- `schedule` runs one batch at a time and you can't type until it's done.
- History keeps 500 lines and logs/outputs get trimmed, since the HW6 disk is only 64 KB with 64 inodes and files max out at 18,944 bytes.
- Ctrl-Z doesn't work inside a pipe.

## 11. Sources

- My own HW2 to HW6 code (branches of the HW1 repo), reused and extended.
- Python docs for `os`, `signal`, `threading`, `queue`, `shlex`.
- Linux man pages: `proc(5)` for `/proc/<pid>/status`, `waitpid(2)`, `setpgid(2)`, `tcsetpgrp(3)`.
- CISC 3320 lecture slides (scheduling, producer-consumer, allocators, file systems).

## 12. AI assistance

Parts of this project were written with help from Claude Code (Anthropic's AI coding assistant), on top of my own HW2 to HW6 code.
