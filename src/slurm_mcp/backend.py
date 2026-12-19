"""Bounded access to a fixed set of native Slurm commands."""
from __future__ import annotations

import os
import pwd
import re
import selectors
import subprocess
import time
from pathlib import Path
from threading import Lock
from typing import TypedDict

COMMANDS = frozenset({"squeue", "sinfo", "sacct", "sshare"})
JOB_ID = re.compile(r"[1-9][0-9]{0,9}(?:_[0-9]{1,10})?")
SAFE_USERNAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@-]{0,127}")
MAX_BYTES = 24_000
TIMEOUT = 12.0
QUERY_INTERVAL = 1.0

class Result(TypedDict):
    source: str
    output: str
    truncated: bool

class SlurmError(RuntimeError):
    """An error suitable for returning to the requesting client."""

class Slurm:
    def __init__(self, bin_dir: Path, username: str) -> None:
        if not bin_dir.is_absolute():
            raise ValueError("SLURM_MCP_BIN_DIR must be absolute")
        if not SAFE_USERNAME.fullmatch(username):
            raise ValueError("Unsupported Unix account name")
        self.bin_dir = bin_dir
        self.username = username
        self._lock = Lock()
        self._last_query = float("-inf")

    @classmethod
    def local(cls) -> Slurm:
        if os.getuid() == 0 or os.geteuid() == 0:
            raise RuntimeError("Run slurm-mcp as your ordinary Unix user, not root")
        return cls(
            Path(os.environ.get("SLURM_MCP_BIN_DIR", "/usr/bin")),
            pwd.getpwuid(os.getuid()).pw_name,
        )

    def query(self, command: str, *args: str) -> Result:
        if command not in COMMANDS:
            raise ValueError("Unsupported Slurm command")

        # Do not inherit Slurm filters, cluster selectors, tokens or credentials
        # from the client process. SLURM_CONF is a trusted deployment setting.
        env = {"LC_ALL": "C", "PATH": "/usr/bin:/bin"}
        if conf := os.environ.get("SLURM_CONF"):
            env["SLURM_CONF"] = conf

        with self._lock:
            # Space queries out rather than rejecting them: clients often issue
            # several tool calls back to back, and a refusal looks like a failure.
            wait = QUERY_INTERVAL - (time.monotonic() - self._last_query)
            if wait > 0:
                time.sleep(wait)
            try:
                return self._run(command, args, env)
            finally:
                self._last_query = time.monotonic()

    def _run(self, command: str, args: tuple[str, ...], env: dict[str, str]) -> Result:
        limit = time.monotonic() + TIMEOUT
        try:
            with subprocess.Popen(
                [str(self.bin_dir / command), *args],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, env=env, shell=False,
            ) as proc:
                chunks = bytearray()
                try:
                    assert proc.stdout is not None
                    with selectors.DefaultSelector() as sel:
                        sel.register(proc.stdout, selectors.EVENT_READ)
                        while len(chunks) <= MAX_BYTES:
                            remaining = limit - time.monotonic()
                            if remaining <= 0 or not sel.select(remaining):
                                raise subprocess.TimeoutExpired(command, TIMEOUT)
                            data = os.read(proc.stdout.fileno(), min(4096, MAX_BYTES + 1 - len(chunks)))
                            if not data:
                                break
                            chunks.extend(data)
                    truncated = len(chunks) > MAX_BYTES
                    if not truncated:
                        code = proc.wait(timeout=max(0.0, limit - time.monotonic()))
                        if code:
                            raise SlurmError(f"{command} exited with status {code}; check the command locally")
                finally:
                    if proc.poll() is None:
                        proc.kill()
                output = chunks[:MAX_BYTES].decode("utf-8", errors="replace")
                return {"source": command, "output": output, "truncated": truncated}
        except FileNotFoundError:
            raise SlurmError(f"{command} not found; check SLURM_MCP_BIN_DIR") from None
        except subprocess.TimeoutExpired:
            raise SlurmError(f"{command} timed out") from None
        except OSError:
            raise SlurmError(f"Could not run {command}; check your local installation") from None

    def my_jobs(self) -> Result:
        return self.query("squeue", f"--user={self.username}", "--states=PENDING,RUNNING",
                          "--format=%i|%P|%T|%M|%D|%R")

    def pending_jobs(self) -> Result:
        return self.query("squeue", f"--user={self.username}", "--states=PENDING",
                          "--format=%i|%P|%T|%Q|%r")

    def partitions(self) -> Result:
        return self.query("sinfo", "--summarize")

    def nodes(self) -> Result:
        return self.query("sinfo", "--Node", "--format=%N|%P|%t|%G|%C")

    def unavailable_nodes(self) -> Result:
        return self.query("sinfo", "--list-reasons")

    def accounting(self, job_id: str) -> Result:
        if not JOB_ID.fullmatch(job_id):
            raise SlurmError("Enter one numeric job ID or one array element (e.g. 12345_6)")
        return self.query("sacct", f"--user={self.username}", f"--jobs={job_id}",
                          "--parsable2", "--format=JobID,State,ExitCode,Elapsed,AllocCPUS,ReqMem,MaxRSS")

    def fairshare(self) -> Result:
        return self.query("sshare", f"--users={self.username}", "--parsable2", "--long")
