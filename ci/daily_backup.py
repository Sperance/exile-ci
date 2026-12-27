"""Run the scheduled backup. All output belongs in the encrypted workflow log."""
import os
import subprocess
import sys
import time

import vps_health


def remote(command):
    env = {name: os.environ[name] for name in ("PATH", "HOME", "VPS_HOST", "VPS_KEY_FILE", "VPS_HOST_KEY", "RUNNER_TEMP")}
    try:
        result = subprocess.run(
            ["bash", "ci/vps-ssh.sh", command], env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=60 if command == "health" else 600,
            text=True, errors="replace", check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, "BACKUP stage=transport code=timeout"
    return result.returncode, result.stdout


def backup(perform, report, clock=time.time, sleep=time.sleep):
    started = int(clock())
    code, output = perform("backup")
    if code == 255:
        print("BACKUP stage=transport code=disconnected")
    print(output, flush=True)
    if not code:
        return 0
    temporary = code in (124, 255) or "BACKUP stage=ready code=unavailable" in output
    if not temporary:
        return code
    print("BACKUP stage=retry code=waiting", flush=True)
    sleep(300)
    check, status = perform("health")
    print(status, flush=True)
    checked_at = int(clock())
    if not check and started < vps_health.daily_stamp(status) <= checked_at:
        print("BACKUP stage=retry code=already_published")
        return 0
    code, output = perform("backup")
    print(output, flush=True)
    if code:
        print("BACKUP stage=retry code=failed", flush=True)
        report(["backup"], incident=int(clock()))
    return code


if __name__ == "__main__":
    sys.exit(backup(remote, vps_health.report))
