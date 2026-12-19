#!/usr/bin/env python3
"""Reset the Grafana admin password on the live log-stack server.

GF_SECURITY_ADMIN_PASSWORD only seeds the admin account on Grafana's first
boot — once the grafana-data volume exists, editing .env does nothing. This
command resets the password in Grafana's database via `grafana cli`, then
updates GRAFANA_ADMIN_PASSWORD in /opt/log-stack/.env so a rebuilt volume
comes up with the same password.

The password travels over SSH stdin, never on a command line.

Usage:
    python honey.py grafana-password            # prompts for the new password
"""

import argparse
import getpass
import shlex
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib.config import load_manifest, load_state
from lib.ssh import ssh_base_args, ssh_key

SERVER     = "log-stack"
DEPLOY_DIR = "/opt/log-stack"

# Runs as root on log-stack. Reads the password from the first line of stdin.
_REMOTE_SCRIPT = f"""
set -euo pipefail
IFS= read -r PW
HONEY_UID=$(id -u honey)
printf '%s\\n' "$PW" | su -s /bin/bash honey -c "export XDG_RUNTIME_DIR=/run/user/$HONEY_UID DOCKER_HOST=unix:///run/user/$HONEY_UID/docker.sock && cd {DEPLOY_DIR} && docker compose exec -T grafana grafana cli admin reset-admin-password --password-from-stdin"
TMP=$(mktemp)
grep -v '^GRAFANA_ADMIN_PASSWORD=' {DEPLOY_DIR}/.env > "$TMP" || true
printf 'GRAFANA_ADMIN_PASSWORD=%s\\n' "$PW" >> "$TMP"
install -o honey -g honey -m 600 "$TMP" {DEPLOY_DIR}/.env
rm -f "$TMP"
"""


def _prompt_password() -> str:
    try:
        pw = getpass.getpass("New Grafana admin password: ")
        confirm = getpass.getpass("Confirm: ")
    except (EOFError, KeyboardInterrupt):
        print()
        sys.exit("Aborted.")
    if not pw:
        sys.exit("Password cannot be empty.")
    if pw != confirm:
        sys.exit("Passwords do not match.")
    return pw


def main():
    parser = argparse.ArgumentParser(
        description="Reset the Grafana admin password on the live log-stack server.",
        epilog="Connects over Tailscale (port 65022). Run python honey.py sync first if state.json is missing.",
    )
    parser.parse_args()

    server = next((s for s in load_manifest() if s["name"] == SERVER), None)
    if server is None:
        sys.exit(f"No '{SERVER}' entry found in honey-net.json")
    ip = load_state().get(SERVER, {}).get("tailscale_ip")
    if not ip:
        sys.exit(f"No Tailscale IP for '{SERVER}' in state.json — run python honey.py sync")

    pw = _prompt_password()
    if "\n" in pw or "\r" in pw:
        sys.exit("Password cannot contain line breaks.")

    print(f"Resetting Grafana admin password on {SERVER} ({ip})...")
    key = ssh_key(server["ssh_key"])
    cmd = ssh_base_args(key, 65022, ip) + [f"bash -c {shlex.quote(_REMOTE_SCRIPT)}"]
    r = subprocess.run(cmd, input=pw + "\n", text=True)
    if r.returncode != 0:
        sys.exit(f"Password reset failed (ssh exit {r.returncode})")

    print(f"\nDone. Log in as admin at http://{ip}:3000")


if __name__ == "__main__":
    main()
