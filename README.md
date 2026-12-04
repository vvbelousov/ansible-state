# ansible-state

`ansible-state` records selected results from existing Ansible playbooks and
detects drift. It also collects host-wide Linux inventory for comparison with an
approved baseline. Drift checks are read-only. The tool is experimental.

## Install

On your Ansible control node, use Python 3.11 or newer with `pip`, `venv` and Git.
Install into a dedicated virtual environment.

```bash
python3 -m venv ~/.venvs/ansible-state
source ~/.venvs/ansible-state/bin/activate
python -m pip install 'ansible-state @ git+https://github.com/vvbelousov/ansible-state.git@main'
ansible-state --help
ansible-playbook --version
```

The install pulls in `ansible-core` (`>=2.16,<2.21`) and puts both commands in
the environment. Activate it in each shell before running `ansible-state`.
If you already use an Ansible virtual environment, you can install there with
the same pip command. Check that its `ansible-core` version is in the supported
range first.

To install from a checkout, run `python -m pip install .` at the repository root
with the environment active. For repeatable installs, replace `@main` with a
specific commit SHA. To refresh a Git install when the package version stays the
same, rerun the install with `--force-reinstall` in the dedicated environment.

## Quick start

Run these commands from your Ansible project directory so Ansible can pick up
your existing `ansible.cfg`, inventory and playbooks. Use the same working
directory for each run to reuse the local state.

### Track files managed by a playbook

```bash
ansible-state apply -i inventory.ini site.yml
ansible-state state
ansible-state drift -i inventory.ini
```

`apply` runs `ansible-playbook` with the supplied arguments and applies the
playbook's changes. On success it records supported results from `file`,
`copy` and `template` tasks in `.ansible-state/state.db`. `state` prints
the recorded resources as JSON. `drift` uses Ansible's read-only `stat` module
to check those paths for checksum, mode and ownership changes. It returns 0
for a clean check and 3 for drift or unknown state. Ansible execution errors
carry through their exit status.

Set `ANSIBLE_STATE_DB` to use a different registry path. If your environment
sets `ANSIBLE_CALLBACK_PLUGINS` or `ANSIBLE_CALLBACKS_ENABLED`, `apply` runs
the playbook with your existing callbacks and skips recording for that run.
Tracking covers supported task results from successful wrapper runs. A direct
`ansible-playbook` run leaves the recorded state as it was.

### Audit a Linux host or group

```bash
ansible-state snapshot webservers -i inventory.ini --collector-become
ansible-state baseline status webservers -i inventory.ini --write-manifest approvals.json
```

Review the snapshot files and the approval manifest before approving. Then
compare the current inventory with the approved snapshots.

```bash
ansible-state baseline approve --manifest approvals.json --confirm
ansible-state system-drift webservers -i inventory.ini --collector-become --report-format text
```

`--collector-become` requests Ansible privilege escalation for collection.
The same option on both collection commands helps keep their visibility
comparable. Partial collection and a pending approval can produce exit code 3.
See the [host inventory guide](docs/HOST-INVENTORY.md) for the approval
workflow, collected data, reports, exit codes and baseline migration.

## Development

From a repository checkout, with a virtual environment active:

```bash
python -m pip install -e '.[dev]'
python -m pytest -q
ruff check src tests
```

See the [architecture guide](docs/ARCHITECTURE.md).
