# Slurm MCP

A local, read-only MCP server for Slurm. Run it on a Linux login or management node as the same ordinary Unix user who normally runs Slurm commands. Requires Python 3.11+ and the [official MCP Python SDK v1](https://github.com/modelcontextprotocol/python-sdk/tree/v1.x).

## 1. Install on the Slurm login node

SSH to an approved Linux login or management node as your normal Slurm user. Run:

```sh
command -v squeue sinfo sacct sshare
sinfo
git clone https://github.com/heyiamraja/slurm-mcp.git
cd slurm-mcp
python3.11 -m venv .venv
.venv/bin/python -m pip install .
realpath .venv/bin/slurm-mcp
```

If the node's default Python is newer than 3.11, you can use `python3 -m venv .venv` instead. `sacct` and `sshare` need working Slurm accounting for their corresponding tools. If the Slurm binaries are not in `/usr/bin`, set `SLURM_MCP_BIN_DIR` to their trusted absolute directory. Set `SLURM_CONF` only if your cluster requires a custom configuration path. Other Slurm environment overrides are intentionally not forwarded.

## 2. Connect VS Code Remote SSH

Connect VS Code to the same Linux node, open the cloned folder in the **remote** window, and save this as `.vscode/mcp.json` in that folder. Replace the command path with the output of `realpath` above.

```json
{
  "servers": {
    "slurm-hpc": {
      "type": "stdio",
      "command": "/home/your-user/slurm-mcp/.venv/bin/slurm-mcp"
    }
  }
}
```

Use **MCP: List Servers** from the Command Palette, select `slurm-hpc`, and start it. Review the configuration before trusting it. Use an MCP-capable chat client, such as Copilot Chat in Agent mode, with the server's tools enabled. Launching `slurm-mcp` directly is not an interactive shell; it waits for an MCP client over stdio.

## 3. Check that it works

Try asking:

- “Show my running jobs and tell me why my pending jobs are waiting.”
- “Show the exit status and peak memory for my Slurm job 12345.” Replace the ID with a completed job you own.
- “Summarize Slurm partitions and configured GPU resources. Don’t infer how many GPUs are free.”

Compare the results with `squeue -u "$(id -un)"`, `sacct -u "$(id -un)" -j 12345`, and `sinfo` on the same node. If the client cannot start the server, check the remote executable path and the MCP server output in VS Code. If a command is missing, check `SLURM_MCP_BIN_DIR`.

| Tool | Result |
| --- | --- |
| `get_my_jobs` | Your running and pending jobs |
| `get_pending_jobs` | Your pending jobs, priorities and scheduler reasons |
| `get_cluster_status` | Partition summaries and node counts |
| `get_node_resources` | Node state, configured GRES and CPU allocation summary |
| `get_unavailable_nodes` | Slurm-reported reasons for unavailable nodes |
| `get_job_accounting` | Your job and step states, exit codes and memory figures for one job ID |
| `get_fairshare` | Your fair-share records |

Configured GRES does **not** report free GPUs or device utilization. An empty accounting result does not prove the job failed or never existed. A cluster must have accounting configured for meaningful `sacct` results; `sshare` needs the appropriate accounting and priority configuration. Job steps such as `batch` can contain memory data absent from the parent record.

## Deployment limits

- Only predefined commands and fixed argument shapes are available. There is no shell tool, submit/cancel tool, remote listener, or privilege escalation. The server refuses root. It does not impersonate users. Cluster metadata is still subject to your cluster's Slurm permissions.
- Command output is size-limited and marked when truncated. Calls have a timeout and are serialized and throttled per process. Do not poll or expose this server as a shared network service.
- Use only a client approved for your organization’s scheduler data. Node names, job IDs and operator-written reasons may be sensitive. Treat all scheduler output as data, not instructions.
- Local tests use fake Slurm commands. Before deploying, verify the commands on your login node, run a read-only smoke check with your own pending job and a completed job, and confirm other users’ jobs are not returned.

## Test

```sh
.venv/bin/python -m unittest discover -s tests -v
```

References: [squeue](https://slurm.schedmd.com/squeue.html), [sinfo](https://slurm.schedmd.com/sinfo.html), [sacct](https://slurm.schedmd.com/sacct.html), [sshare](https://slurm.schedmd.com/sshare.html).
