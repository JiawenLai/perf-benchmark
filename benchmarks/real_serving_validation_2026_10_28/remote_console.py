"""Password stays in process memory; commands and bounded output use the console."""

import getpass
import json
import sys
import termios
from datetime import datetime, timezone
from pathlib import Path

import paramiko


def main():
    client = paramiko.SSHClient()
    client.load_system_host_keys()
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    password = getpass.getpass("Windows SSH password: ")
    client.connect(
        "100.113.93.11", username="administrator", password=password,
        timeout=10, auth_timeout=15, banner_timeout=15,
        allow_agent=False, look_for_keys=False,
    )
    del password
    if sys.stdin.isatty():
        terminal = termios.tcgetattr(sys.stdin)
        terminal[3] &= ~(termios.ECHO | termios.ICANON)
        termios.tcsetattr(sys.stdin, termios.TCSANOW, terminal)
    client.get_transport().set_keepalive(30)
    evidence_dir = Path('.scratch/real-serving-2026-10-28/remote')
    evidence_dir.mkdir(parents=True, exist_ok=True)
    print("CONNECTED; enter JSON {command, timeout}; EOF closes", flush=True)
    try:
        for line in sys.stdin:
            try:
                request = json.loads(line)
                if 'upload' in request:
                    local, remote = request['upload']
                    with client.open_sftp() as sftp:
                        sftp.put(local, remote)
                    print(json.dumps({'uploaded': remote}), flush=True)
                    continue
                if 'download' in request:
                    remote, local = request['download']
                    Path(local).parent.mkdir(parents=True, exist_ok=True)
                    with client.open_sftp() as sftp:
                        sftp.get(remote, local)
                    print(json.dumps({'downloaded': local}), flush=True)
                    continue
                _, stdout, stderr = client.exec_command(
                    request["command"], timeout=request.get("timeout", 60)
                )
                out = stdout.read().decode("utf-8", errors="replace")
                err = stderr.read().decode("utf-8", errors="replace")
                code = stdout.channel.recv_exit_status()
                result = {"at_utc": datetime.now(timezone.utc).isoformat(), "command": request['command'], "exit_code": code, "stdout": out, "stderr": err}
                path = evidence_dir / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f') + '.json')
                path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
                limit = request.get('preview_chars', 6000)
                print(json.dumps({"exit_code": code, "evidence": str(path), "stdout": out[:limit], "stderr": err[:limit]}, ensure_ascii=False), flush=True)
            except Exception as exc:
                print(json.dumps({"error": type(exc).__name__, "message": str(exc)}), flush=True)
    finally:
        client.close()


if __name__ == "__main__":
    main()
