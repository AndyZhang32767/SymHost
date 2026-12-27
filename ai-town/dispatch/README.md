# SymHost Dispatch Hub (experimental)

A dependency-free, loopback-only implementation of the existing :8805 HTTP contract. It runs actual operator-configured commands on a local host or via SSH, passing the job prompt on stdin, never interpolating it into a shell command.

## Setup

1. Put the control host and workers on a private WireGuard/Tailscale network. Install and authenticate your preferred agent CLI on each worker independently. Use a dedicated non-admin account with a constrained project workspace and agent sandbox.
2. Configure SSH aliases and verify host keys manually (strict checking and noninteractive authentication are enforced). For Windows, the target shell must accept the fixed command; for WSL use an SSH server inside WSL or configure an explicit WSL invocation. Ensure the SSH user has the correct PATH and workspace. The sample requires adapting paths and host aliases before use.
3. Copy config.example.json to a private config file outside the public repository. Define each node's local argv/cwd or fixed SSH remote_command per job kind. All commands are trusted administrator configuration. A runner must consume its prompt from stdin and return a nonzero exit code on failure. Do not disable its sandbox.
4. Start the hub:

    python3 ai-town/dispatch/hub.py --config ~/.config/aitown-gate/dispatch-config.json

Then start SymHost normally. The existing gateway and console discover port 8805. Use the authenticated gateway at :8886; the desktop :8880 console and :8805 hub now bind loopback only. Do not publish either port directly. For nondefault ports align the gateway HUB_PORT and hub --port. Use authenticated private remote access.

## Behavior

- Explicit host routing or first idle eligible configured host for auto; a job stays queued if no node is available. The node is selected by configured capability (kind), not by CPU/GPU statistics yet.
- Actual exit code determines done/failed. No-runner fallback refuses dispatch rather than falsely reporting success.
- Pause/resume, toggle, queue, reports, human approval. High-risk jobs remain manual after approval; no automatic destructive execution. Approval is a routing policy, not an agent sandbox.
- Local JSON persistence; interrupted runs are marked failed on restart and must be checked before retrying. Stop terminates the local runner/SSH process; remote descendants may persist. Only one daemon should write the state file. Job state does not migrate automatically from legacy built-in queues.
- SSH reachability has not been proactively probed; unknown remote health should not be interpreted as confirmed online. A failed connection produces a failed report.
- Agent output may contain sensitive information, so protect the config/state directory and use the authenticated gateway; no public access to reports. Captured report output is limited to the first 64 KiB, but a verbose process can consume disk while running. Cost is not measured yet and no live streaming or artifact sync is provided.

Run cloud-compatible tests:

    cd ai-town/dispatch
    python3 -m unittest -v

Testing uses Python subprocesses rather than live credentials or physical remote machines. Real SSH, Windows/macOS CLI setup, UI integration and iOS build still require target-host verification.
