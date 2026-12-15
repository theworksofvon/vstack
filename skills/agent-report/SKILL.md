---
name: agent-report
description: Report and triage environment problems that agents hit while they work, with the agent-report CLI. Use when a tool, config, permission, or instruction blocks you or makes you use a workaround, or when the user asks what agents have reported, wants to triage reports, or asks what is broken in their setup.
---

`agent-report` keeps a local log of problems in the environment: the tools,
configs, permissions, and instructions that agents work inside. The user reads
the log to find and fix problems that no one told them about.

Reports stay on this machine, in `~/.local/share/agent-reports/reports.db`.
Nothing is sent anywhere.

## Report a problem

Report a problem when the environment, not your task, stopped you or forced a
workaround. Examples:

- A command or CLI is missing, is the wrong version, or fails for a reason
  outside the task.
- A config, hook, or permission rule blocks a reasonable action.
- An instruction in AGENTS.md, CLAUDE.md, or a skill is wrong, out of date,
  or contradicts another instruction.
- A test runner, build, or install fails before your change touches it.

Do not report your own mistakes, failures that your change caused, or
problems in the code that the task asked you to fix.

```bash
agent-report add \
  --title "mise has no uv shim in Codex sandbox" \
  --detail "Ran 'uv run x.py' in ~/src/ek-labs/app. Got 'uv: command not found'. PATH had no mise shims." \
  --severity medium \
  --workaround "Called /opt/homebrew/bin/uv directly" \
  --tag mise
```

- `--title`: one line that names the problem, not the task. Use the same
  title for the same problem: a second report with a matching title in the
  same repo adds a sighting to the open report and does not make a new one.
- `--detail`: the command, the full error text, and the directory.
- `--severity`: `high` if you could not finish, `medium` if you needed a
  workaround, `low` if it only cost time.
- `--workaround`: what got you past it. Leave it out if nothing did.

The CLI fills in the repo, the agent, the machine, and the session. It
removes tokens and passwords from the text, but do not paste secrets into it.

Report once, then continue the task. Tell the user the report number in
your final reply.

## Triage reports

When the user asks what agents reported, or wants to work through reports:

1. Run `agent-report list`. Reports with the most sightings come first.
2. Run `agent-report show ID` on each report the user wants to look at.
3. Find where the fix belongs: the dotfiles repo for tools and config, vstack
   for skills, the project repo for project setup.
4. Propose the fix and wait for the user to agree before you make it.
5. After the fix, run `agent-report close ID --note "what fixed it"`. Close
   a report that is not worth a fix with a note that says why.

Other commands: `agent-report list --all`, `list --closed`,
`list --repo NAME`, `list --json`, and `reopen ID`.

## Hand a report to an agent

`agent-report launch ID --mode fix` starts a T3 Code thread on this machine,
in the repo of this machine's last sighting, and prints the thread link.
`--mode investigate` finds the cause and proposes a fix without a change. The
default model is Codex `gpt-6.3-astra`; pass `--provider claudeAgent --model
claude-opus-5-5` for Claude. `agent-report prompt ID --mode fix` prints the
prompt without a launch, for any other chat.

## Dashboard and hub

`agent-report serve --open` runs the dashboard on http://127.0.0.1:8765. It
lists, closes, and reopens reports, changes severity, and launches a thread
on a report. It listens on loopback only and refuses writes from other sites.

One always-on machine can be the hub for every machine:

1. On the hub: `agent-report hub init --host <its tailnet name>`, then
   `agent-report service install`. Put the dashboard on the tailnet, for
   example with `tailscale serve --bg --https 8443 http://127.0.0.1:8765`.
2. On each other machine:
   `<run "agent-report hub token" on the hub> | agent-report hub join <hub URL>`,
   then `agent-report service install`. Joining sends the open reports that
   the machine already has.

A machine that joined a hub reads and writes the hub's reports with every
command, so a report has one number everywhere. Its worker sends reports
that were queued while the hub was down, and starts the threads that the hub
dashboard asks for. A thread always runs on the machine you pick in the
dashboard, which defaults to the machine that saw the problem last.

`agent-report hub status` shows the role, the hub, and the queue.
`agent-report service status` shows what runs. `agent-report hub leave`
returns a machine to its own reports.
