# Deployment Guide - Waypost

This guide covers deploying Waypost to production environments.

---

## Upgrading a pre-rebrand `hengjiams` deployment

The project was renamed from `hengjiams` / HengJi AMS to `waypost` / Waypost. A
server provisioned before this change still carries the old identifiers, so the
rest of this guide will not match it. Apply the following once, in a maintenance
window, **after** taking a `pg_dump`. No schema is touched - this is purely a
rename of the database, role, paths and service units.

```bash
# 1. Stop the app: renaming a PostgreSQL database requires zero connections.
sudo systemctl stop hengjiams

# 2. Rename the database and its owning role.
sudo -u postgres psql -c 'ALTER DATABASE hengjiams_db RENAME TO waypost_db;'
sudo -u postgres psql -c 'ALTER ROLE hengjiams_django RENAME TO waypost_django;'

# 3. Rename the OS account, deploy directory, log directory and backup paths.
sudo usermod -l waypost hengjiams_django 2>/dev/null || sudo usermod -l waypost hengjiams
sudo groupmod -n waypost hengjiams
sudo mv /opt/hengji-ams /opt/waypost
sudo mv /var/log/hengjiams /var/log/waypost
sudo mv /backups/hengjiams /backups/waypost
sudo mv /opt/scripts/hengjiams-backup.sh /opt/scripts/waypost-backup.sh

# 4. Rename the systemd unit and nginx site, then fix the paths inside them:
#    WorkingDirectory/ExecStart -> /opt/waypost, User/Group -> waypost,
#    gunicorn target -> waypost.wsgi:application, alias -> /opt/waypost/...
sudo mv /etc/systemd/system/hengjiams.service /etc/systemd/system/waypost.service
sudo mv /etc/nginx/sites-available/hengjiams /etc/nginx/sites-available/waypost
sudo ln -s /etc/nginx/sites-available/waypost /etc/nginx/sites-enabled/waypost
sudo rm /etc/nginx/sites-enabled/hengjiams

# 5. Update /opt/waypost/.env - DJANGO_SETTINGS_MODULE=waypost.settings,
#    DATABASE_NAME=waypost_db, DATABASE_USER=waypost_django.

# 6. Pull the rebranded code, reinstall, recompile translations, restart.
cd /opt/waypost && git pull
sudo -u waypost /opt/waypost/.venv/bin/pip install -r requirements.txt
sudo -u waypost /opt/waypost/.venv/bin/python compile_translations.py
sudo -u waypost /opt/waypost/.venv/bin/python manage.py collectstatic --noinput
sudo systemctl daemon-reload && sudo systemctl enable --now waypost
sudo nginx -t && sudo systemctl reload nginx

# 7. Update the cron/systemd timer that calls the backup script (new path).
```

Each developer machine needs the same three things: pull the branch (the
`hengjiams/` package is now `waypost/`), update the local `.env`
`DJANGO_SETTINGS_MODULE`, and recreate the venv if it was built with an editable
install. Local SQLite needs no rename - `db.sqlite3` is path-independent.

> ℹ️ **Repository:** the GitHub repository has been renamed to
> `sean7084/Waypost`. GitHub redirects the old URL, but every clone should still
> run `git remote set-url origin https://github.com/sean7084/Waypost.git` so
> pushes do not depend on the redirect.
>
> The old **conda** environment (`HengjiAMS1`) has been removed - development now
> runs entirely on the repo-local `.venv` (`python -m venv .venv`). The only
> lingering conda awareness is `CONDA_PREFIX`, which `waypost/runtime_setup.py`
> still probes as one optional candidate location for the WeasyPrint GTK DLLs;
> it is simply skipped when that variable is unset.

---

## Prerequisites

- **Server**: Ubuntu 24.04 LTS (recommended) or a compatible Linux instance
- **Memory**: Minimum 4GB RAM (8GB recommended)
- **CPU**: 2+ cores
- **Storage**: 20GB+ SSD space
- **Python**: 3.12.16, pinned identically in dev, CI and prod (Ubuntu 24.04's stock `python3.12` is 3.12.3; the app image is `python:3.12.16-slim-bookworm`; Django 5.2.8 — see `requirements.txt`)
- **Database**: PostgreSQL 14+ (production). SQLite remains the zero-config default for local development.
- **Cache**: Redis 6+ (production, via `django-redis`). Local development falls back to an in-memory cache.
- **Web Server**: Nginx (serves `/static/` and `/media/` directly)
- **WSGI Server**: Gunicorn

> ✅ **Production dependencies are pinned in `requirements.txt`**: `gunicorn`, `psycopg2-binary`, `whitenoise`, `django-redis`, `redis`. `gunicorn` carries a `sys_platform != 'win32'` marker, so a single `pip install -r requirements.txt` works on both Windows (dev) and Ubuntu (prod) — Windows simply skips gunicorn.

---

## Environment Options

### Option 2: Docker Compose — the production path

`docker/Dockerfile` + `docker-compose.yml` package Gunicorn, the WeasyPrint native
libraries, LibreOffice and the CJK fonts into one image, with PostgreSQL 16 and
Redis 7 as sibling services. This is how the production ECS runs Waypost, and it
is what [`RELEASE_PROCEDURE.md`](RELEASE_PROCEDURE.md) §6 deploys. See the
"Option 2" section below.

### Option 1: Manual Installation

Bare-metal venv + systemd + host PostgreSQL. Still supported, and still the right
choice where Docker is unavailable or where you want the app to run as its own
system service. Note that the two options use **different paths** (`/opt/waypost`
vs `/srv/waypost/app`), so pick one and keep the runbooks consistent with it.

---

## Option 1: Manual Installation Steps

### Step 1: System Setup

```bash
# Update system packages
sudo apt update && sudo apt upgrade -y

# Install dependencies
sudo apt install -y \
    python3.12 python3.12-venv python3-pip \
    postgresql postgresql-contrib \
    nginx redis-server \
    git curl wget build-essential libpq-dev

# Create system user for application
sudo adduser --system --no-create-home waypost
```

### Step 2: PostgreSQL Database Setup

```bash
# Switch to postgres user
sudo -u postgres psql

-- Create database and user
CREATE DATABASE waypost_db;
CREATE USER waypost_django WITH PASSWORD 'your_secure_password_here';
GRANT ALL PRIVILEGES ON DATABASE waypost_db TO waypost_django;
ALTER DATABASE waypost_db OWNER TO waypost_django;
\q
```

### Step 3: Clone Repository

```bash
cd /opt
sudo git clone https://github.com/your-org/waypost.git
sudo chown -R waypost:waypost /opt/waypost
cd /opt/waypost

# Install Python dependencies
python3.12 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
```

### Step 4: Configure Environment Variables

The app loads a repo-local **`.env`** file automatically (`waypost/runtime_setup.py::load_local_env`, called by `manage.py`, `wsgi.py`, and `asgi.py`). Create it with the variables that `settings.py` **actually reads**:

```bash
cat > /opt/waypost/.env << EOF
DJANGO_SETTINGS_MODULE=waypost.settings

# Django core (REQUIRED in production)
DJANGO_SECRET_KEY=${RANDOM_SECRET_KEY_GENERATED_HERE}
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=yourdomain.com,www.yourdomain.com
# Encrypts stored mailbox/SMTP credentials at rest (Fernet). REQUIRED when DEBUG=False.
DJANGO_FIELD_ENCRYPTION_KEY=${FERNET_KEY_GENERATED_HERE}

# Database (defaults to SQLite if omitted; set these for PostgreSQL)
DATABASE_ENGINE=django.db.backends.postgresql
DATABASE_NAME=waypost_db
DATABASE_USER=waypost_django
DATABASE_PASSWORD=your_secure_password_here
DATABASE_HOST=localhost
DATABASE_PORT=5432

# Cache (Redis) - production
DJANGO_REDIS_CACHE_URL=redis://127.0.0.1:6379/1

# RFQ LLM (any provider; the endpoint decides)
RFQ_LLM_API_KEY=${YOUR_LLM_API_KEY}
RFQ_LLM_API_URL=https://api.minimaxi.com/anthropic/v1/messages
RFQ_LLM_MODEL=MiniMax-M2.7-highspeed
RFQ_LLM_MONTHLY_BUDGET_CNY=200
RFQ_LLM_REQUIRE_AUTHORIZED_SENDER=0
# An existing .env may still carry the retired minimax_token_plan_key /
# MINIMAX_RFQ_* names: they are read for one more release and log a
# deprecation warning when one of them wins over the name above.

# Safety override for non-production email testing (leave empty in prod)
TEST_OUTBOUND_EMAIL_OVERRIDE=
EOF
```

> ✅ **Safety guard:** if `DJANGO_DEBUG=False` while `DJANGO_SECRET_KEY` is unset (still the insecure dev fallback), Django raises `ImproperlyConfigured` at startup. This prevents shipping an insecure key. The same applies to `DJANGO_FIELD_ENCRYPTION_KEY`, which encrypts stored mailbox/SMTP credentials (see `accounts/crypto.py`).
>
> 📧 **Email:** outbound email is **not** configured via env vars. It is sent through each user's mailbox settings (`accounts.models.UserMailboxSettings`, stored in the database) with a Django email fallback. There is no `EMAIL_HOST`/`EMAIL_PORT`/etc. in `settings.py`.
>
> 🪟 **WeasyPrint:** `WEASYPRINT_DLL_DIRECTORIES` / `MSYS2_ROOT` are **Windows-only** runtime overrides. On Linux, install the native Pango/GTK libraries instead (see Troubleshooting).

Generate secret key:
```bash
python3.12 -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Generate field encryption key (Fernet, for stored mailbox/SMTP credentials):
```bash
python3.12 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### Step 4b: Provision Document Templates (Required)

The `template_files/` directory is **excluded from Git** (`.gitignore`), so it must
be copied to the server separately. What each file is actually used for, verified
against the code rather than assumed:

| Expected file | Used by | Behaviour when missing |
|---------------|---------|------------------------|
| `template_files/quotation_template.xlsx` | `quotations/services.py::fill_quotation_template` | Raises `FileNotFoundError`. **That function currently has no callers** — quotation PDFs are rendered from HTML by WeasyPrint (`quotations/views.py::generate_quotation_pdf`), so nothing breaks today. |
| `template_files/签收单 template.xlsx` | `deliveries/services.py::fill_delivery_template`, called from `invoices/services.py::collect_email_attachments` | The delivery Excel/PDF attachments are **silently omitted** from the invoice dispatch email. As of 2026-10 this file is not present in the development copy either — only `签收单 template.pdf` is. Obtain the `.xlsx` from the business owner before relying on invoice dispatch attachments; the omission is now logged as a warning rather than swallowed. |
| `template_files/invoice information template.xlsx` | `invoices/services.py::fill_invoice_template` | Raises `FileNotFoundError`. |

Copy the templates from a secure internal source into the deployment's
`template_files/` directory before first run (`/opt/waypost/template_files/` for
Option 1, `${WAYPOST_DATA_DIR}/template_files/` for Option 2 — the compose file
bind-mounts it read-only). They are **not** distributed with the repository.

### Step 5: Run Migrations

```bash
source .venv/bin/activate
python manage.py migrate
python manage.py collectstatic --noinput
```

> 📦 **Migrating existing data from SQLite?** If your development `db.sqlite3` holds real data that must move to PostgreSQL, follow [`DATABASE_MIGRATION.md`](DATABASE_MIGRATION.md): `dumpdata` → `migrate` → `loaddata` → sequence reset. `collectstatic` above is required for the WhiteNoise manifest storage.

### Step 6: Create Superuser

```bash
python manage.py createsuperuser
# Follow prompts for username, email, and password
```

### Step 7: Configure Gunicorn

Create systemd service file:

```bash
sudo nano /etc/systemd/system/waypost.service
```

Add content:

```ini
[Unit]
Description=Waypost Gunicorn daemon
After=network.target postgresql.service

[Service]
User=waypost
Group=waypost
WorkingDirectory=/opt/waypost
ExecStart=/opt/waypost/.venv/bin/gunicorn \
    --access-logfile - \
    --error-logfile /var/log/waypost/gunicorn-error.log \
    --capture-output \
    --timeout 120 \
    --workers 4 \
    --bind 127.0.0.1:8000 \
    waypost.wsgi:application

Restart=on-failure

[Install]
WantedBy=multi-user.target
```

Enable and start service:

```bash
sudo systemctl daemon-reload
sudo systemctl enable waypost
sudo systemctl start waypost
sudo systemctl status waypost
```

### Step 8: Configure Nginx

Create Nginx config:

```bash
sudo nano /etc/nginx/sites-available/waypost
```

Add content:

```nginx
server {
    listen 80;
    server_name yourdomain.com www.yourdomain.com;
    
    # Static files (from `manage.py collectstatic`). WhiteNoise gives hashed
    # filenames, so they can be cached immutably for a year.
    location /static/ {
        alias /opt/waypost/staticfiles/;
        access_log off;
        expires 1y;
        add_header Cache-Control "public, immutable";
    }
    
    # Media files
    location /media/ {
        alias /opt/waypost/media/;
        expires 30d;
    }
    
    # Proxy to Gunicorn
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_connect_timeout 60s;
        proxy_send_timeout 60s;
        proxy_read_timeout 60s;
    }
    
    # Security headers
    add_header X-Frame-Options "SAMEORIGIN";
    add_header X-Content-Type-Options "nosniff";
    add_header X-XSS-Protection "1; mode=block";
}

# Redirect HTTP to HTTPS (if SSL enabled)
server {
    listen 443 ssl http2;
    server_name yourdomain.com www.yourdomain.com;
    
    ssl_certificate /etc/letsencrypt/live/yourdomain.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/yourdomain.com/privkey.pem;
    
    include /etc/letsencrypt/options-ssl-nginx.conf;
    ssl_dhparam /etc/letsencrypt/ssl-dhparams.pem;
    
    # ... same location block as above ...
}
```

Enable site and restart Nginx:

```bash
sudo ln -s /etc/nginx/sites-available/waypost /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl restart nginx
```

### Step 9: SSL Certificate (Let's Encrypt)

```bash
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d yourdomain.com -d www.yourdomain.com
```

Auto-renewal test:

```bash
sudo certbot renew --dry-run
```

### Step 10: Mailbox Sync (In-Process Thread)

Mailbox synchronization runs as an **in-process background thread** — but only
under `runserver`. `accounts/apps.py::AccountsConfig.ready` returns early unless
`sys.argv[1] == 'runserver'` **and** `RUN_MAIN == 'true'`, so:

- Implementation: `accounts/mailbox_sync.py` (`start_mailbox_sync_thread`, `maybe_auto_sync_mailbox`).
- Development (`runserver`): the thread starts once and polls every
  `SYNC_INTERVAL_SECONDS` (≈5 minutes).
- **Production (Gunicorn, with or without Docker): the thread never starts.**
  That is deliberate — see the ×3 worker trap in [2.11](#211-unattended-mailbox-sync).
- Scope when it does run: only mailboxes with `is_active = true` **and**
  `auto_sync_enabled = true` (`accounts.models.UserMailboxSettings`).

Sync also happens on demand: `accounts/views.py` calls `maybe_auto_sync_mailbox`
when a user opens their mailbox view, so an active user keeps their own mailbox
fresh. Unattended polling is `python manage.py sync_mailboxes`, driven by
`docker/systemd/waypost-mailbox-sync.timer`; the install and verification steps
are in [2.11](#211-unattended-mailbox-sync). Without that timer the app still
works — mail is simply only ingested when someone looks, which is what production
did until issue #24 was closed.

> ℹ️ The previous warning about "each Gunicorn worker starting its own thread" no
> longer applies: the `runserver` guard makes duplicate syncing impossible. The
> trade-off is that automatic syncing is off in production entirely, and is
> recovered by the timer rather than by removing the guard.

---

## Option 2: Docker Compose Deployment (production)

This is how the production ECS runs Waypost. Everything the app needs — Gunicorn,
WeasyPrint's native libraries, LibreOffice for xlsx→PDF, and CJK fonts — lives in
the image, so the host needs no Python, no PostgreSQL and no font packages
installed on Waypost's behalf.

| Asset | Purpose |
|-------|---------|
| `docker/Dockerfile` | Multi-stage: `deps` builds the venv, `runtime` adds the native libraries. Asserts at build time that `soffice` exists and that a Chinese string actually renders, so a missing font fails the build instead of shipping empty boxes. |
| `docker-compose.yml` | `app` + `db` (postgres:16) + `redis` (redis:7). At the repository root on purpose — the header comment explains why. |
| `docker/entrypoint.sh` | `migrate` → `collectstatic` → `exec gunicorn`. |
| `docker/nginx/waypost.conf` | Host Nginx site: ACME webroot, `/media/` aliases, proxy headers. |
| `docker/bin/ci-deploy.sh` | The tag-promoted deploy script CI runs over SSH. |
| `.dockerignore` | Keeps `.env`, `media/`, `db.sqlite3` and QA screenshots out of the image. |

### 2.1 Co-hosting on a shared machine

Waypost serves `waypost.istore-tech.cn` → `127.0.0.1:8000`. The ECS used to host a
second application (Helpdesk); it was retired on 2026-12-24, and the `ams`
hostname that Waypost shared with it was retired in the same window. Two
properties still shape the host:

1. **Nginx multiplexes 443 by SNI.** The `waypost` site block carries an exact
   `server_name`; the public port is not a scarce resource. The bare-IP
   `default_server` on 80/443 belongs to `/etc/nginx/sites-available/bare-ip`
   (it 301s every unknown Host to waypost and serves the short-lived IP
   certificate's ACME webroot).
   > ⚠️ Never add `default_server` to `docker/nginx/waypost.conf`. Only one
   > server block per listen socket may hold it; a second one fails `nginx -t`
   > with `duplicate default server`.
2. **A dedicated Linux user with its own rootless Docker daemon.** Waypost runs
   under `deploy` with its own rootless daemon; `deploy` has no `sudo` and is
   not in any docker group.

### 2.2 Host prerequisites

```bash
# As an administrator, once.
sudo adduser --disabled-password --gecos "" deploy     # NOT in sudo, NOT in docker
grep deploy /etc/subuid /etc/subgid || \
  sudo usermod --add-subuids 165536-231071 --add-subgids 165536-231071 deploy
sudo loginctl enable-linger deploy                     # daemon must survive reboot

# Directories. Code and compose under /srv, runtime data under the home of the
# user whose daemon runs the stack (see 2.3).
sudo mkdir -p /srv/waypost/{app,bin,backups/pg}
sudo chown -R deploy:deploy /srv/waypost
```

Then, **as `deploy`**, install the rootless daemon and configure it *before* the
first start so the log rotation and registry mirrors are in place from the outset:

```bash
mkdir -p ~/.config/docker
cat > ~/.config/docker/daemon.json <<'EOF'
{
  "registry-mirrors": ["https://docker.1panel.live"],
  "log-driver": "json-file",
  "log-opts": { "max-size": "20m", "max-file": "5" }
}
EOF

dockerd-rootless-setuptool.sh install
systemctl --user enable --now docker
docker info | grep -i rootless        # must say rootless: true
docker compose version                # the CLI plugin is system-wide
mkdir -p ~/waypost-data/{media,template_files}
```

If the setup tool complains about cgroup delegation, add
`/etc/systemd/system/user@.service.d/delegate.conf` with
`[Service] Delegate=cpu cpuset io memory pids` and `sudo systemctl daemon-reload`.

### 2.3 File ownership under rootless Docker (the trap)

The container runs as **root inside itself**. Under rootless Docker, container
root maps to the host user that owns the daemon — `deploy` — so files written to
the bind-mounted `media/` appear on the host as `deploy:deploy` and everything
just works.

Running the container as an arbitrary non-zero UID instead is what breaks: that
UID lands in the host's subordinate-ID range, the bind mount shows up inside the
container as `nobody:nogroup`, and uploads fail with permission errors that look
like an application bug. Do not "fix" this by `chown`-ing the host directories to
a UID like `10001`.

```bash
# Nginx (www-data) must be able to read media/ without /home/deploy becoming
# world-readable: traverse permission on the home directory, read on the data.
sudo setfacl -m g:www-data:x /home/deploy
setfacl -R -m g:www-data:rX ~/waypost-data/media
# The *default* ACL is what makes files the container creates LATER readable too.
# It is applied to directories only: a default ACL on a regular file is an error,
# so `setfacl -R -m d:...` over the whole tree aborts part-way.
find ~/waypost-data/media -type d -exec setfacl -m d:g:www-data:rx {} +
```

> ⚠️ **Seeding `media/` from a Windows-produced tarball.** `tar -czf` on Windows
> (bsdtar) records directory modes without the owner write bit, and GNU tar's
> `--no-same-permissions` applies the umask as a *mask* — it cannot add that bit
> back. Extraction as an unprivileged user therefore dies with `Cannot mkdir:
> Permission denied` part-way through. Extract as root (or re-archive on Linux),
> then set ownership and modes explicitly.

### 2.4 Production `.env`

Create `/srv/waypost/app/.env` (mode `600`, owner `deploy`). Compose reads this
one file twice: for `${...}` interpolation and as the container's `env_file`.

```bash
DJANGO_SETTINGS_MODULE=waypost.settings
DJANGO_DEBUG=False

# Fail-fast: the app refuses to boot without these three groups.
DJANGO_SECRET_KEY=<python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())">
DJANGO_FIELD_ENCRYPTION_KEY=<python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())">
WECHAT_MINI_APPID=wx________________
WECHAT_MINI_APPSECRET=________________________________
JWT_SIGNING_KEY=<openssl rand -base64 48>

DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost,waypost.istore-tech.cn
# Required behind Nginx, otherwise every POST fails CSRF with 403.
DJANGO_SECURE_PROXY_SSL_HEADER=1
DJANGO_CSRF_TRUSTED_ORIGINS=https://waypost.istore-tech.cn

POSTGRES_DB=waypost_db
POSTGRES_USER=waypost_django
POSTGRES_PASSWORD=<openssl rand -base64 24>
WAYPOST_DATA_DIR=/home/deploy/waypost-data

RFQ_LLM_API_KEY=<key>
TEST_OUTBOUND_EMAIL_OVERRIDE=

# Internal mirrors: same packages, no public bandwidth cost.
APT_MIRROR=mirrors.cloud.aliyuncs.com
PIP_INDEX_URL=http://mirrors.cloud.aliyuncs.com/pypi/simple/
PIP_TRUSTED_HOST=mirrors.cloud.aliyuncs.com
```

Do **not** set `DATABASE_*` or `DJANGO_REDIS_CACHE_URL`: `docker-compose.yml`
derives the DSN from `POSTGRES_*` and hardcodes the cache URL to the `redis`
service name, so the app and the database container cannot disagree.

> 🔐 `DJANGO_FIELD_ENCRYPTION_KEY` encrypts stored mailbox/SMTP credentials
> (`accounts/crypto.py`). Losing it makes them unrecoverable even from a good
> database backup; changing it invalidates every stored credential. Back it up
> separately per [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md) §6.

### 2.5 Build and start

```bash
sudo -u deploy git clone https://github.com/sean7084/Waypost.git /srv/waypost/app
# .env, template_files/ and media/ are provisioned separately (2.4, Step 4b).

cd /srv/waypost/app
docker compose build --pull app
docker compose up -d
docker compose ps                      # db + redis healthy, app healthy
docker compose logs --tail=100 app     # entrypoint: migrate, collectstatic, gunicorn
curl -s http://127.0.0.1:8000/healthz/ # {"status":"ok","database":"ok","cache":"ok",...}
```

The image is tagged `waypost-app:${TAG:-latest}`; passing `TAG=v0.2.0` makes
`docker image ls` a deploy history and a rollback a re-tag rather than a rebuild.

### 2.6 Nginx and TLS

**Order matters: issue the certificate first.** `nginx -t` fails when
`ssl_certificate` points at a missing file, and this Nginx is shared — a broken
config takes the other application down with it.

1. Decide the validation method by testing it, not by guessing. Create
   `/var/www/letsencrypt-ams/.well-known/acme-challenge/probe`, install the
   `:80` half of the site, and fetch
   `http://waypost.istore-tech.cn/.well-known/acme-challenge/probe` from outside.
   - **200 with the probe text** → HTTP-01 with the system certbot into
     `/etc/letsencrypt`, which `certbot.timer` then renews automatically:
     ```bash
     sudo certbot certonly --webroot -w /var/www/letsencrypt-ams \
       --cert-name waypost.istore-tech.cn -d waypost.istore-tech.cn \
       -m <ops-email> --agree-tos --no-eff-email \
       --deploy-hook "systemctl reload nginx"
     ```
   - **403 / 301 / timeout** (this host has a documented history of HTTP-01
     interception on domain names) → DNS-01 instead, and switch the two
     `ssl_certificate*` lines in `docker/nginx/waypost.conf` to the commented
     DNS-01 paths. Renewal is then manual or via AliDNS hooks.
2. Install the site and reload:
   ```bash
   sudo install -m 644 docker/nginx/waypost.conf /etc/nginx/sites-available/waypost
   sudo ln -s /etc/nginx/sites-available/waypost /etc/nginx/sites-enabled/waypost
   sudo nginx -t && sudo systemctl reload nginx
   ```

   CI never installs or reloads this file. Any change under `docker/nginx/` —
   for example the KB-specific 200m cap on the two multipart KB routes
   (`/…/hongwen/kb/upload/` and `/…/hongwen/kb/documents/<id>/replace/`), while
   every other route keeps the 20m global cap — takes effect only after the
   manual install + `nginx -t` + reload above. Keep that 200m in sync with
   `HONGWEN_KB_MAX_UPLOAD_MB` in `waypost/settings.py`
   (`tests/test_nginx_conf.py` guards both).

3. **Prove the bare-IP catch-all still works** — it is the remaining co-tenant:
   ```bash
   curl -s -o /dev/null -w 'waypost=%{http_code}/%{ssl_verify_result}\n' https://waypost.istore-tech.cn/healthz/  # 200/0
   curl -s -o /dev/null -w 'bareip=%{http_code}/%{ssl_verify_result}\n'  https://47.120.31.129/                  # 301/0
   ```

Static files are served by WhiteNoise inside the container, not by Nginx;
`/media/` is served by Nginx from the bind mount, because Django's `static()`
helper returns nothing when `DEBUG=False`.

### 2.7 Data migration

Follow [`DATABASE_MIGRATION.md`](DATABASE_MIGRATION.md); under Compose the
server-side commands run through the container:

```bash
docker compose up -d db && sleep 5
docker compose cp waypost_data.json app:/tmp/
docker compose exec -T app python manage.py loaddata /tmp/waypost_data.json
docker compose exec -T app python manage.py sqlsequencereset \
  accounts assets companies quotations purchases deliveries invoices \
  inspections products users reports \
  | docker compose exec -T db psql -U waypost_django -d waypost_db
```

Stage the fixture outside the checkout (e.g. `/srv/waypost/incoming/`), not in
`/srv/waypost/app/`: `ci-deploy.sh` runs `git clean -ffd` there on every deploy.

> ⚠️ **Fernet keys do not travel.** A development database encrypts mailbox/SMTP
> credentials with a key derived from `SECRET_KEY` (`accounts/crypto.py::_resolve_key`)
> — and in development that is the public `django-insecure-` fallback committed to
> this repository. Production must use a freshly generated
> `DJANGO_FIELD_ENCRYPTION_KEY`, which means those rows will not decrypt after a
> migration (`decrypt_secret` returns `''` silently, so it looks like a
> mail-server fault). Re-enter the credentials through the UI after cutover, or
> write a one-off re-encryption step. Never ship the development-derived key to
> production: anyone with the repository can compute it.

### 2.8 CI/CD (tag-promoted)

`.github/workflows/deploy-ecs.yml` implements the promotion model from
[`RELEASE_PROCEDURE.md`](RELEASE_PROCEDURE.md): merging to `main` only proves the
image still builds; **production deploys when an annotated tag `v*` is pushed.**

| Trigger | Jobs |
|---------|------|
| `pull_request` | `image-validate` — builds the `deps` stage only (upstream mirrors, not Aliyun: the runners are nowhere near cn-heyuan) |
| `push: tags: v*` | `preflight` (Django checks, `makemigrations --check`, ruff) → `deploy` |
| `workflow_dispatch` | same as a tag push, for redeploys and rollback drills |

The `deploy` job opens an SSH session and runs `/srv/waypost/bin/ci-deploy.sh <tag>`.
The script snapshots the running image as `waypost-app:rollback`, takes a
`pg_dump` checkpoint, checks out the tag, builds, restarts, and gates on
`/healthz/` — first on loopback, then through Nginx. A failed loopback gate
rolls the image back automatically; a failed public gate does **not** (the app is
healthy, the edge is not, and rolling back cannot fix that) but still fails the
run. The database is never restored automatically: see §8/§9 of
`RELEASE_PROCEDURE.md` for why that decision belongs to a human.

**Credentials.** Generate the keypair outside the repository:

```powershell
ssh-keygen -t ed25519 -C waypost-ci-deploy -f "$env:TEMP\waypost_deploy_key" -N '""'
ssh-keyscan -p 49153 <host> > "$env:TEMP\waypost_known_hosts"
```

Install the public half in `/home/deploy/.ssh/authorized_keys`, prefixed with
`restrict` (no pty, no agent or port forwarding, no user rc). A second entry — the
operator key used by `scripts/deploy-dev-to-ecs.ps1` — sits alongside it without
`restrict`, so a human can get a shell for troubleshooting:

```bash
sudo install -d -m 700 -o deploy -g deploy /home/deploy/.ssh
sudo install -m 600 -o deploy -g deploy /dev/stdin /home/deploy/.ssh/authorized_keys <<'EOF'
restrict ssh-ed25519 AAAA... waypost-ci-deploy
ssh-ed25519 BBBB... operator-waypost-deploy
EOF
```

The operator key is deliberately the **same** key already authorised for the `sean`
account, so there is no extra private key to look after. Compare fingerprints with
`ssh-keygen -lf` before installing, and never retype a public key by hand.

Then set the repository secrets (`gh secret set <name> --repo sean7084/Waypost`):
`ECS_DEPLOY_HOST`, `ECS_DEPLOY_PORT`, `ECS_DEPLOY_SSH_KEY`, `ECS_DEPLOY_KNOWN_HOSTS`.
Delete the local private key afterwards.

The deploy account name is **not** a secret. It is read from the repository
*variable* `ECS_DEPLOY_USER` with a default of `deploy`
(`${{ vars.ECS_DEPLOY_USER || 'deploy' }}`), because storing the word `deploy` as a
secret made Actions mask that word throughout the logs — step names rendered as
"Run the *** script on the ECS" and the summary heading as "Waypost production
***", which is exactly the log you need legible during a failed release.

Finally install the script **outside** the git checkout, so that a broken script
version cannot be shipped by the pipeline that depends on it:

```bash
sudo install -d -m 755 -o deploy -g deploy /srv/waypost/bin
sudo install -m 755 -o deploy -g deploy /srv/waypost/app/docker/bin/ci-deploy.sh /srv/waypost/bin/
```

Re-install it by hand whenever `docker/bin/ci-deploy.sh` changes — or just run
`scripts/deploy-dev-to-ecs.ps1` once, which installs the copy from the ref it is
deploying before running it.

> ⚠️ **Firewall interaction.** GitHub-hosted runners use dynamic IPs. If SSH is
> ever restricted to known source addresses at the security-group or `ufw` level,
> this pipeline stops working — move to a self-hosted runner in that case rather
> than widening the rule.

#### When github.com is unreachable from the host

`git fetch` talks to github.com's **apex** host, and from this network that host is
intermittently unreachable while its subdomains stay fine. Measured 2026-10-13:
`https://github.com/` timed out on 5 of 5 attempts (once with TLS complete at
0.199 s but no HTTP response ever arriving) and `git ls-remote` failed twice, while
`api.github.com` answered 200 in 0.33 s and `codeload.github.com` served the v0.2.0
tarball — 7.3 MB in 1.4 s. Two releases were lost to this before the fallback
existed.

So `ci-deploy.sh` retries the fetch (`FETCH_ATTEMPTS`, default 4, escalating
20/40/60 s — bounded by the deploy job's `timeout-minutes: 25`) and, if that still
fails, falls back to the tarball:

1. Resolve the ref through `api.github.com`, which yields the commit SHA **and its
   tree SHA**.
2. Download `https://codeload.github.com/<owner>/<repo>/tar.gz/refs/tags/<tag>`
   (or `refs/heads/<branch>`, or a bare SHA).
3. Recompute the git tree hash of the extracted files with a throwaway index and
   **require it to equal the tree SHA from step 1**. For v0.2.0 both sides give
   `1523d940f618c5b02072c73f093b9f7840073198`. Tampering is detected: appending one
   byte to a single file, or deleting one file, changes the hash and the deploy is
   refused. TLS to codeload alone would only prove the bytes came from GitHub, not
   that they are the tag.
4. `rsync -a --delete` into the checkout, excluding `.git/` and `.env` and honouring
   `.gitignore`, then **re-verify the tree hash in place** and confirm `.env` is
   still non-empty.
5. Build and health-gate as usual. `deploy.log` records the kind as `tag+tarball`
   (or `untagged-ref+tarball`), so an audit shows how a release reached the host.

Two consequences worth knowing:

- After a tarball deploy the files are the tag's but `.git` still points at the
  previous commit, so `git describe` inside the checkout is **stale by design**. The
  truth is in `/healthz/` (`revision`) and in `deploy.log`. The next git-mode deploy
  reconciles the checkout with `git checkout -f` + `git clean -ffd`.
- The fallback needs `jq` and `rsync` on the host (both installed; the script checks
  and fails with a clear message if either is missing).

Drill it without waiting for an outage — this is a real deploy of the given tag:

```bash
FORCE_TARBALL_SOURCE=1 /srv/waypost/bin/ci-deploy.sh v0.2.0
```

And probe the two hosts if a deploy keeps failing at fetch:

```bash
curl -sS -o /dev/null -w 'apex=%{http_code}\n' --max-time 15 https://github.com/
curl -sS -o /dev/null -w 'api=%{http_code}\n'  --max-time 15 https://api.github.com/
```

`apex=000` with `api=200` is the signature this fallback exists for.

#### Updating the server from `main` without cutting a release

Merging a PR does **not** deploy anything — only a `v*` tag does. To put merged
work on the host for inspection before deciding to release it:

```powershell
.\scripts\deploy-dev-to-ecs.ps1          # origin/main; shows the diff and asks first
```

It runs the same `ci-deploy.sh` with `--allow-untagged`, builds `waypost-app:dev-main`
and logs the deploy as `DEV_OK` rather than `OK`. It needs an SSH key the `deploy`
account accepts: `/home/deploy/.ssh/authorized_keys` holds two entries — the
`restrict`ed `waypost-ci-deploy` key (GitHub Secrets only, unusable from a
workstation) and `operator-waypost-deploy`, which is the **same ed25519 key already
authorised for `sean`**, so the script needs no `-i` and there is no extra private
key to look after.

> ⚠️ There is one database on this host, so a `main` deploy applies `main`'s
> migrations to production data. The script lists them before asking. Full details
> and the release-vs-verification comparison: `RELEASE_PROCEDURE.md` §6.5.

### 2.9 Backups, logs and rollback

- **Logs:** `docker compose logs -f app` (Gunicorn logs to stdout/stderr; the
  daemon's `json-file` driver rotates at 20 MB × 5). Django's own file handler
  writes to `logs/waypost.log` inside the container and rotates at 10 MB × 5.
- **Backups:** see [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md). Nightly
  `pg_dump` from the `db` container plus the `media/` and `template_files/`
  bind mounts, run as `deploy`.
- **Rollback, fastest first:**
  ```bash
  cd /srv/waypost/app
  docker tag waypost-app:rollback waypost-app:rollback-use   # only if you need to keep it
  git checkout -f <previous-tag>
  TAG=<previous-tag> docker compose up -d --no-build app
  ```
  Schema reversibility decides whether that is enough — `RELEASE_PROCEDURE.md` §8
  classifies it into three tiers.

### 2.10 Post-deploy verification

```bash
curl -s https://waypost.istore-tech.cn/healthz/          # 200, database/cache "ok"

# Unprefixed paths 302 to the default language prefix, so follow redirects (-L)
# rather than expecting 200 on the first hop. Measured values:
curl -sL -o /dev/null -w '%{http_code} %{url_effective}\n' \
     https://waypost.istore-tech.cn/accounts/login/      # 200 https://.../en-us/accounts/login/
curl -s -o /dev/null -w '%{http_code} -> %{redirect_url}\n' \
     https://waypost.istore-tech.cn/login/               # 302 -> https://.../en-us/login/
curl -s -o /dev/null -w '%{http_code} %{size_download}\n' \
     https://waypost.istore-tech.cn/zh-cn/accounts/login/  # 200, ~6 KB of HTML
```

> A bare `302` from `/`, `/login/` or `/accounts/login/` is **correct**, not a
> failure: `LocaleMiddleware` redirects to `/en-us/…`. Anything that asserts on
> these URLs must either follow redirects or request a language-prefixed path.
> This trap marked an otherwise healthy deploy `FAILED_EDGE` once already.

Then in a browser: static assets render (an unstyled page means `collectstatic`
did not run or the manifest is stale), **log in and submit any form** — a 403
here means `DJANGO_SECURE_PROXY_SSL_HEADER` or `DJANGO_CSRF_TRUSTED_ORIGINS` is
missing, `/en-us/` and `/zh-cn/` both render, and generating a quotation PDF
shows Chinese glyphs rather than empty boxes.

---

### 2.11 Unattended mailbox sync

Mailbox polling is a **separate timed process**, not part of the web stack:

```bash
python manage.py sync_mailboxes --once --max-runtime 240   # what the timer runs
python manage.py sync_mailboxes --loop --interval 300      # long-running alternative
python manage.py sync_mailboxes --mailbox 42               # one mailbox, for diagnosis
python manage.py rfq_llm_usage --by-mailbox                # what the RFQ AI cost
```

`--once` exits 0 after one pass and prints `synced N mailbox(es), M new
message(s)`. Each pass also prunes `LlmCallRecord` rows older than 180 days
(`--prune-llm-records`), so cost history does not need a second timer.

**Units** — `docker/systemd/waypost-mailbox-sync.service` (oneshot, `docker exec`
into the pinned `waypost_app` container) and `.timer` (`OnUnitActiveSec=5min`).
Install them as *user* units, because the Docker daemon that runs this stack is
rootless and belongs to one unprivileged user; a system-wide unit cannot see its
socket. The units set `XDG_RUNTIME_DIR` and `DOCKER_HOST` themselves, since
systemd starts units with a bare environment and never sources `~/.bashrc` — the
same reason `docker/bin/ci-deploy.sh` exports them. Full install and verification
steps are in the header of each file.

**Why the `runserver` gate in `accounts/apps.py` stays.** Gunicorn runs
`--workers 3` and the per-mailbox lock in `accounts/mailbox_sync.py` is a
process-local dict, so deleting that gate would start three independent pollers:
three times the RFQ LLM spend and three times the duplicate mail processing. The
thread it starts is a development convenience only. Cross-process exclusion is
the command's job, and it uses the Django cache (`waypost:mailbox-sync:lock`,
leased for the interval plus 60 s) — Redis in production, and in development a
per-process cache is fine because nobody runs two timers there.

**Verify one sync per five minutes.** After an hour of the timer running:

```bash
systemctl --user list-timers waypost-mailbox-sync.timer        # last + next activation
journalctl --user -u waypost-mailbox-sync.service --since -1h \
  | grep -c 'synced '                                          # ≈ 12, not 24 or 36
journalctl --user -u waypost-mailbox-sync.service --since -1h \
  | grep 'RFQ LLM' | grep -c 'not attempted\|request failed\|not JSON'
```

The pass writes to the **unit's** journal, not to the container log: `docker exec`
attaches its stdout/stderr to systemd, so `docker logs waypost_app` only ever
shows gunicorn. Use the journal for sync output and for every LLM warning.

A model call that succeeds logs nothing, so the last count is the number of calls
that went wrong. `python manage.py rfq_llm_usage` counts every call and reports
the spend, because `LlmCallRecord` — not the log — is the record of what was paid
for.

A doubled count means a second poller is alive (a stray `runserver`, or `--loop`
and the timer running together); the cache lock makes the loser decline with
`Another mailbox sync holds the lock; nothing done.` rather than duplicate work.
`TimeoutStartSec=300` in the service must stay above `--max-runtime`, otherwise
systemd kills a pass that the command was allowed to take.

Failures are recorded per mailbox on `UserMailboxSettings.last_connection_status`
/ `last_connection_message`, the same fields the mailbox view shows.

### 2.12 Media storage and the OSS cutover

Media is on the local disk, and stays there. `waypost/storage.py` now ships an
Aliyun OSS backend, but it is selected by a gate: `STORAGES['default']` becomes
`WaypostOSSStorage` **only** when all four of `OSS_ENDPOINT`, `OSS_BUCKET_NAME`,
`OSS_ACCESS_KEY_ID` and `OSS_ACCESS_KEY_SECRET` are non-empty in the environment.
With none set, the backend string, `MEDIA_URL` and the nginx `alias` blocks above
are exactly what they have always been, and `oss2` is never imported — which is
why these keys are absent from the §2.4 block instead of commented there.

So there is nothing to do at deploy time for media. The cutover itself — create
the bucket, the RAM policy, the **noncurrent-version lifecycle rule**, sync
`media/`, backfill thumbnails, verify, and only then set the four keys and
restart — is [`OSS_STORAGE.md`](OSS_STORAGE.md). It is an operator-run change on
a host, not a release step, and no deploy in the meantime is affected by it.
Setting one, two or three of the four keys fails at boot with
`ImproperlyConfigured` rather than half-working.

### 2.13 Moving the database to RDS

The compose `db` service is the default, not the requirement. `DATABASE_HOST` and
`DATABASE_PORT` interpolate from `.env` (`${DATABASE_HOST:-db}` / `${DATABASE_PORT:-5432}`), so pointing the
application at another PostgreSQL server is a configuration edit rather than a change to
`docker-compose.yml` — and an unset value resolves to the literal this file used to hardcode, which is why
deploying that interpolation changed nothing on the host.

`DB_CHECKPOINT_MODE` is the other half of the same edit and the reason it cannot be done in two steps: it
tells step 2 of `docker/bin/ci-deploy.sh` which database to dump before a release runs. `auto` (the default)
dumps the compose `db` service, `external` dumps the DSN the app container carries, `none` declares that the
database has managed backups of its own. Both keys are set in the **one** `.env` save, because a host whose
app is on RDS and whose deploys checkpoint the old local database looks healthy and has no restore point.

The runbook — provisioning in the same VPC/vSwitch with no public endpoint, dump → restore → row-count
comparison, the cutover edit, the verification, the 30 days the `waypost_pg_data` volume must be kept, and the
dated follow-up that may retire the `db` service — is [`RDS_MIGRATION.md`](RDS_MIGRATION.md). **Not yet
performed:** no RDS instance exists.

### 2.14 Hongwen (泓问) deployment

Hongwen is the merged customer helpdesk (the standalone FastAPI "Helpdesk" application,
rebranded 泓问). It ships **inside this application**: `hongwen/` models + services,
`api/hongwen_*` customer endpoints with SSE streaming, the staff admin pages under
`/hongwen/`, and the native WeChat client in `hongwen-miniprogram/`. There is no second
container to deploy. The architectural decisions (account reuse, embeddings, SSE,
private media) are ADR-0021…0024 in
[`ARCHITECTURAL_DECISION_RECORDS.md`](ARCHITECTURAL_DECISION_RECORDS.md).

**Database.** The compose `db` service is already `pgvector/pgvector:pg16`
(postgres:16 + the `vector` extension; `docker-compose.yml`). `hongwen/migrations/0002_pgvector`
runs `CREATE EXTENSION IF NOT EXISTS vector` on PostgreSQL and is a no-op on SQLite.
Embeddings are stored as `JSONField` lists and cast to `vector` at query time
(`(embedding::text)::vector <=> CAST(%s AS vector)`), so the same code runs on both
backends; an ivfflat index needs a real `vector` column and is deferred as performance
debt (ADR-0022). Nothing else to provision.

**Private media and KB sources.** Customer uploads, TTS audio and KB attachments live
in `HONGWEN_PRIVATE_MEDIA_ROOT` (compose: `/app/private_media`, bind-mounted from
`${WAYPOST_DATA_DIR}/private`) — deliberately **outside** `MEDIA_ROOT`, because nginx
serves `/media/` world-readable and these files must only leave through authenticated
`FileResponse` views. No nginx location and no www-data ACL is needed for them. KB
*source documents* live in `HONGWEN_KB_SOURCES_DIR` (compose: `/app/kb_sources`, bind
mount `${WAYPOST_DATA_DIR}/kb_sources`); `KBDocument.path` is relative to that root.
Both directories are created by the compose mount; ownership follows the rootless
daemon user (`deploy`), same as `media/` (§2.3).

**Gunicorn / SSE.** The image runs WSGI sync workers with an expanded thread pool:
`--workers 3 --threads 8` (`docker/Dockerfile`). Each open SSE stream holds one
gthread for the whole model turn; 24 threads keep a handful of concurrent customers
from starving the rest of the API. ASGI was considered and rejected (ADR-0023).
nginx already carries the three unbuffered SSE locations
(`/api/v1/hongwen/chat/stream`, `/chat/regenerate/stream`, `/speak/stream`, PR4) with
`proxy_buffering off` and `proxy_read_timeout 300s` matching Gunicorn's `--timeout`.

**Environment.** Everything below is read by `waypost/settings.py`; provider names
are kept verbatim from the standalone helpdesk so its `.env` block lifts across.
Empty values are fine in development — services raise at call time when a key they
actually need is missing.

| Variable | Required | Notes |
|---|---|---|
| `WECHAT_HONGWEN_APPID` | **prod fail-fast** | Hongwen mini program AppID: `wxd152caad9f9c76ef`. Separate from the staff inspection client's `WECHAT_MINI_APPID`; scopes `WeChatIdentity` rows |
| `WECHAT_HONGWEN_APPSECRET` | **prod fail-fast** | From the MP console (开发管理 → 开发设置). Server-side only |
| `WECHAT_HONGWEN_CI_PRIVATE_KEY` | CI/release only | **Not read by Django.** PATH to `private.wxd152caad9f9c76ef.key` for `hongwen-miniprogram/scripts/ci.js` (local upload); GitHub Actions secret holds the key CONTENTS. Legacy fallback name `WECHAT_HELPDESK_CI_PRIVATE_KEY` is still accepted by ci.js only |
| `HONGWEN_PRIVATE_MEDIA_ROOT` / `HONGWEN_KB_SOURCES_DIR` | compose sets | `/app/private_media` / `/app/kb_sources`; dev defaults are repo-local `private_media/` / `kb_sources/` |
| `HONGWEN_TRIAGE_ENABLED` | optional (true) | Gates the guided-triage engine |
| `HONGWEN_REGISTRY_TTL_SECONDS` | optional (900) | TTS/ASR share registries (Redis prod, locmem dev) |
| `HONGWEN_SPEAK_STREAM_IP_WINDOW_SECONDS` / `HONGWEN_SPEAK_STREAM_IP_MAX_HITS` | optional (900 / 30) | Blast-radius IP throttle on `/speak/stream`; the real gate is `can_chat` |
| `QWEN_API_KEY` | for Qwen models | Fallback name `OPENROUTER_API_KEY`. Chat/embeddings/TTS via Qwen |
| `VOLCENGINE_API_KEY` | for Volcengine | Fallbacks `VOLCENGINE_ARK_API_KEY`, `ARK_API_KEY`. ASR/TTS/embeddings |
| `VOLCENGINE_SPEECH_API_KEY` | optional | Falls back to `VOLCENGINE_API_KEY` |
| `PUBLIC_API_BASE_URL` | for Volcengine file ASR | Must be a public HTTPS base the provider can fetch: `https://waypost.istore-tech.cn`. Loopback/private hosts are refused. **It was missing on the host until 2026-12-24, so every `/api/v1/hongwen/transcribe` returned 502** — the Volcengine backup model forces the public-source path even when Qwen is the primary ASR |
| `MODERATION_ENABLED` / `MODERATION_FAIL_OPEN` | optional (true / true) | WeChat msgSecCheck/imgSecCheck with the hongwen appid; no creds → checks skipped |
| `PASSWORD_RESET_EMAIL_ENABLED` + `SMTP_HOST/PORT/USERNAME/PASSWORD/FROM/SECURITY/TIMEOUT_SECONDS` | for customer reset email | Plain-SMTP relay, independent of Waypost's per-mailbox backend |
| `HONGWEN_LEGACY_DSN` / `HONGWEN_LEGACY_UPLOADS_DIR` | migration window only | Legacy PG17 DSN + uploads root for `import_helpdesk` (§2.15). Empty otherwise; the command refuses to run without a DSN |

Optional endpoint/model overrides (empty → vendor defaults / `hongwen.services.llm.model_selector`):
`QWEN_EMBED_URL`, `QWEN_ASR_URL`, `QWEN_TTS_URL`, `QWEN_TTS_AUDIO_FORMAT`,
`QWEN_TTS_SAMPLE_RATE`, `QWEN_WORKSPACE_ID`, `QWEN_DATA_INSPECTION`,
`QWEN_INCLUDE_REASONING`, `QWEN_REFERRER`, `QWEN_TITLE`, `VOLCENGINE_ARK_BASE_URL`,
`VOLCENGINE_EMBED_URL`, `VOLCENGINE_MULTIMODAL_EMBED_URL`, `VOLCENGINE_ASR_SUBMIT_URL`,
`VOLCENGINE_ASR_QUERY_URL`, `VOLCENGINE_TTS_WS_URL`, `VOLCENGINE_ASR_UID`,
`VOLCENGINE_TTS_UID`, `VOLCENGINE_TTS_NAMESPACE`, `VOLCENGINE_ASR_POLL_INTERVAL_SECONDS`,
`VOLCENGINE_ASR_POLL_TIMEOUT_SECONDS`, `PRIMARY_/BACKUP_{TEXT,VISION,ASR,EMBED,TTS,OMNI}_MODEL`,
`QWEN_TTS_DEFAULT_VOICE`, `VOLCENGINE_TTS_DEFAULT_VOICE`, `MODERATION_SCENE`,
`MODERATION_TIMEOUT_SECONDS`.

> 🔴 **Env gap — the current root `.env` does NOT configure Hongwen auth.** It only
> carries the legacy helpdesk names `WECHAT_HELPDESK_ID` and
> `WECHAT_HELPDESK_CI_PRIVATE_KEY`, and the latter points at a key file that is not
> present. Django reads **only** the `WECHAT_HONGWEN_*` names and fails fast in
> production without them. Before the cutover, set in `/srv/waypost/app/.env`:
>
> ```bash
> WECHAT_HONGWEN_APPID=wxd152caad9f9c76ef
> WECHAT_HONGWEN_APPSECRET=<MP console → 开发管理 → 开发设置 → AppSecret>
> ```
>
> and on the release workstation, download the **actual** code-upload key file
> `private.wxd152caad9f9c76ef.key` from the MP console (开发管理 → 开发设置 →
> 小程序代码上传密钥) and set `WECHAT_HONGWEN_CI_PRIVATE_KEY=<path to that file>`.
> The legacy `WECHAT_HELPDESK_*` values cannot substitute: the key file they
> reference is missing, and ci.js needs the real file (or the key contents as the
> GitHub Actions secret).

**Hosts and CSRF.** `DJANGO_ALLOWED_HOSTS` and `DJANGO_CSRF_TRUSTED_ORIGINS` are
env-driven comma lists, so no code change is needed. During the transition both
hostnames were listed; **since 2026-12-24 (ams DNS deleted) the host has only**:

```bash
DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost,waypost.istore-tech.cn
DJANGO_CSRF_TRUSTED_ORIGINS=https://waypost.istore-tech.cn
PUBLIC_API_BASE_URL=https://waypost.istore-tech.cn
```

Keep `127.0.0.1,localhost`: the deploy's loopback health gate sends that Host.

**Staff vs customers.** Legacy helpdesk admin/role users are imported as *customers*
with their `can_*` permission bits preserved; they never become Waypost staff.
Hongwen administration (customers, KB, playbooks) is done by existing Waypost accounts
with `can_manage_hongwen()` (superadmin / IT administrator) through `/hongwen/`. There is
no new "customer role" on `accounts.User` — the presence of a `HongwenProfile` row is
what marks a customer (ADR-0021).

### 2.15 Domain cutover runbook (ams → waypost) and the helpdesk merge

> ✅ **Executed. Final state (2026-12-24):** `ams.istore-tech.cn`'s A record and the
> two leftover `_acme-challenge.{admin,api}.helpdesk` TXT records are deleted; the
> certificate is the single-SAN lineage `waypost.istore-tech.cn`
> (`/etc/letsencrypt/live/waypost.istore-tech.cn/`, HTTP-01; the ams lineage was
> removed with `certbot delete`); the host `.env` lists only waypost (+ loopback)
> and sets `PUBLIC_API_BASE_URL`; `ci-deploy.sh`'s public gate defaults to
> waypost; `waypost-cert-check.sh` checks waypost. Everything below is the
> historical step-by-step of how that was reached — read this box first.

**You run these commands on the production host; this document does not execute
them.** Each phase ends with an observation → conclusion table: run the command,
compare the output, and only then move on. The hostname switch and the data merge
are one window because the Hongwen mini program ships against `waypost.istore-tech.cn`
(`hongwen-miniprogram/config/env.js`), and the inspection client's prod base URL has
been switched in `miniprogram/config/env.js` (it needs a re-release to reach users).

Roles: `sean` owns the legacy helpdesk rootless daemon and its data; `deploy` owns
the Waypost stack (no sudo); root does the cross-owner copies and nginx/certbot.
Host facts: ops KB `instance/waypost.md`, `instance/deployment.md`.

#### Phase 0 — prerequisites (before the window)

1. DNS: an A record `waypost.istore-tech.cn` → `47.120.31.129` (same as ams).
2. WeChat MP console: add `https://waypost.istore-tech.cn` to all three server-domain
   whitelists (request / uploadFile / downloadFile) for **both** mini programs
   (inspection `wx98860eff192ae0a3`, hongwen `wxd152caad9f9c76ef`). Keep ams listed.
3. `.env` on the host: the `WECHAT_HONGWEN_*` pair, the provider keys (§2.14), and the
   two host lists above. The app refuses to boot without the WeChat pair when
   `DJANGO_DEBUG=False` — that fail-fast is the check.
4. The legacy database must be at alembic head (0007: `token_version` +
   `password_reset_codes`); the import selects the final column names.

| Observation (run yourself) | Expected | Conclusion |
|---|---|---|
| `dig +short waypost.istore-tech.cn` | `47.120.31.129` | DNS ready. Anything else → fix the A record first; HTTP-01 cannot pass without it |
| `docker exec helpdesk_app alembic current` (as sean) | `0007 (head)` | Schema ready. Older → `docker exec helpdesk_app alembic upgrade head` first |
| `grep -c WECHAT_HONGWEN /srv/waypost/app/.env` (as deploy) | `2` (appid+secret) | Auth configured. `0` → the next deploy will fail fast; set them now |

#### Phase 1 — certificate (waypost SAN, HTTP-01)

The ams lineage is HTTP-01 with the system certbot and auto-renews via
`certbot.timer`. Expand it to cover waypost (one cert, both SANs). A separate
waypost lineage is equally valid — then point the two `ssl_certificate*` lines in
`docker/nginx/waypost.conf` at it before Phase 2.

Until the new conf is installed, `waypost.istore-tech.cn` on :80 is answered by the
**helpdesk default server**, which 301s everything to https — exactly the trap that
once broke a renewal on this host. So follow the same proven order used for ams
(ops KB `instance/waypost.md` §4): temporary :80-only block → probe → issue → full
conf in Phase 2 → remove the temporary block.

```bash
# root. 1) Temporary :80-only block for the new name (no ssl_certificate lines,
#    so nginx -t cannot fail on a missing cert).
cat > /tmp/waypost-acme.conf <<'EOF'
server {
  listen 80;
  listen [::]:80;
  server_name waypost.istore-tech.cn;
  location ^~ /.well-known/acme-challenge/ {
    root /var/www/letsencrypt-ams;
    default_type "text/plain";
    try_files $uri =404;
  }
  location / { return 301 https://$host$request_uri; }
}
EOF
sudo install -m 644 /tmp/waypost-acme.conf /etc/nginx/sites-available/waypost-acme
sudo ln -sf /etc/nginx/sites-available/waypost-acme /etc/nginx/sites-enabled/waypost-acme
sudo nginx -t && sudo systemctl reload nginx && sleep 3

# 2) Probe from OUTSIDE the host (workstation):
echo probe-waypost | sudo tee /var/www/letsencrypt-ams/.well-known/acme-challenge/probe
curl -s http://waypost.istore-tech.cn/.well-known/acme-challenge/probe

# 3) Expand the existing lineage (both SANs, one cert):
sudo certbot certonly --webroot -w /var/www/letsencrypt-ams \
  --cert-name ams.istore-tech.cn --expand \
  -d ams.istore-tech.cn -d waypost.istore-tech.cn \
  -m sean.liu@istore-tech.com --agree-tos --no-eff-email \
  --deploy-hook "systemctl reload nginx"

openssl x509 -in /etc/letsencrypt/live/ams.istore-tech.cn/fullchain.pem -noout -text \
  | grep -A1 'Subject Alternative Name'
sudo certbot renew --cert-name ams.istore-tech.cn --dry-run
# The temporary block stays until Phase 2 installs the full conf (which contains
# the same ACME location); remove it right after: sudo rm /etc/nginx/sites-enabled/waypost-acme

# --- 2026-12-24: ams retirement (single-SAN lineage) -------------------------
# The dual-SAN lineage above was later replaced by a NEW single-SAN lineage
# (never edit a live lineage in place):
#   sudo certbot certonly --webroot -w /var/www/letsencrypt-ams \
#     --cert-name waypost.istore-tech.cn -d waypost.istore-tech.cn \
#     -m sean.liu@istore-tech.com --agree-tos --no-eff-email \
#     --deploy-hook "systemctl reload nginx"
# then point ssl_certificate* at /etc/letsencrypt/live/waypost.istore-tech.cn/,
# nginx -t, reload, verify by SNI, and only then:
#   sudo certbot delete --cert-name ams.istore-tech.cn
# Validate renewals per lineage: `certbot renew --dry-run --no-random-sleep-on-renew
# --cert-name waypost.istore-tech.cn` (without --no-random-sleep-on-renew a
# non-interactive renew sleeps a random few minutes and looks hung). The dead
# admin.backend.istore-tech.cn lineage (expired 2026-08-23) that used to keep the
# global `certbot renew --dry-run` red was deleted on 2026-12-24, so the global
# dry-run is green again - a per-lineage dry-run is still the precise check.
#   sudo certbot renew --dry-run --no-random-sleep-on-renew --cert-name waypost.istore-tech.cn
```

| Observation | Expected | Conclusion |
|---|---|---|
| ACME probe fetch | `probe-waypost` (200) | HTTP-01 viable for waypost → run certbot. 403/301/timeout → use the DNS-01 commented paths in the conf instead (manual renewal, like the helpdesk wildcard) |
| certbot exit | `Successfully received certificate` | Proceed. Failure → do **not** install the new conf; the old cert still serves ams |
| SAN grep | both `ams.istore-tech.cn` and `waypost.istore-tech.cn` | One cert covers both names. Missing waypost → re-run `--expand` before Phase 2 |
| renew dry-run | `Congratulations, all simulated renewals succeeded` | Auto-renewal covers the new SAN; nothing manual to remember |

#### Phase 2 — nginx deploy (shared socket: order is load-bearing)

**Certificate first, conf second.** `nginx -t` fails on a missing
`ssl_certificate` file, and this nginx also serves the production Helpdesk — a
broken reload is a two-application outage.

```bash
# root, from the deployed checkout /srv/waypost/app
sudo install -m 644 docker/nginx/waypost.conf /etc/nginx/sites-available/waypost
sudo nginx -t                      # MUST pass before any reload
sudo systemctl reload nginx        # async: wait 2-3 s before probing
sudo rm -f /etc/nginx/sites-enabled/waypost-acme   # Phase 1 temporary block; the full conf carries the same ACME location
sudo nginx -t && sudo systemctl reload nginx
sleep 3
curl -s -o /dev/null -w '%{http_code}\n' https://waypost.istore-tech.cn/healthz/
curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' http://waypost.istore-tech.cn/healthz/
# 2026-12-24: ams and the helpdesk names are retired. The bare-IP catch-all is
# the only remaining co-tenant on this Nginx:
curl -s -o /dev/null -w '%{http_code}/%{ssl_verify_result}\n' https://47.120.31.129/   # 301/0
```

| Observation | Expected | Conclusion |
|---|---|---|
| `nginx -t` | `syntax is ok / test is successful` | Safe to reload. **Failure → stop, fix, re-test; never reload a failing config on this host** |
| waypost healthz | `200` | Served by Waypost (ams retired 2026-12-24) |
| helpdesk admin / api / bare IP | `200` / `200` (or the usual `307`) / `200` | Shared socket unharmed; the helpdesk default_server still owns the bare IP |
| http waypost redirect | `301 https://waypost.istore-tech.cn/healthz/` | Host-preserving redirect works (not bouncing to ams) |

#### Phase 3 — migration window (freeze legacy, import, reconcile)

The two rootless daemons cannot see each other's networks, so the legacy database
is moved as a **dump restored into a temporary database inside the Waypost PG
instance** — the legacy stack is never written to, and the import runs entirely
inside the compose network. The legacy uploads tree is copied read-only into the
app container for the window.

```bash
# 1. FREEZE the legacy app (as sean). nginx keeps proxying; customers see errors
#    until the hongwen client is released — this is the maintenance window.
docker stop helpdesk_app

# 2. Legacy checkpoint = also the rollback artifact (as sean).
docker exec helpdesk_db pg_dump -Fc -U helpdesk_user helpdesk_db \
  > /srv/helpdesk/backups/pre-merge-$(date +%F).dump

# 3. Cross-owner copies (root): dump + uploads + kb_sources into deploy's space.
sudo install -d -o deploy -g deploy /srv/waypost/incoming/legacy
sudo cp /srv/helpdesk/backups/pre-merge-*.dump /srv/waypost/incoming/legacy/
sudo rsync -a /home/sean/helpdesk-rootless-data-v3/uploads/ /srv/waypost/incoming/legacy/uploads/
sudo rsync -a /home/sean/helpdesk-rootless-data-v3/kb_sources/ /home/deploy/waypost-data/kb_sources/
sudo chown -R deploy:deploy /srv/waypost/incoming/legacy /home/deploy/waypost-data/kb_sources

# 4. Restore into a temporary DB (as deploy, in /srv/waypost/app).
docker compose cp /srv/waypost/incoming/legacy/pre-merge-*.dump db:/tmp/legacy.dump
docker compose exec -T db createdb -U waypost_django helpdesk_legacy
docker compose exec -T db pg_restore -U waypost_django -d helpdesk_legacy --no-owner /tmp/legacy.dump
#    ^ the dump recreates the vector extension + ivfflat indexes; the
#      pgvector/pgvector:pg16 image supports both. waypost_django is the
#      instance superuser, so CREATE EXTENSION is allowed.

# 5. Uploads into the app container (writable layer, gone on rebuild — fine).
docker compose cp /srv/waypost/incoming/legacy/uploads app:/tmp/legacy-uploads

# 6. DRY RUN first (as deploy). POSTGRES_PASSWORD is the value in .env.
docker compose exec \
  -e HONGWEN_LEGACY_DSN=postgresql://waypost_django:<POSTGRES_PASSWORD>@db:5432/helpdesk_legacy \
  -e HONGWEN_LEGACY_UPLOADS_DIR=/tmp/legacy-uploads \
  app python manage.py import_helpdesk --dry-run

# 7. Real run — same command without --dry-run. Ends with the per-table
#    source-vs-imported reconciliation; every MISMATCH line must be explained.
docker compose exec \
  -e HONGWEN_LEGACY_DSN=postgresql://waypost_django:<POSTGRES_PASSWORD>@db:5432/helpdesk_legacy \
  -e HONGWEN_LEGACY_UPLOADS_DIR=/tmp/legacy-uploads \
  app python manage.py import_helpdesk

# 8. Spot-check (as deploy).
docker compose exec app python manage.py shell -c "from hongwen.models import *; from accounts.models import User; print(Customer.objects.count(), HongwenProfile.objects.count(), ChatSession.objects.count(), Message.objects.count(), KBDocument.objects.count(), KBChunk.objects.count(), UploadFile.objects.count())"
```

| Observation | Expected | Conclusion |
|---|---|---|
| `pg_restore` exit | 0 (warnings about privileges are fine with `--no-owner`) | Temporary source ready. Errors → fix before importing; the legacy original is untouched |
| dry-run table | per-table `source` counts equal the legacy row counts (`docker exec helpdesk_db psql -U helpdesk_user -d helpdesk_db -c 'SELECT count(*) FROM messages'` etc.), `DRY RUN complete … rolled back` | Mapping is complete and nothing was committed → proceed to the real run. A table at 0 that should not be → check the legacy schema is at 0007 |
| real run final line | `All tables reconciled: source == imported.` | Data complete → Phase 4. `COUNT MISMATCH` → read the skipped/warning lines (missing blobs are the usual cause); re-run is safe (idempotent upserts) |
| `password_reset_codes: skipped by design` | present in output | Expected — reset codes never travel; customers re-request |
| spot-check counts | match the dry-run `imported` column | Rows landed. Uploads lower than source → missing legacy blobs were skipped; copy them and re-run |

Re-running the import after the window is safe: every table upserts by natural key,
blobs are not rewritten for existing `file_id`s, and embeddings are parsed from the
legacy pgvector text — **never recomputed** (no provider keys needed for the import).

#### Phase 4 — release the clients

```bash
# Workstation: hongwen native client (prod base already waypost in its env.js).
cd hongwen-miniprogram && npm run upload        # needs WECHAT_HONGWEN_APPID + the real CI key file
# Inspection client: miniprogram/config/env.js prod base is now waypost — build,
# upload through its own ci.js, submit both for MP review, then release.
```

| Observation | Expected | Conclusion |
|---|---|---|
| hongwen `wx.login` on a real device | `status: ok` (imported customer) or `new_user` | Auth + import aligned. `401`/error → check `WECHAT_HONGWEN_*` in `.env` and the MP whitelist |
| An imported customer's history | pre-merge sessions/messages visible | Natural keys matched the openid → identity → profile chain |
| Chat reply streams token-by-token | typing effect, not one delayed blob | SSE locations + threads working. Buffered → check the nginx SSE `proxy_buffering off` blocks are the installed ones |
| Inspection client requests | reach `waypost.istore-tech.cn` (release propagated) | Old installed versions still use ams — both names worked until retirement. **Retired 2026-12-24: the user confirmed the new client had propagated before the ams A record was deleted** |

#### Phase 5 — retire the helpdesk co-tenant (≥ 1 week after Phase 4)

Keep the legacy stack **stopped-but-intact for one week** (rollback below). Then,
as root, in ONE change: remove the helpdesk site **and** give waypost the
default_server fallback the helpdesk site used to own — otherwise bare-IP requests
land on an arbitrary block. The full procedure and the regression list are in
[`OPERATIONS_RUNBOOK.md`](OPERATIONS_RUNBOOK.md) (Hongwen co-tenancy / Helpdesk
retirement). Do not delete `/home/sean/helpdesk-rootless-data-v3/` or the legacy
volumes in the same step; data retention is a separate, later decision.

#### Phase 6 — rollback (within the retention week)

```bash
# root: point the helpdesk names back at the legacy stack (its site file was
# never edited during the cutover — if removed in Phase 5, restore it first).
sudo ln -sf /etc/nginx/sites-available/helpdesk /etc/nginx/sites-enabled/helpdesk
sudo nginx -t && sudo systemctl reload nginx
# sean: bring the legacy app back.
docker start helpdesk_app
curl -s -o /dev/null -w '%{http_code}\n' https://admin.helpdesk.istore-tech.cn/admin/login
```

| Observation | Expected | Conclusion |
|---|---|---|
| helpdesk admin login | `200` | Legacy stack serving again; the frozen data is exactly pre-merge |
| waypost healthz | still `200` | Waypost unaffected; the hongwen client keeps working against the imported copy (two systems diverge from the freeze point — decide which is authoritative before accepting new writes on both) |
| inspection client | ams still resolves to Waypost | No client rollback needed for the inspection app; the hongwen MP version can be reverted in the MP console if required |

The Waypost-side database is **not** rolled back by this: the import is additive
(upserts), and a Waypost release rollback follows the usual tiers
([`RELEASE_PROCEDURE.md`](RELEASE_PROCEDURE.md) §8/§9). The legacy dump from Phase 3
step 2 is the authoritative pre-merge artifact.

---

## Production Configuration Checklist

### Security

- ✅ Disable DEBUG mode (`DEBUG=False`)
- ✅ Set strong `SECRET_KEY` (use environment variable, NOT in Git)
- ✅ Restrict `ALLOWED_HOSTS` to actual domains
- ✅ Enable HTTPS everywhere
- ✅ Configure CORS properly
- ✅ Use `require_https` in secure settings

### Database

- ✅ PostgreSQL connection pool settings optimized
- ✅ Read replicas for read-heavy loads (optional)
- ✅ Regular backup schedule configured
- ✅ Failover strategy tested

### Email

- ✅ SMTP credentials secured (not in code)
- ✅ SPF/DKIM/DMARC records configured for domain
- ✅ Outbound email override disabled in production

### Monitoring

> 🔴 **None of the four items below is implemented.** They are a wishlist that was written with
> check marks; do not read them as coverage. What actually exists is `/healthz/` (DB + cache),
> container healthchecks, and three host cron probes that write **local log files only** — no
> error tracking, no CloudMonitor alarm rules, no uptime probe from outside the host, and **no
> notification channel of any kind**. See [`OPERATIONS_RUNBOOK.md`](OPERATIONS_RUNBOOK.md) §4
> for the verified list and §2 for where each signal actually lands.

- ⬜ Logs aggregated (ELK stack, CloudWatch, etc.) — **not implemented**; `logs/waypost.log` is
  inside the container's writable layer and is lost on rebuild
- ⬜ Application performance monitoring (New Relic, Sentry) — **not implemented**; no `sentry_sdk`
- ⬜ Uptime monitoring (Pingdom, UptimeRobot) — **not implemented**
- ⬜ Alerting configured (email/slack notifications) — **not implemented**; a failed deploy is
  visible only in the Actions tab and `deploy.log`

### Maintenance

- ✅ Automated backups scheduled
- ✅ Regular software updates planned
- ✅ Disk space monitoring active
- ✅ Log rotation configured

---

## Backup Strategy

> The backup that actually runs on the ECS is `/srv/waypost/bin/waypost-backup.sh`, installed from the
> authoritative copy [`docker/bin/waypost-backup.sh`](../docker/bin/waypost-backup.sh) and documented in
> [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md) §2b. The blocks below are the bare-metal shape and the
> rename history; they are kept because a host that was set up that way still reads them.

### Database Backups

```bash
#!/bin/bash
# /opt/scripts/db-backup.sh

BACKUP_DIR="/backups/waypost-db"
DATE=$(date +%Y%m%d_%H%M%S)
DB_NAME="waypost_db"

mkdir -p "$BACKUP_DIR"
pg_dump -U waypost_django "$DB_NAME" > "$BACKUP_DIR/$DB_NAME_$DATE.sql.gz"
gzip -9 "$BACKUP_DIR/$DB_NAME_$DATE.sql"

# Keep last 30 days
find "$BACKUP_DIR" -name "*.gz" -mtime +30 -delete
```

Add to cron: `0 2 * * * /opt/scripts/db-backup.sh`

### File Backups

```bash
# Backup static/media files
tar czf "/backups/waypost-files_$DATE.tar.gz" \
    /opt/waypost/staticfiles \
    /opt/waypost/media
```

---

## Troubleshooting

### WeasyPrint Issues on Production

**Symptom**: `Missing native GTK/Pango libraries` error

**Solution**:

```bash
# Ubuntu
sudo apt install -y \
    librsvg2-common libpangoft-2-0 libgtk-3-0 \
    libgdk-pixbuf2.0 libffi-dev shared-mime-info

# Verify installation
python3.12 -c "import weasyprint; weasyprint.HTML(string='<div>Hello</div>').write_pdf('-')"
```

### Every POST returns 403 (CSRF) behind Nginx

**Symptom**: pages render, but submitting any form — starting with login — returns
`403 Forbidden` with `Origin checking failed` in the response body or logs.

**Cause**: Nginx terminates TLS, so Django sees a plain-HTTP request and rebuilds
the expected origin as `http://<host>` while the browser sent
`Origin: https://<host>`.

**Fix**: set `DJANGO_SECURE_PROXY_SSL_HEADER=1` and
`DJANGO_CSRF_TRUSTED_ORIGINS=https://<your-host>` in `.env`, confirm Nginx sends
`proxy_set_header X-Forwarded-Proto $scheme;`, and restart. Trusting that header
is only safe because Gunicorn is bound to the loopback interface.

### Tests fail with "Missing staticfiles manifest entry"

**Symptom**: `manage.py test` produces dozens of errors, each ending in
`ValueError: Missing staticfiles manifest entry for '...'`.

**Cause**: `DJANGO_DEBUG=False` in the environment (or in a repo-local `.env`)
switches `STORAGES["staticfiles"]` to WhiteNoise's manifest storage, which needs
`collectstatic` to have produced `staticfiles.json`.

**Fix**: run tests with `DJANGO_DEBUG=True` — which is exactly why
`.github/workflows/backend-ci.yml` sets it explicitly — or run
`manage.py collectstatic` first. Note that request hardening
(`SECURE_SSL_REDIRECT`, secure cookies) is deliberately disabled under the test
runner via `settings._RUNNING_TESTS`; without that, every view test would assert
against a 301 to `https://`.

### xlsx → PDF conversion returns the Excel file instead

**Symptom**: downloading an invoice or delivery document yields `.xlsx`, with a
"PDF converter not found" warning.

**Cause**: `convert_xlsx_to_pdf` returns `None` when `soffice` is missing, and the
views fall back to the spreadsheet. On a manual (Option 1) install LibreOffice is
not pulled in by `requirements.txt`.

**Fix**: `sudo apt install libreoffice-calc-nogui` and confirm `which soffice`.
The Docker image installs it and fails the build if it is missing. Be aware that
concurrent conversions share one LibreOffice user profile and can fail
intermittently; the fallback path keeps the request succeeding.

### A shell script fails with `/bin/bash^M: bad interpreter`

**Cause**: CRLF line endings, typically from a Windows checkout.

**Fix**: `.gitattributes` pins `*.sh` to `eol=lf`, and the Dockerfile strips any
stray carriage returns as a backstop. For a script already on the host:
`sed -i 's/\r$//' <file>`.

### Database Connection Pool Exhaustion

**Symptom**: `too many connections for role waypost_django`

**Solution**: Adjust PostgreSQL settings:

```sql
-- Check current connection limit
SELECT datname, numbackends, maxconn FROM pg_database WHERE datname='waypost_db';

-- Increase limit (restart PostgreSQL required)
# postgresql.conf
max_connections = 200
```

### Memory Issues

**Symptom**: OOM kills or slow performance

**Mitigations**:
1. Reduce Gunicorn workers: `--workers 2`
2. Increase swap space
3. Optimize database queries (check slow query logs)

---

## Performance Optimization

### Django Settings Adjustments (already applied)

Redis caching and WhiteNoise static handling are **already wired into `settings.py`** (env-driven) and pinned in `requirements.txt`:

- **Cache** — `CACHES` uses `django_redis.cache.RedisCache` when `DJANGO_REDIS_CACHE_URL` is set; otherwise a local-memory cache (development).
- **Static files** — in production (`DEBUG=False`), `STORAGES["staticfiles"]` uses `whitenoise.storage.CompressedManifestStaticFilesStorage` and the WhiteNoise middleware is enabled automatically. Run `collectstatic` on every deploy so the manifest and pre-compressed variants exist.

Optional extra (off by default):

```python
# Response compression - only if you do NOT already gzip at Nginx.
MIDDLEWARE += ['django.middleware.gzip.GZipMiddleware']
```

> Prefer Nginx `gzip on;` (plus WhiteNoise's pre-compressed `.gz`/`.br`) over compressing inside the Django process.

### Query Optimization Tips

1. Use `select_related()` for ForeignKey relations
2. Use `prefetch_related()` for ManyToMany relations
3. Paginate large datasets
4. Avoid N+1 queries (use `explain()` to detect)
5. Add proper database indexes on frequently queried fields

---

## Updates and Upgrades

> 📘 **The authoritative procedure is [`RELEASE_PROCEDURE.md`](RELEASE_PROCEDURE.md).** It covers versioning, tagging, the pre-deploy backup requirement, the full deploy sequence, post-release verification, and the three rollback tiers. The summary below is a quick reference only.

### Applying a Release or Hotfix

```bash
# 0. BACK UP FIRST - the only reliable rollback path (see BACKUP_RESTORE.md §2b)
/srv/waypost/bin/waypost-backup.sh

cd /opt/waypost
git fetch --tags origin
git checkout v0.1.8                      # deploy the released TAG, not main

source .venv/bin/activate
pip install -r requirements.txt          # deps before migrate: migrations may import new packages
python manage.py migrate --noinput
python manage.py collectstatic --noinput --clear   # before restart: WhiteNoise manifest storage
sudo systemctl restart waypost
```

> 🚫 **Never run `makemigrations` on the server.** Migrations are source code — they must be generated on a workstation, committed, reviewed, and released. Generating them in production creates untracked schema drift that no tag can reproduce and that silently breaks rollback. Verify instead that the release contains no uncommitted model changes:
>
> ```bash
> python manage.py makemigrations --check --dry-run   # must report "No changes detected"
> ```

### Major Version Upgrade

See `CHANGELOG.md` for per-version migration notes, and [`RELEASE_PROCEDURE.md`](RELEASE_PROCEDURE.md) §9 for which data migrations are reversible. Any release touching `products`, `quotations`, `deliveries`, or mailbox credentials is a **backup-restore-only** rollback (§9.2).

---

## Support & Contact

**Technical Support**: support@istore-tech.com  
**Emergency Escalation**: +86 XXX-XXXX-XXXX  
**Documentation**: https://docs.istore-tech.com  

---

*Last Updated: September 7, 2026*
