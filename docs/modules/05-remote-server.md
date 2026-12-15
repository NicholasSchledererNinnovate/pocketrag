# Module 5: Treat the Mac as a remote server

**Goal:** run the stack on a machine you don't sit at, the way you would a server in a
data centre, and operate it from another computer.

## 1. Make the Mac a headless server

1. **SSH:** System Settings → General → Sharing → turn on **Remote Login**.
2. **Key-only login:** from your other computer, `ssh-keygen -t ed25519` then
   `ssh-copy-id you@mac.local`. Then, on the Mac, set `PasswordAuthentication no` in a file
   under `/etc/ssh/sshd_config.d/`.
3. **Don't sleep:** System Settings → Energy → prevent automatic sleeping when the display
   is off (or `sudo pmset -a sleep 0`). Keep it plugged in.
4. **Ollama on boot:** the Ollama app starts at login; or `brew services start ollama`.

## 2. Reach it from anywhere, without opening ports

Install [Tailscale](https://tailscale.com) on both machines and sign in. Each gets a stable
private address (`100.x.y.z`) and a name such as `mac`. Nothing is exposed to the internet.

```bash
ssh you@mac                    # works from a café, over Tailscale
```

## 3. Operate it remotely

```bash
# Deploy the Docker stack onto the Mac from your laptop (uses a Docker SSH context)
./lab remote you@mac up
./lab remote you@mac ps
./lab remote you@mac logs

# Use the API as if it were local: forward port 8000 over SSH
ssh -N -L 8000:127.0.0.1:8000 you@mac
curl localhost:8000/ready
```

Or log in and run things there: `ssh you@mac`, then `cd pocketrag && ./lab up`. Use `tmux`
so the process survives when you disconnect.

## Security rules worth saying out loud in an interview

- The API and Ollama have **no authentication**. Bind them to `127.0.0.1` and reach them
  through SSH tunnels or a private network. Security researchers keep finding large numbers
  of Ollama servers open to the internet because `OLLAMA_HOST=0.0.0.0` was set on a public
  machine.
- Key-only SSH, no passwords.
- Least exposure: publish ports on `127.0.0.1` in Compose (`compose.yml` already does).

## Exercises

1. From a second machine, deploy with `./lab remote`, run `./lab smoke` through the tunnel.
2. Reboot the Mac. What comes back by itself, and what doesn't? Fix what doesn't
   (`restart: unless-stopped` covers the containers; Docker Desktop must start at login).

## 4. Live-reload development on the server

For a server you develop on, run the API straight from the source folder so changes go live
without rebuilding the image:

```bash
# on the server, once: make plain `docker compose` include the dev overlay
echo "COMPOSE_FILE=compose.yml:compose.dev.yml" >> .env
docker compose up -d

# make the server's checkout accept pushes into its working tree, once
git config receive.denyCurrentBranch updateInstead
```

Then from your laptop: `git remote add server you@mac:ai-architects` and `git push server`.
The push updates the files on the server, and uvicorn restarts the API within about a second.
Rebuild (`docker compose up -d --build`) only when `pyproject.toml` changes, and re-index
(`docker compose run --rm ingest`) when the documents change.
