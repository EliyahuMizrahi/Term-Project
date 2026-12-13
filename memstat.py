"""Memory subsystem, part 1: memstat reads /proc/<pid>/status of real running processes."""


def read_status(pid):
    info = {}
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                key, _, value = line.partition(":")
                info[key] = value.strip()
    except OSError:
        return None  # already gone
    return info


def kb(value):
    return int(value.split()[0]) if value else 0  # "1234 kB" -> 1234, zombies have no VmRSS


def mb(kib):
    return f"{kib / 1024:.1f} MB"


def report(rows):
    """rows are (label, pid, command)."""
    lines = [f"{'JOB':<7}{'PID':<8}{'STATE':<15}{'RSS':>9}{'VSZ':>10}  COMMAND"]
    for label, pid, command in rows:
        info = read_status(pid)
        if info is None:
            lines.append(f"{label:<7}{pid:<8}{'(exited)':<15}{'-':>9}{'-':>10}  {command}")
            continue
        rss, vsz = mb(kb(info.get("VmRSS"))), mb(kb(info.get("VmSize")))
        lines.append(f"{label:<7}{pid:<8}{info.get('State', '?'):<15}{rss:>9}{vsz:>10}  {command}")
    return "\n".join(lines)
