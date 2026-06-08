"""One-shot VPS deployment script. Run once to set up the bot on a fresh server."""
import os
import sys
import time
import paramiko
from pathlib import Path

VPS_IP = "77.42.83.164"
VPS_USER = "root"
VPS_PASS = "Polybot2026!"
REMOTE_DIR = "/root/market-maker"
LOCAL_DIR = Path(__file__).parent

EXCLUDE = {
    ".git", ".claude", "__pycache__", ".env",
    "deploy_to_vps.py", "test_order_live.py",
    "scripts/create_dw_api_key.py", "cspell.json",
    "*.pyc", ".codex",
}

ENV_CONTENT = open(LOCAL_DIR / ".env").read().replace("DRY_RUN=true", "DRY_RUN=false")


def should_skip(path: Path, base: Path) -> bool:
    rel = path.relative_to(base)
    parts = rel.parts
    for ex in EXCLUDE:
        if ex in parts or rel.name == ex:
            return True
        if ex.startswith("*") and rel.name.endswith(ex[1:]):
            return True
    return False


def run(client: paramiko.SSHClient, cmd: str, timeout: int = 120) -> str:
    print(f"  $ {cmd}")
    _, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode()
    err = stderr.read().decode()
    if out.strip():
        print(f"    {out.strip()[:300]}")
    if err.strip() and "WARNING" not in err and "warning" not in err:
        print(f"    ERR: {err.strip()[:300]}")
    return out


def upload_dir(sftp: paramiko.SFTPClient, local: Path, remote: str):
    try:
        sftp.mkdir(remote)
    except OSError:
        pass
    for item in local.iterdir():
        if should_skip(item, LOCAL_DIR):
            continue
        remote_path = f"{remote}/{item.name}"
        if item.is_dir():
            upload_dir(sftp, item, remote_path)
        else:
            try:
                sftp.put(str(item), remote_path)
                print(f"  upload {item.relative_to(LOCAL_DIR)}")
            except Exception as e:
                print(f"  SKIP {item.name}: {e}")


def main():
    print("=== Connecting to VPS ===")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(VPS_IP, username=VPS_USER, password=VPS_PASS, timeout=30)
    print("Connected.")

    print("\n=== Checking Docker ===")
    out = run(client, "docker --version 2>/dev/null || echo MISSING")
    if "MISSING" in out:
        print("Installing Docker...")
        run(client, "apt-get update -qq", timeout=120)
        run(client, "apt-get install -y -qq ca-certificates curl gnupg", timeout=120)
        run(client, "install -m 0755 -d /etc/apt/keyrings")
        run(client, "curl -fsSL https://download.docker.com/linux/ubuntu/gpg | gpg --dearmor -o /etc/apt/keyrings/docker.gpg --yes")
        run(client, 'echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $VERSION_CODENAME) stable" | tee /etc/apt/sources.list.d/docker.list')
        run(client, "apt-get update -qq", timeout=60)
        run(client, "apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin", timeout=300)
        run(client, "systemctl enable docker && systemctl start docker")
        run(client, "docker --version")
        print("Docker installed.")
    else:
        print("Docker already installed.")

    print(f"\n=== Uploading bot files to {REMOTE_DIR} (tar over SSH) ===")
    import tarfile
    import io

    import base64
    import io
    import tarfile

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for item in LOCAL_DIR.rglob("*"):
            if item.is_dir():
                continue
            if should_skip(item, LOCAL_DIR):
                continue
            arcname = str(item.relative_to(LOCAL_DIR)).replace("\\", "/")
            tar.add(str(item), arcname=arcname)
        env_bytes = ENV_CONTENT.encode()
        info = tarfile.TarInfo(name=".env")
        info.size = len(env_bytes)
        tar.addfile(info, io.BytesIO(env_bytes))
    tar_data = buf.getvalue()
    b64 = base64.b64encode(tar_data).decode()
    print(f"  Archive: {len(tar_data)//1024} KB  base64: {len(b64)//1024} KB  chunks: {len(b64)//40000 + 1}")

    run(client, f"mkdir -p {REMOTE_DIR} && rm -f /tmp/bot.tar.gz.b64")

    # Send in 40 KB base64 chunks via append
    chunk_size = 40000
    chunks = [b64[i:i+chunk_size] for i in range(0, len(b64), chunk_size)]
    for idx, chunk in enumerate(chunks):
        escaped = chunk.replace("'", "'\\''")
        run(client, f"printf '%s' '{escaped}' >> /tmp/bot.tar.gz.b64")
        print(f"  chunk {idx+1}/{len(chunks)}")

    run(client, f"base64 -d /tmp/bot.tar.gz.b64 | tar -xzf - -C {REMOTE_DIR} && rm /tmp/bot.tar.gz.b64 && echo UPLOAD_OK")
    print("  Files uploaded.")

    print("\n=== Building Docker image ===")
    run(client, f"cd {REMOTE_DIR} && docker compose build --no-cache 2>&1 | tail -20", timeout=600)

    print("\n=== Starting bot ===")
    run(client, f"cd {REMOTE_DIR} && docker compose up -d")
    time.sleep(5)
    run(client, f"cd {REMOTE_DIR} && docker compose ps")

    print("\n=== Tail logs (last 30 lines) ===")
    out = run(client, f"cd {REMOTE_DIR} && docker compose logs --tail=30 bot")
    print(out)

    print("\n=== DONE ===")
    print(f"Dashboard: http://{VPS_IP}:8088")
    print(f"Live logs:  ssh root@{VPS_IP}  then:  docker compose -C {REMOTE_DIR} logs -f bot")
    client.close()


if __name__ == "__main__":
    main()
