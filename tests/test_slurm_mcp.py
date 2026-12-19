import asyncio
import os
import pwd
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from slurm_mcp.backend import Slurm, SlurmError


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.slurm = Slurm(self.root, "sample-user")

    def command(self, name, body):
        path = self.root / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def test_queue_is_current_user_only(self):
        self.command("squeue", "printf '%s\\n' \"$@\"")
        out = self.slurm.pending_jobs()
        self.assertIn("--user=sample-user", out["output"].splitlines())
        self.assertIn("--states=PENDING", out["output"].splitlines())

    def test_accounting_is_current_user_only_and_array_aware(self):
        self.command("sacct", "printf '%s\\n' \"$@\"")
        out = self.slurm.accounting("12345_6")
        self.assertIn("--user=sample-user", out["output"].splitlines())
        self.assertIn("--jobs=12345_6", out["output"].splitlines())
        self.assertIn("MaxRSS", out["output"])

    def test_only_one_job_id_accepted(self):
        for invalid in ("", " 123", "123,456", "--allusers", "123.batch", "123\n"):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(SlurmError, "numeric job ID"):
                self.slurm.accounting(invalid)

    def test_allowlist(self):
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            self.slurm.query("sbatch")

    def test_missing_binary(self):
        with self.assertRaisesRegex(SlurmError, "not found"):
            self.slurm.partitions()

    def test_bounds_output(self):
        self.command("sinfo", "while :; do printf '%s' 0123456789; done")
        with patch("slurm_mcp.backend.MAX_BYTES", 64):
            out = self.slurm.partitions()
        self.assertTrue(out["truncated"])
        self.assertEqual(len(out["output"]), 64)

    def test_exactly_at_limit_not_truncated(self):
        self.command("sinfo", "printf 1234")
        with patch("slurm_mcp.backend.MAX_BYTES", 4):
            self.assertEqual(self.slurm.partitions(),
                             {"source": "sinfo", "output": "1234", "truncated": False})

    def test_timeout(self):
        self.command("sinfo", "exec /bin/sleep 1")
        with patch("slurm_mcp.backend.TIMEOUT", 0.1), self.assertRaisesRegex(SlurmError, "timed out"):
            self.slurm.partitions()

    def test_exit_error(self):
        self.command("sinfo", "echo SECRET >&2; exit 7")
        with self.assertRaisesRegex(SlurmError, "status 7") as err:
            self.slurm.partitions()
        self.assertNotIn("SECRET", str(err.exception))

    def test_spaces_out_repeated_calls(self):
        self.command("sinfo", "printf ok")
        with patch("slurm_mcp.backend.QUERY_INTERVAL", 0.3):
            self.slurm.partitions()
            finished = time.monotonic()
            self.assertEqual(self.slurm.partitions()["output"], "ok")
        self.assertGreaterEqual(time.monotonic() - finished, 0.3)

    def test_drops_inherited_slurm_overrides(self):
        self.command("squeue", "printf '%s' \"${SQUEUE_USERS-unset}\"")
        with patch.dict(os.environ, {"SQUEUE_USERS": "other-user"}):
            self.assertEqual(self.slurm.my_jobs()["output"], "unset")

    @unittest.skipIf(os.getuid() == 0, "The server intentionally refuses root")
    def test_stdio_protocol(self):
        expected_user = pwd.getpwuid(os.getuid()).pw_name
        self.command("squeue", "printf '%s\\n' \"$@\"")
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "slurm_mcp.server"],
            env={"SLURM_MCP_BIN_DIR": str(self.root), "PYTHONPATH":
                 str(Path(__file__).resolve().parents[1] / "src")},
        )

        async def check():
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    tools = (await client.list_tools()).tools
                    self.assertEqual(len(tools), 7)
                    self.assertTrue(all(tool.annotations.readOnlyHint for tool in tools))
                    result = await client.call_tool("get_pending_jobs", {})
                    self.assertFalse(result.isError, result)
                    self.assertIn(f"--user={expected_user}", result.structuredContent["output"])
                    self.assertIn("--states=PENDING", result.structuredContent["output"])
                    # A second call straight after the first must succeed, not be refused.
                    again = await client.call_tool("get_my_jobs", {})
                    self.assertFalse(again.isError, again)
                    self.assertIn("--states=PENDING,RUNNING", again.structuredContent["output"])
                    invalid = await client.call_tool("get_job_accounting", {"job_id": "--allusers"})
                    self.assertTrue(invalid.isError)
        asyncio.run(asyncio.wait_for(check(), 15))
