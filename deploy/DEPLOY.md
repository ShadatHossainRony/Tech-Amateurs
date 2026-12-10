# Deploying Night Watch on the team VPS

The service must be reachable over **HTTPS** and stay up from **10 Dec 22:00 to 12 Dec 22:00 BST**.
It runs as **one process with one worker**, because all of a night's state lives in memory.

There are two ways to deploy. Pick the one that matches the VPS:

| Situation on the VPS | Use |
|---|---|
| Ports 80/443 are free (nothing else serves websites) | **Option A**: our Caddy container gets the HTTPS certificate |
| nginx (or another proxy) already uses 80/443 for other sites | **Option B**: run only the app on `127.0.0.1:8000` and add an nginx site + certbot |

Check with: `sudo ss -ltnp | grep -E ':(80|443)\s'` (no output means the ports are free).

---

## 1. Prerequisites (both options)

```bash
# Docker Engine + Compose plugin (skip if `docker compose version` already works)
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER && newgrp docker

# DNS: point an A record for your domain (e.g. nightwatch.example.com) at the VPS public IP.
# No domain? <VPS-IP>.sslip.io resolves to the IP automatically, e.g. 203.0.113.7.sslip.io
```

## 2. Get the code and configure

```bash
git clone https://github.com/ShadatHossainRony/Tech-Amateurs.git night-watch && cd night-watch
git checkout main            # after the final merge; feat/core-engine until then
cp .env.example .env
nano .env                    # set OPENAI_API_KEY, NW_MODEL, DOMAIN; keep NW_COMPILER_MODE=llm
chmod 600 .env
mkdir -p data
```

## 3A. Option A: Caddy in Docker (ports 80/443 free)

```bash
sudo ufw allow 80,443/tcp 2>/dev/null || true
docker compose up -d --build
docker compose ps            # both 'app' and 'caddy' should be Up (app: healthy)
docker compose logs -f caddy # wait for "certificate obtained successfully"
```

## 3B. Option B: existing nginx on the VPS

```bash
docker compose -f docker-compose.yml -f deploy/compose.app-only.yml up -d --build app
curl -s localhost:8000/health          # {"status":"ok"}
```

nginx site (`/etc/nginx/sites-available/night-watch`):

```nginx
server {
    listen 80;
    server_name nightwatch.example.com;
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_read_timeout 30s;
    }
}
```

```bash
sudo ln -s /etc/nginx/sites-available/night-watch /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d nightwatch.example.com      # adds HTTPS and the redirect
```

## 4. Verify from your laptop

```bash
curl -s https://nightwatch.example.com/health
python -m tests.replay.replay --base-url https://nightwatch.example.com --night tests/fixtures/night_0.json
python -m scripts.load_test  --base-url https://nightwatch.example.com --nights 3 --burst 30
```

All three must pass: health returns `{"status":"ok"}`, Night 0 scores 40/40, and the load test reports no
problems.

## 5. Update (only before 22:00 on 10 Dec)

```bash
git pull && docker compose up -d --build            # Option A
git pull && docker compose -f docker-compose.yml -f deploy/compose.app-only.yml up -d --build app   # Option B
```

**After 22:00: no pulls, no rebuilds, no restarts unless the service is down.**

## 6. Watch it during the 48-hour window

```bash
docker compose ps
docker compose logs --since 30m app | grep -E "ERROR|Traceback" | tail
curl -s -o /dev/null -w "%{http_code}\n" https://nightwatch.example.com/health
```

Both containers use `restart: unless-stopped`, so they come back after a crash or a VPS reboot. A restart loses
only the nights running at that moment. Compiled rules are cached in `./data` and survive restarts.
