"""File system subsystem: the HW6 ToyFS (unchanged format) mounted from pyshell.img.

One lock guards the whole disk, because the shell (history, aliases) and every
scheduler worker (job logs) write to it. The image is saved after every change.
"""
import os
import sys
import threading
import time

from toyfs import ToyFS, FSError, MAX_FILE_SIZE, run_command, fmt_fsstat

LOGS = "/logs"
JOBS_LOG = "/logs/jobs.log"
KEEP_OUTPUTS = 10  # newest job outputs kept, the toy disk only has 64 inodes
OUTPUT_MAX = 1024  # bytes of each job's output that get saved


class Storage:
    def __init__(self, image_path):
        self.path = image_path
        self.lock = threading.Lock()
        self.warning = None
        try:
            self.fs = ToyFS(image_path)  # loads the image if it exists, formats a blank disk if not
        except FSError as e:
            self.warning = f"{e}, starting with a blank disk"
            self.fs = ToyFS()
        with self.lock:
            try:
                self.fs.mkdir(LOGS)
            except FSError:
                pass  # already there from an earlier run
            self._save()

    def _save(self):
        # write a temp file and rename it over the old one, so a crash mid-save
        # leaves the previous image instead of half a disk
        tmp = self.path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(self.fs.disk)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def _warn(self, path, e):
        print(f"pysh: could not write {path}: {e}", file=sys.stderr)

    def read_text(self, path):
        with self.lock:
            try:
                return self.fs.read(path).decode(errors="replace")
            except FSError:
                return ""

    def write_text(self, path, text):
        with self.lock:
            try:
                self.fs.write(path, text.encode())
                self._save()
            except FSError as e:
                self._warn(path, e)

    def append_line(self, path, line, keep):
        # ToyFS can only replace a whole file, so append = read, add, trim, write back
        with self.lock:
            try:
                try:
                    lines = self.fs.read(path).decode(errors="replace").splitlines()
                except FSError:
                    lines = []  # first line, the file doesn't exist yet
                lines = (lines + [line])[-keep:]
                data = ("\n".join(lines) + "\n").encode()
                while len(data) > MAX_FILE_SIZE:  # biggest file the HW6 inode can hold
                    lines.pop(0)
                    data = ("\n".join(lines) + "\n").encode()
                self.fs.write(path, data)
                self._save()
            except FSError as e:
                self._warn(path, e)

    def log_job(self, text):
        self.append_line(JOBS_LOG, time.strftime("%Y-%m-%d %H:%M:%S  ") + text, keep=200)

    def save_output(self, job_id, data):
        path = f"{LOGS}/job{job_id}.out"
        with self.lock:
            try:
                old = sorted(int(name[3:-4]) for name, _, is_dir in self.fs.ls(LOGS)
                             if not is_dir and name.startswith("job") and name.endswith(".out"))
                for n in old[:max(0, len(old) - KEEP_OUTPUTS + 1)]:  # oldest go first
                    self.fs.rm(f"{LOGS}/job{n}.out")
                self.fs.write(path, data[:OUTPUT_MAX])
                self._save()
                return path
            except FSError as e:
                self._warn(path, e)
                return None

    def command(self, line):
        """fs ls|cat|stat|mkdir|write|rm, straight through the HW6 command handler."""
        parts = line.split()
        if parts and parts[0] in ("save", "load"):
            return "error: pysh saves the image after every change by itself"
        with self.lock:
            out = run_command(self.fs, line)
            if parts and parts[0] in ("mkdir", "write", "rm") and not out.startswith("error"):
                self._save()
        return out

    def fsstat(self):
        with self.lock:
            return fmt_fsstat(self.fs.fsstat())

    def check(self):
        with self.lock:
            self.fs.check()
