# Waypost

[![Django](https://img.shields.io/badge/Django-5.2.3-green.svg)](https://www.djangoproject.com/)
[![Python](https://img.shields.io/badge/Python-3.12.16-blue.svg)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-Proprietary-red.svg)]()

Waypost (驿) is a store IT operations platform built with Django. It carries a request the whole way: mailbox RFQ intake and AI classification through quotation, purchase, delivery and invoice dispatch, plus onsite store device inspections captured on a WeChat mini program and rendered back into the client's report format. Multi-language (English/Chinese), 2FA, multi-company scoping, full audit trail.

![Logo](static/images/logo.png)

---

## Table of Contents

- [Overview](#overview)
- [Features](#features)
- [Tech Stack](#tech-stack)
- [Project Structure](#project-structure)
- [Quick Start](#quick-start)
- [Configuration](#configuration)
- [Documentation](#documentation)
- [Test Accounts](#test-accounts)

---

## Overview

Waypost is the operations backbone for an IT services company whose work happens in other people's stores. It ties together three things that used to live in separate tools: the **commercial chain** (RFQ → quotation → purchase → delivery → invoice → dispatch email), the **asset ledger** those orders draw from and deposit into, and the **field reality** engineers verify onsite. Everything shares one company/location model, so a store is the same object whether it appears on a quotation, a delivery order or an inspection.

The name is deliberate: a waypost is a marker along a route where status is recorded and handed on. Every entity in the system is exactly that - a `DeliveryOrder` moves `Pending → Dispatched → Delivered`, a `StoreInspection` moves `planned → in_progress → completed → submitted`.

### Key Capabilities

- Multi-company asset management with client groups
- Additive administrator roles (Superadmin, IT Administrator, Viewer, Order Management Specialist, Order Management Manager)
- 2FA authentication enforcement
- Asset lifecycle tracking (assignment, return, maintenance, disposal)
- Order management workflow from quotation through dispatch and invoice processing
- Mailbox-driven RFQ intake with draft quotation generation, reply drafting, and review queues
- User-configurable mailbox sync and dispatch email support for order-management users
- Stock-first fulfillment workflow with purchase receipt, internal-warehouse checks, and delivery orchestration
- Hardware and service price-list management with category default-model matching for generic RFQs
- **Store device inspection** via an offline-first WeChat mini program: per-device readings and photos, rack/network/speedtest capture, issues, confirmed counts, signatures, then server-side regeneration of the client's `Report Per Store.xlsx` + `Photo/` archive
- Multi-language support (English / Simplified Chinese)
- Bulk import/export (CSV, Excel, PDF)
- Mobile-responsive design

---

## Features

### Core Features

| Feature | Description |
|---------|-------------|
| **Asset Management** | Full CRUD operations, barcode support, photo uploads |
| **Assignment System** | Assign assets to users, locations, or departments |
| **Return Processing** | Track asset returns with condition assessment |
| **Maintenance Tracking** | Schedule and record maintenance activities |
| **Warranty Monitoring** | Automatic warranty status and expiration alerts |
| **Depreciation Calculation** | Built-in depreciation tracking per category |
| **Audit System** | Comprehensive change logging and audit trails |
| **Import/Export** | Bulk import via CSV/Excel, multi-format export |
| **Advanced Filtering** | Filter by status, category, brand, date, location |

### User Management

- Additive admin-role system with persistent role records and multi-role assignment
- Company/location based access control, with client groups
- Authorized RFQ-sender controls on company contacts for mailbox automation
- 2FA enforcement for all users
- Mailbox and order-management settings integrated into the account settings page
- Profile management with avatar support

### Asset Numbering

Three asset numbering modes supported:

1. **Continuity**: Auto-incrementing (e.g., `KCNLP-1`, `KCNLP-2`)
2. **Prefix + SN**: Company code + Serial Number (e.g., `CNSP-{SERIAL}`)
3. **Custom**: Manual import from external systems (e.g., accounting)

### Internationalization

- English (`en`)
- Simplified Chinese (`zh-hans`)
- Language switch on login page and profile settings

---

## Tech Stack

| Component | Technology |
|-----------|------------|
| Backend Framework | Django 5.2.3 |
| Database (Dev) | SQLite |
| Database (Prod) | PostgreSQL |
| Authentication | django-otp (2FA) |
| ORM | Django ORM |
| Frontend | Bootstrap 5, HTML5, CSS3, JavaScript |
| Excel Export | openpyxl |
| PDF Export | WeasyPrint (primary), reportlab (legacy) |
| Internationalization | Django i18n |

### Style Reference

UI follows the **Waypost Design System** - a token-driven blend of Apple Human
Interface Guidelines clarity (restraint, whitespace, one accent) and Jira /
ServiceNow data density (compact tables, clear hierarchy). A single token source
(`static/design/tokens.json`) generates both the web stylesheet and the WeChat
mini program styles so the two surfaces stay identical. The mandatory guide,
component rules and CI-enforced guardrails live in
[`docs/DESIGN_SYSTEM.md`](docs/DESIGN_SYSTEM.md) (see ADR-0012).

### App Responsibilities

| App | Purpose |
|-----|---------|
| `accounts` | User authentication, 2FA, mailbox sync, RFQ classification, profile management, role management |
| `assets` | Asset CRUD, categories, brands, models, assignments, maintenance |
| `companies` | Company, Location, Company-User associations (clients form groups via `parent_company`) |
| `audit` | System audit logging and compliance tracking |
| `reports` | Analytics and reporting views |
| `dashboard` | Main landing page, workflow dashboard, pending tasks |
| `products` | Unified hardware/service catalog pricing; hardware uses AssetBrand/AssetModel, services use ServiceItem |
| `customers` | Customer profiles (extends Company) |
| `quotations` | Quotation creation, RFQ-linked drafts, PDF generation, attachments |
| `deliveries` | Delivery order (签收单) generation and tracking |
| `invoices` | Invoice info sheets, weekly batch processing, dispatch email threading |
| `accounts` mailbox module | User mailbox settings, inbox/outbox sync, and cached message views |
| `inspections` | Store device inspections: `StoreInspection` / `InspectionDevice` / `InspectionPhoto` / `InspectionIssue`, DRF endpoints for the mini program, and the report + photo-archive generator |

---

## Quick Start

### Prerequisites

- Python 3.12.16
- Django 5.2.8

### 1. Create and Activate a Virtual Environment

Python **3.12.16** is pinned for dev, CI and prod (`.python-version`, the workflows'
`setup-python`, and `docker/Dockerfile`'s `BASE_IMAGE`). Python 3.12 is security-only
upstream, so the official Windows installer stops at 3.12.10 — on Windows use `uv`
to get exactly 3.12.16:

```bash
uv python install 3.12.16
uv venv --python 3.12.16 .venv
# Windows (PowerShell)
.venv\Scripts\Activate.ps1
# macOS / Linux
source .venv/bin/activate
```

### 2. Install Dependencies

```bash
uv pip install -r requirements.txt   # venv created with uv (it does not seed pip)
# or, for a pip-seeded venv (`python -m venv` / `uv venv --seed`):
# pip install -r requirements.txt
```

### 3. Run Database Migrations

```bash
python manage.py makemigrations
python manage.py migrate
```

### 4. Create Superuser (Optional)

```bash
python manage.py createsuperuser
```

### 5. Start Development Server

```bash
python manage.py runserver
```

Access the application at: http://127.0.0.1:8000/

---

## Configuration

### Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `DJANGO_SETTINGS_MODULE` | Django settings module | `waypost.settings` |
| `SECRET_KEY` | Django secret key | (dev key in settings) |
| `DEBUG` | Debug mode | `True` |
| `TEST_OUTBOUND_EMAIL_OVERRIDE` | Redirect every outbound recipient to one address; **only honoured when `DEBUG=True`** | empty |
| `minimax_token_plan_key` | Minimax API token used for RFQ classification and draft generation | empty |
| `MINIMAX_RFQ_API_URL` | Minimax messages endpoint for RFQ workflows | `https://api.minimaxi.com/anthropic/v1/messages` |
| `MINIMAX_RFQ_MODEL` | Minimax model name used for RFQ workflows | `MiniMax-M2.7-highspeed` |
| `MINIMAX_RFQ_TIMEOUT_SECONDS` | Request timeout for RFQ AI calls | `30` |
| `MINIMAX_RFQ_MAX_TOKENS` | Maximum tokens for RFQ AI responses | `800` |

Repository-local `.env` values are loaded automatically by `manage.py`, `waypost/asgi.py`, and `waypost/wsgi.py`. Keep mailbox credentials, Minimax keys, and test-only overrides in that file and out of version control.

### Windows WeasyPrint Runtime

On Windows, WeasyPrint needs native GTK/Pango/GObject DLLs in addition to the Python packages from `requirements.txt`.

If you installed the standalone MSYS2 runtime in the default location, the project now auto-detects these directories during startup:

- `C:\msys64\ucrt64\bin`
- `C:\msys64\mingw64\bin`
- `C:\msys64\clang64\bin`

If your GTK runtime lives elsewhere, set one of these values in the repo-local `.env` file:

```env
WEASYPRINT_DLL_DIRECTORIES=C:\path\to\gtk\bin
```

or:

```env
WEASYPRINT_DLL_DIR=C:\path\to\gtk\bin
```

### Database Configuration

**Development (SQLite):**
```python
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
    }
}
```

**Production (PostgreSQL):**
```python
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': 'waypost_db',
        'USER': 'waypost_django',
        'PASSWORD': 'waypost_djangopass',
        'HOST': '127.0.0.1',
        'PORT': '5433',
    }
}
```

### Language Settings

Supported languages are configured in `settings.py`:
```python
LANGUAGES = [
    ('en', 'English'),
    ('zh-hans', 'Simplified Chinese'),
]
```

To switch language, use the language selector on:
- Login page (below credentials)
- Profile settings page (bottom navigation)

### 2FA Setup

The system uses `django-otp` for two-factor authentication. Users are enforced to enable 2FA after login.

### Asset Numbering Prefix

Configure `asset_prefix` on each `Company` model to control asset number generation.

---

## Project Progress

### Last three updates

| Version | Date | Focus |
|---------|------|-------|
| v0.17.0 | December 2026 | Inspection capture and review overhaul: staff mini-program offline download progress, 类别/型号/SN device picker, auto-sync after save, home sync modal and unified tag buttons; inline-editable web inspection detail with Ctrl+Z undo and device photo upload; 11-value usage vocabulary with batch-import normalization |
| v0.16.0 | December 2026 | Batch print IT Helpdesk 400 labels (70×15 mm silver polyester: black panel + reversed white text + QR, slow preset, 1–400 copies; nav → 打印机配置); forced-update gate for both mini programs (`wx.getUpdateManager` + backend `min_version`); both mini programs aligned with the web design system |
| v0.15.0 | December 2026 | Hongwen chat latency: KB vector column + HNSW index (~0.03s vs ~0.87s), shared query embedding, moderation overlap, playbook re-embed command, typing-dots loading hints on console and mini program |
| v0.14.0 | December 2026 | Sectioned asset detail (Overview / Parameters / Financial) with inspection-derived specs and a photo viewer; legacy `barcode` / `condition` / `current_location` asset fields removed and scan resolves by asset number; design-system CI gates for page-header buttons and single-row nav |
| v0.13.5 | December 2026 | Print agent exe rebuilt on Python 3.12.16; start_agent.bat removed (the agent ships only as the downloaded exe); agent-missing hint points to the download |
| v0.13.4 | December 2026 | Pin Python 3.12.16 across dev, CI and prod: setup-python 3.12.16 in the workflows, `python:3.12.16-slim-bookworm` Docker base, `.python-version`, README uses `uv venv --python 3.12.16` |
| v0.13.3 | December 2026 | Relevance gate calibrated on re-embedded chunks: ratio 0.9 of the top hit (cutoff 0.503 for 黑屏) so low-scoring ZKACCESS passages are dropped from sources/screenshots and the LLM context |
| v0.13.2 | December 2026 | Hongwen multimodal retrieval on qwen3-vl-embedding (image→KB search fusing the photo with text; relative relevance gate hides low-score sources/screenshots) and temporary manual phone-number login for the staff mini program |
| v0.13.1 | December 2026 | Retire ams.istore-tech.cn: deploy public gate defaults to waypost, nginx serves the single-SAN waypost certificate lineage, host .env drops ams and sets PUBLIC_API_BASE_URL (fixes 502 on voice transcription) |
| v0.13.0 | December 2026 | Field-engineer assignment by Chinese name or phone (create-on-miss); invite codes removed end to end and `User.invite_code` dropped; inspection photos on the asset page and device table; Hongwen parent-group KB/playbook inheritance, console media parity, phone-only MP login, voice transcripts and black-screen triage |
| v0.12.3 | December 2026 | KB upload 413 fix: dedicated 200m nginx body cap for the two KB multipart routes (20m elsewhere), page states the limit, client pre-check and server-side rejection |
| v0.12.2 | December 2026 | Triage media answers: photo/voice uploads mid-round are classified against the current step instead of defaulting to escalate; no more false `resolved` without analysing the upload |
| v0.12.1 | December 2026 | KB accepts PPT: `.pptx` parsed natively (slides, tables, pictures with OCR, grouped shapes) and legacy `.ppt` converted via LibreOffice Impress in the worker; upload form and messages list PPTX/PPT |
| v0.12.0 | December 2026 | Async KB indexing (upload queues, `kb_worker` container indexes); OCR `chi_sim+eng` + per-document image dedup + timeout/downscale; batched embeddings outside the transaction; KB status column, re-index action, polling and non-JSON error guard; existing documents re-queued |
| v0.10.0 | December 2026 | Video attachments end to end (picker, upload, playable bubble; clips retained for a later moderation layer); phone-binding fixes (attested mobile carried onto the merge survivor; refresh answers 401 for a deleted user); preflight census gate accepts applied 0030/0031 |
| v0.9.0 | December 2026 | Hongwen console: Reset Data with confirm page, Last Login column, usable user picker + session search; automatic binding of an attested phone to the matching existing account (merge + audit log + previous_external_ids); token_version bumps now invalidate refreshed tokens |
| v0.8.0 | December 2026 | Hongwen provider resilience after the Qwen arrears outage: an error chunk arriving inside an HTTP-200 stream now raises instead of counting as produced content, so the backup model actually fires; provider credentials moved into the database behind a superuser-gated /hongwen/models/ page (ADR-0029); company matching, the identification loop and yes/no confirmation fixed; mini-program AI notice rendered as standing small print |
| v0.7.0 | December 2026 | Single superuser marker, split Waypost/Hongwen directories with web account deletion, one 用户管理 nav, one row-action pattern, Hongwen console can observe any user's chat, inspections scheduling calendar + per-user list columns + roster type-ahead assign + comments |
| v0.6.0 | December 2026 | Order management consolidated under `oms/` (flattened URLs), quotation import UX + template preview, mailbox inbox resilience, 出库 delivery PDF |
| v0.5.5 | December 2026 | Directory Type column + filter, API `user_type`, registration timezone |
| v0.5.4 | December 2026 | Interface wording now says Client instead of Company; names, tables and CSV/API keys unchanged |
| v0.5.3 | December 2026 | Hongwen customers folded into clients; migrations split so PostgreSQL can apply them |
| v0.5.2 | December 2026 | Hongwen customers merged into the client directory — `hongwen.Customer` retired behind the `hongwen-customer` client tag |
| v0.5.1 | December 2026 | Division model removed — brands are clients, with free-text brand labels on batches and inspections |
| v0.5.0 | December 2026 | Admin redesign — self-service password reset, Waypost/Hongwen role split with a unified user directory, client groups, multi-client management, IT Warehouse type, Kering re-home tooling |
| v0.4.1 | November 2026 | Fix Hongwen chat Chinese mojibake — force UTF-8 decoding of LLM provider responses |
| v0.4.0 | November 2026 | Hongwen (泓问) customer helpdesk merged into Waypost — native WeChat mini program, RAG chat with SSE, guided triage, staff admin; ams→waypost domain cutover |
| v0.3.0 | November 2026 | Quotation Excel import with per-line review and rollback, RFQ LLM spend metering/cap, gated OSS media backend, deploy checkpoint + runner-drift hardening, debug-only security guards |

### Current Status (v0.17.0)

#### Fully Operational Features

- User authentication with role-based permissions
- Dashboard with role-filtered statistics
- Company (client) & Location management
- Complete Asset CRUD operations
- Asset Assignment & Return with audit trails
- Asset activity log with field-level change tracking (`assets.AssetActivityLog` / `AssetFieldChange`)
- Multi-language support (EN/ZH)
- Hongwen model operations page (`/hongwen/models/`): live capability and fallback state, recent model usage from real replies, and superuser-only provider-key storage that takes effect without a restart
- Admin panel with Django styling
- Data export (CSV, Excel, PDF)
- Mobile-responsive Bootstrap 5 design
- Asset list customization (column visibility, filtering)
- **Store Inspection Module** - New `inspections` app: batches, stores, devices, Wi-Fi weak points, sign-off logs, AM/PM slot scheduling, field-engineer assignment, review and bundle export. Inspection photos surface on the device table and the asset detail page. Replaces the legacy `audit` module, which is retired and deleted
- **WeChat Mini Program** - Offline-first client for store inspections against a dedicated REST API with WeChat JWT auth, plus field-audit tooling, email/phone login (silent openid auto-login, 2FA) and blind count
- **Delivery Label Printing** - `printers` app: printer config (ZPL/EPL/TSPL), delivery Print Labels modal, per-printer test page, and a windowless auto-start local tray agent (committed exe) that writes raw TCP to warehouse printers
- **Hongwen (泓问) Customer Helpdesk** - The standalone FastAPI helpdesk merged into Waypost as the `hongwen` app: native WeChat mini program (`hongwen-miniprogram/`), RAG knowledge-base chat with synchronous SSE streaming, guided troubleshooting triage, voice transcription/TTS, image upload, and staff admin pages under `/hongwen/`. Sub-brand customers inherit parent-group KB documents and playbooks. Split identity (`accounts.User` + appid-scoped `WeChatIdentity` + `HongwenProfile`), customer API under `/api/v1/hongwen/`, pgvector embeddings, idempotent legacy data import (`import_helpdesk`)
- **Waypost Rebrand** - Renamed from HengJi AMS across the UI, docs and templates; conda replaced by `.venv`; new navbar/login logo and favicon
- **Token-driven Design System** - Design tokens instead of hard-coded hex colors (enforced by a conformance test), priority+ navigation overflow, and a segmented language switcher
- **Complete zh-cn Coverage** - Full Simplified Chinese translation plus per-locale date and number formats
- **Containerised Production Deployment** - Docker Compose (app + postgres:16 + redis:7) on the shared Aliyun ECS behind host Nginx; tag-promoted CD with a pre-deploy database checkpoint, health gates and automatic image rollback; unauthenticated `/healthz/`
- **Credentials Encrypted at Rest** - Mailbox/SMTP passwords stored with Fernet instead of XOR obfuscation
- **2FA with TOTP** - Full setup and verification workflow
- **Advanced Reporting** - Charts and analytics dashboard with Chart.js
- **Enhanced Mobile Features** - Barcode scanning with Html5-QRCode
- **REST API** - Full API endpoints at /api/v1/ with documentation at /docs/
- **Quotation & Invoice Management System** - End-to-end quotation -> purchase -> delivery -> invoice -> dispatch workflow
- **Quotation Excel Import** - Externally issued quotation workbooks import in batches: upload -> per-file/per-line preview -> explicit catalog mapping (existing item / create new / skip) -> one atomic confirm -> result page with ledger-based rollback. Unmatched lines and customers block confirmation until a human decides; per-line tax rates and float-noisy money cells are handled from the real HengJi template
- **RFQ LLM Spend Guards** - Every language-model call is metered (`accounts.LlmCallRecord`), checked against a monthly budget before the request is built, and visible via `manage.py rfq_llm_usage`; provider config renamed to `RFQ_LLM_*` (legacy `MINIMAX_*` names read for one more release)
- **Object-storage-ready Media** - Media backend is storage-neutral with derived thumbnails and ephemeral generated documents; an Aliyun OSS backend ships gated on all four `OSS_*` keys, so production stays on local disk until an operator runs the `docs/OSS_STORAGE.md` cutover
- **Debug-only Security Guards** - The `dev-login/` admin route is registered only under `DEBUG` and the view refuses regardless of routing; `TEST_OUTBOUND_EMAIL_OVERRIDE` defaults to empty and is honoured only in debug, so a missing `.env` line can no longer redirect customer mail
- **New-user zh-cn Defaults** - Both user forms preselect Simplified Chinese + Asia/Shanghai and offer the same curated IANA timezone dropdown, preserving any legacy zone
- **Hardened Deploy Checkpoint** - `DB_CHECKPOINT_MODE=auto|compose|external|none` makes the pre-deploy restore point explicit (RDS-ready), a runner-drift gate refuses to deploy a stale host script, and `deploy.log` records which checkpoint each release took
- **RFQ Mailbox Automation** - Inbox messages can be classified, reprocessed, linked to quotations, and surfaced as pending review work
- **Authorized RFQ Sender Controls** - Company contacts can be flagged as approved sources for automatic quotation drafting
- **Quotation Review & PDF Flow** - Quotations now store attention email, source RFQ linkage, review-required drafts, and create-download PDF behavior
- **Separate Service Catalog** - Services now live in `products.ServiceItem`, while `products.ProductPrice` remains the unified price source for both hardware and services
- **Unified Catalog Selection** - Price list and quotation forms support labeled hardware/service rows, type filtering, and dedicated service-item edit flows
- **Direct Dispatch Fulfillment** - Confirmed quotations can create delivery orders immediately when hardware stock fully matches, and service-only quotations skip purchase-order creation
- **Service-aware Delivery Workflow** - Delivery orders auto-add service lines, track them via `quotation_item`, and use `Pending -> Dispatched -> Delivered` without the old `Prepared` step
- **Hardware-only Asset Surfaces** - Asset forms, list/detail/edit/export/stats, and brand/model pages exclude service-category records
- **RFQ Mixed Catalog Matching** - RFQ matching and quotation snapshots use catalog display helpers so service rows no longer depend on hardware-only fields
- **Default Model Matching** - Categories can define default asset models so generic RFQ requests still draft useful quotation items
- **Workflow Dashboard Stock Overview** - Stock overview is consolidated into the workflow dashboard and replaces the standalone stock page
- **Responsive Workflow Board** - Workflow dashboard columns auto-fit smaller screens and confirmed quotations share the quotation lane
- **Internal Warehouse Fulfillment Rules** - Purchase receipts and dispatch asset selection now enforce the internal warehouse path used by current operations
- **Repo-local .env Loading** - Runtime bootstrap loads local `.env` values for mailbox, RFQ AI, and test outbound-email overrides
- **LibreOffice-free Document Generation** - Quotation and Delivery PDFs rendered directly from HTML templates via WeasyPrint
- **Template Fidelity Tuning** - Excel-style quotation and 签收单 layouts tuned against reference PDF output
- **Asset Create Batch Flow** - Create multiple assets in one submission with per-row serial/status input
- **Searchable Create Controls** - Search-enabled dropdowns on asset create/edit for category, brand, model, and location
- **Brand-Scoped Model Selection** - Model options on asset create/edit are filtered by selected brand
- **Expanded Template i18n Coverage** - Placeholder/ARIA/title attribute strings wrapped and translated in zh-cn templates
- **Admin Reliability Fixes** - Restored blank admin changelist overrides for company models
- **Safe Model Deletion Handling** - Graceful protected-reference errors for asset model delete operations
- **Warehouse Slot Structure** - Zone/rack/shelf support added to locations and assets, with warehouse-only validation
- **Advanced Asset List Workflow** - Grouped non-serialized rows, drill-down mode, and row-level navigation
- **Batch Edit Operations** - Bulk edit endpoint/UI supports partial-quantity updates with slot-aware validation
- **Create-Form Model Autofill** - Selecting model now auto-syncs category and brand
- **Duplicate Serial Hardening** - Duplicate serials blocked in batch create frontend and backend checks
- **Export Data Reliability** - Export uses accessible assets scope and current location display helpers
- **Company User Edit Flow** - Users list edit action is fully wired with matching URL converter type
- **Company CSV Import Workflows** - Companies, locations, and company contacts now support sample CSV, preview, and confirm import pages
- **Import Rollback Protection** - Latest import per user/module can be rolled back for companies, locations, company contacts, and assets
- **Import Result Dashboard** - Shared result page now shows total, processed, created, updated, skipped, and error counts plus row-level issues
- **Company Contacts Model** - Company contacts now support recipient-first records with optional linked auth users and reusable contact helpers
- **Expanded Location Schema** - Locations now support bilingual names, secondary codes, Chinese address, and linked company contacts
- **Location Duplicate Update Mode** - Location import can update matched entries instead of only skipping duplicates
- **Count Accuracy Fixes** - Company-contact and location list badges/cards now display full totals instead of page-size counts
- **Multi-Role Admin System** - Users now support additive administrator roles with persistent role records and admin/API/template compatibility helpers
- **Order Management Access Gating** - Navigation and direct workflow URLs are restricted to authorized order-management users
- **Asset Change Logs** - Asset-related audit records now live under Assets with clickable list/detail pages and import/export coverage
- **Audit Dashboard Split** - Asset audits are separated into Dashboard, New Audit, and History views with improved back-navigation and detail context
- **Product Price Lifecycle Tracking** - Unified prices enforce exactly one catalog target (`model` or `service_item`), preserve inactive history, and keep current rows unique per catalog item
- **Stable Product Model Selection** - Product add/edit uses a native filtered selector to avoid browser-specific issues with custom dropdown widgets
- **Mailbox Module** - Order-management users can configure IMAP/POP3 receive plus SMTP send settings, browse inbox/outbox views, and sync messages from settings-driven windows
- **Automatic Mail Sync** - Mailboxes can auto-sync every 5 minutes: a `runserver` thread in dev, and `manage.py sync_mailboxes` under a systemd timer (`docker/systemd/waypost-mailbox-sync.{service,timer}`) with a cross-process Redis lock in production
- **Settings Consolidation** - Account settings now include mailbox controls and 2FA management actions in one place
- **Workflow Hardening** - Quotation contact fallbacks, mailbox sync locking, admin edit validation, and translated admin-role display issues were fixed
- **Single Superuser Marker** - `is_superuser` is the only source of superuser authority; the duplicate `AdminRole(code='superadmin')` row is retired, with a backfill so no role-holder loses access. `is_staff` is untouched, so no account gains `/admin/` login. The user form can grant it, guarded against demoting the last active superuser
- **Split User Directories** - `/accounts/users/` lists Waypost-side accounts and `/hongwen/users/` lists customer accounts; an account holding both identities appears in each. The mixed Type column and `user_type` filter are gone, while the API keeps `user_type` for the mini program
- **Account Deletion with Evidence** - A confirm page lists exactly what the cascade will remove, computed with Django's `NestedObjects` collector, and refuses self-deletion, superusers, the last administrator and accounts with PROTECTed children. Most account references are `SET_NULL`, so deleting one does not destroy assets, devices or photos
- **Consolidated Admin Navigation** - One 用户管理 menu holds clients, both user directories, locations, contacts and add-user; the redundant Contacts menu and the four dead Reports links are gone
- **One Row-Action Pattern** - Every list row uses `d-inline-flex gap-1` with `btn-sm` outline icon buttons and tooltips (`docs/DESIGN_SYSTEM.md` §6.4), and controls now follow the view's own authorization so Waypost administrators can actually act on the directory
- **Hongwen Console Observation** - A Hongwen administrator can browse any user's conversations through a searchable picker, with rename and delete; sending still resolves against the caller, so an admin cannot write into a customer's history or learning profile
- **Inspections Scheduling Calendar** - The month view renders as Mon-Fri columns against week-of-month rows, keeping the full AM/PM store lists and drag-to-reschedule, with weekends and any leading partial week collected in an overflow strip
- **Inspection List Columns** - Store address and location contact are available, chosen per user and stored server-side so the layout follows the account rather than the browser
- **Field-Engineer Roster Assign** - Assignment type-aheads the active engineer roster and matches by Chinese name or phone number, creating a missing engineer on the spot; a typed phone number is stored as a phone number rather than invented as a name
- **Inspection Comments** - The assigned engineer and managers can post notes on an inspection; authors delete their own, managers delete any, and the thread is scoped to inspections the requester can already see

#### Database Schema

- `accounts.User` - Custom user with roles and 2FA
- `companies.Company` - Organization management
- `Company.parent_company` - groups clients (e.g. a holding company over its brand clients)
- `companies.Location` - Physical locations with hierarchy
- `companies.CompanyUser` - Company contacts with optional linked user associations
- `companies.ImportRun` - Import execution ledger for rollback tracking
- `companies.ImportRunChange` - Per-record rollback snapshot history
- `assets.AssetCategory` - Asset categorization
- `assets.AssetBrand` - Brand/manufacturer management
- `assets.AssetModel` - Hardware models within brands
- `assets.Asset` - Main asset model with full lifecycle
- `assets.AssetAssignment` - Assignment history tracking
- `assets.AssetMaintenance` - Maintenance scheduling and records
- `products.ServiceItem` - Standalone catalog entries for non-asset service offerings
- `products.ProductPrice` - Unified price list for hardware models and service items
- `assets.AssetActivityLog` / `assets.AssetFieldChange` - Field-level asset change tracking (replaces the retired `audit` app)
- `inspections.*` - Store inspections: batches, stores, devices, Wi-Fi weak points, sign-off logs, comments, per-user list column preferences

### v0.11.0 Migration Notes

- `printers/migrations/0001_initial.py` - new `printers.PrinterConfig` table (label printer registry).
- `assets/migrations/0018_asset_is_pending_review_asset_source.py` - adds `Asset.source` and `Asset.is_pending_review`.
- `accounts/migrations/0033_backfill_fe_invite_codes.py` - backfills NULL invite codes for field engineers.
- `accounts/migrations/0034_field_engineers_no_password.py` - makes FE-only accounts' passwords unusable (they sign in via the mini program, not the web). **Operator note:** existing FE-only users lose web login by design.
- No manual steps; all are additive/data migrations. The print agent exe is committed at `runtime/print_agent/waypost-print-agent.exe` and served by `/printers/agent/download/`.

### v0.4.0 Migration Notes

**Read this before deploying.** v0.4.0 ships the prepared-but-untagged v0.3.0 migrations
plus the new `hongwen` app:

- `hongwen/0001_initial` — creates the Hongwen customer-helpdesk tables (additive).
- `hongwen/0002_pgvector` — vendor-guarded `CREATE EXTENSION vector` (PostgreSQL only;
  SQLite skips). Requires the `pgvector/pgvector:pg16` image (compose updated from
  `postgres:16`; the data volume persists across the image switch).
- `accounts/0024_llmcallrecord`, `inspections/0006_remove_photo_zip`,
  `inspections/0007_remove_storeinspection_inspections_locatio_f449d8_idx_and_more` —
  as documented under v0.3.0 below. **inspections/0007 needs the duplicate-triple dry run
  first** (prod pre-deploy check = 0 duplicates across 126 rows, verified).

Rollback for the inspections data is Tier 3 — restore the pre-deploy `pg_dump`
(`db_2026-11-19-232917.dump`) — not `migrate <app> zero`. The runner-drift gate refuses to
deploy if the host's `docker/bin/*.sh` differs from the tag (re-dispatch with
`reinstall_runner=true`).

### v0.3.0 Migration Notes

**Read this before deploying.** v0.3.0 adds 3 migration files across 2 apps:

- `accounts/0024_llmcallrecord` — creates the RFQ metering table. Additive only; the
  reverse drops an empty table, so this one is **not** a one-way door.
- `inspections/0006_remove_photo_zip` — drops the retired `StoreInspection.photo_zip`
  column. **One-way door:** reversing restores the column but not the deleted archives.
- `inspections/0007_remove_storeinspection_inspections_locatio_f449d8_idx_and_more` —
  adds `uniq_store_inspection_location_date_slot` on `(location, inspection_date, slot)`.
  **Reversible in schema, irreversible in data**, and it **cannot apply while a duplicate
  triple exists** — the container entrypoint migrates on start, so a leftover duplicate
  means the app never comes up. Run the dry run against production first:
  `python manage.py merge_duplicate_inspections` (no `--apply`), then decide on any
  reported group before tagging (`docs/RELEASE_PROCEDURE.md` §6.1, §9.2b).

Rollback for the data is therefore Tier 3 — restore the pre-deploy `pg_dump` — not
`migrate <app> zero`. `ci-deploy.sh` takes that checkpoint automatically before the
release, and the runner-drift gate refuses to deploy if the host's `docker/bin/*.sh`
differs from the tag (re-dispatch with `reinstall_runner=true` to install them).

The full list is in `CHANGELOG.md` → “Release Notes v0.3.0” → Migration Files Added.

### v0.2.0 Migration Notes

**Read this before deploying.** v0.2.0 adds 20 migration files across 7 apps and
removes the `audit` app. Two of the new migrations are one-way doors
(`docs/RELEASE_PROCEDURE.md` §9.2):

- `accounts/0017_normalize_blank_employee_ids`
- `accounts/0019_encrypt_mailbox_passwords_with_fernet`

Reversing them restores the schema but **not** the data, and mailbox credentials
re-encrypted under Fernet cannot be read by pre-0.2.0 code. Rollback is therefore
Tier 3 — restore the pre-deploy `pg_dump` — not `migrate <app> zero`.

In the containerised deployment the entrypoint runs `migrate --noinput` before
Gunicorn starts, and `ci-deploy.sh` takes a `pg_dump` checkpoint first
(`docs/DEPLOYMENT.md` §2.8). On a bare-metal install:

```bash
python manage.py migrate
```

The full list is in `CHANGELOG.md` → “Release Notes v0.2.0” → Migration Files Added.
The retired `audit` app leaves no orphaned tables in the production database
(verified: no `audit*` tables and no `audit` rows in `django_migrations`).

### v0.1.7 Migration Notes

Run database migrations before deploying v0.1.7:

```bash
python manage.py migrate
```

New migration files included in this release:

- `deliveries/migrations/0002_deliveryitem_quotation_item_and_service_lines.py`
- `products/migrations/0003_serviceitem_alter_productprice_options_and_more.py`
- `products/migrations/0004_migrate_service_prices_to_service_items.py`
- `quotations/migrations/0006_quotationitem_service_item.py`
- `quotations/migrations/0007_backfill_quotationitem_service_item.py`

---

## TODO

1. for do pages like http://127.0.0.1:8000/en-us/deliveries/16/, we should able to edit the fields
2. for po, rename status ordered to purchasing
3. for do creation http://127.0.0.1:8000/en-us/deliveries/create/from-quotation/60/, delivery method should be a droplist of: 送货上门，快递运输，订货方上门自取。 and default to 送货上门
4. when an asset is dispatched, update its status
5. on pages like http://127.0.0.1:8000/en-us/deliveries/20/, keep the upload button and rename it to upload more once we uploaded a file, and rename mark delivered button to upload and mark delivered while also adding the upload function to it

for page http://127.0.0.1:8000/en-us/invoices/invoice-info/, we need this page, but need to build from scratch:
1. for each quotation and delivery order combo, we need to import the invoice combo, refer to the ofd, pdf and zip files under template_files
2. we then need to extract the total with customer name, tax, total without tax, tax, created date and invoice number from the pdf or xml file in the zip. it is 
古驰（中国）贸易有限公司, 1210.23, 139.23, 1071
2026年04月13日 and 26312000002243628076 for the sample files. we can use regex to extract these information. we will then match these file combos with the info to our existing quotations.



### jd
加入顺丰京东快递api for dispatching and delivery tracking


### High Priority

- [ ] **Enhanced Mobile Features** - Barcode scanning and offline capability
- [ ] **REST API Development** - API endpoints for mobile integration

### Medium Priority

- [ ] **Performance Optimization** - Query optimization and caching
- [ ] **Depreciation Enhancement** - Detailed depreciation reports
- [ ] **Workflow Automation**

### Future Features

- [ ] **WeChat Mini Program Integration**
  - Device audit/inspection for admins and field engineers
  - Quick item lookup (admins)
  - Quick item addition (admins)
  - Barcode scanning support

- [ ] **Write-off Processing** - Formal asset disposal workflow
- [ ] **Bulk Assignment/Return Reports** - Report generation for bulk operations
- [ ] **Photo-based Audit** - Audit with updated asset photos, SN, asset numbers
- [ ] **Grouped Auditing** - Audit by company and location

## Order Management System

### Overview

A complete business workflow for managing quotations, purchase orders, deliveries, and invoices, integrated with the asset management system. Hardware lines are purchased and received into inventory as assets, while service lines stay in a separate catalog and can flow through quotation and delivery without creating asset records.

### Future Reference Summary

- Scope delivered in v0.1.0: end-to-end workflow from quotation creation to client dispatch and Esker forwarding.
- Scope delivered in v0.1.1: quotation and delivery document rendering migrated to direct HTML PDF generation with template fidelity tuning.
- Scope delivered in v0.1.2: asset create UX modernization (searchable selects, brand-filtered models, batch creation), broader template attribute translation coverage, and admin/delete stability hardening.
- Scope delivered in v0.1.3: warehouse slot schema + UI integration, grouped asset listing with batch edit workflow, export/access-scope fixes, and company user edit-route completion.
- Scope delivered in v0.1.4: preview-confirm CSV import flows for companies/locations/contacts, shared import-result reporting, rollback tracking for imports, and company-contact/location data model expansion.
- Scope delivered in v0.1.5: multi-role admin migration, order-management permission gating, product price history/derived-model behavior, and user-configurable mailbox inbox/outbox workflows with auto-sync.
- Scope delivered in v0.1.6: mailbox RFQ classification/reprocessing with authorized-sender gating, separate `ServiceItem` catalog pricing, service-aware quotation and delivery handling, workflow-dashboard stock consolidation, and repo-local `.env` runtime loading.
- Scope delivered in v0.1.7: dedicated service catalog adoption, direct-dispatch fulfillment for stock-covered quotations, service-aware delivery lines, and hardware-only cleanup across asset-facing pages.
- Scope delivered in v0.2.0: store-inspection module (`inspections` app) and an offline-first WeChat mini program, the Waypost rebrand, a token-driven design system with complete zh-cn coverage, containerised ECS deployment with tag-promoted CI/CD, and Fernet encryption of mailbox/SMTP credentials.
- Scope delivered in v0.3.0: quotation Excel import with per-line review and ledger rollback, RFQ LLM spend metering/cap/scheduling, a gated OSS media backend with derived thumbnails, RDS-aware deploy checkpointing plus a runner-drift gate, debug-only dev-login and mail-override guards, new-user zh-cn/Asia/Shanghai defaults, ADRs 0013–0020 and an operations runbook.
- Core workflow stages: quotation (draft/sent/confirmed) -> direct dispatch or purchase conversion and receipt -> delivery dispatch and signed completion -> invoice batch import/recalculation/document generation -> email dispatch tracking.
- Key data extensions: `products.ProductPrice`, `customers.CustomerProfile`, `quotations.Quotation*`, `purchases.PurchaseOrder*`, `deliveries.DeliveryOrder*`, `invoices.WeeklyOrderBatch`, `invoices.InvoiceInfo*`, `invoices.EmailDispatch`, `invoices.WorkflowStatusAudit`.
- Key automation paths: quotation HTML-PDF generation, delivery HTML-PDF generation, invoice information template generation with PDF fallback, bulk weekly Sharepoint import, mailbox inbox/outbox sync, RFQ classification/draft quotation generation, and SMTP dispatch caching.
- Workflow governance: dashboard Kanban with integrated stock overview, pending-task notifications, cross-entity workflow search, and status badge standardization.
- Operational validation baseline: full smoke transition run verified quotation -> purchase -> delivery -> invoice -> dispatch transitions in Django test client flow.

### Integration with Asset Management

The system leverages existing Waypost infrastructure:

| Existing Component | Used For |
|-------------------|----------|
| `assets.AssetBrand` | Product brands (repurposed for product catalog) |
| `assets.AssetModel` | Hardware product models |
| `products.ServiceItem` | Service catalog entries kept outside the Assets app |
| `products.ProductPrice` | Unified price list for both hardware and services |
| `companies.Company` | Customer companies |
| `customers.CustomerProfile` | Customer contacts and delivery defaults (attn, tel, address) |
| `assets.Asset` | Purchased products added as assets |
| `assets.AssetAssignment` | Dispatch to stores/offices |

### Data Models

#### Catalog and Pricing

Hardware catalog entries continue to use `AssetBrand` and `AssetModel`. Service offerings are stored separately in `products.ServiceItem`. `products.ProductPrice` remains the unified pricing layer for both catalog types.

| Model | Fields |
|-------|--------|
| `ServiceItem` | `service_group`, `name`, `description`, `unit`, `is_active` |
| `ProductPrice` | `brand`/`model` for hardware or `service_item` for services, `unit`, `price_without_tax`, `price_with_tax`, `tax_rate`, `is_current` |

#### Customers (extends existing Company)

| Model | Fields |
|-------|--------|
| `CustomerProfile` | `company` (OneToOne→Company), `contact_person`, `phone`, `email`, `delivery_address`, `delivery_city`, `delivery_contact`, `delivery_phone`, `delivery_method`, `tax_id` |

#### Quotations

| Model | Fields |
|-------|--------|
| `Quotation` | `quotation_number`, `customer`, `quotation_date`, `valid_until`, `attn`, `tel`, `status`, `total_without_tax`, `total_with_tax`, `notes` |
| `QuotationItem` | `quotation` (FK), `brand`, `product_description`, `user_brand`, `user_name`, `unit`, `quantity`, `price_without_tax`, `price_with_tax`, `tax_amount`, `line_total` |
| `QuotationAttachment` | `quotation` (FK), `attachment_type` (invoice_pdf/invoice_ofd/invoice_xml/email_confirm), `file`, `uploaded_at`, `notes` |

#### Deliveries

| Model | Fields |
|-------|--------|
| `DeliveryOrder` | `delivery_number`, `quotation`, `delivery_date`, `收货人`, `电话`, `交货地址`, `交货方式`, `status`, `signed_file`, `remarks` |
| `DeliveryItem` | `delivery_order` (FK), `asset` (FK→Asset), `serial_number`, `brand`, `product_description`, `user_brand`, `user_name`, `quantity` |

#### Invoices

| Model | Fields |
|-------|--------|
| `WeeklyOrderBatch` | `batch_id`, `sharepoint_file`, `uploaded_at`, `processed_at`, `status` |
| `InvoiceInfo` | `invoice_number` (yymmdd+##), `invoice_date`, `payment_due_date`, `bill_to`, `kering_group_po_number`, `internal_order`, `sap_cost_center`, `total_amount`, `net_amount`, `tax_amount`, `gross_amount`, `tax_rate`, `weekly_batch` (FK) |
| `InvoiceInfoItem` | `invoice_info` (FK), `description`, `unit_price`, `quantity`, `total_price`, `net_amount`, `tax_amount`, `gross_amount` |
| `EmailDispatch` | `quotation` (FK), `sent_to`, `cc`, `sent_at`, `esker_sent`, `esker_sent_at`, `attachments` (JSON), `status` |

### Template Files

| Template | Purpose | Key Fields |
|----------|---------|------------|
| `invoice information template.xlsx` | Invoice info sheet | Bill To, PI Number, Invoice Date, Due Date, amounts, PO Number, SAP Cost Center, line items |
| `quotations/pdf_excel_style.html` | Quotation PDF (active) | quote header, line items, totals, remark, signature blocks |
| `deliveries/pdf_excel_style.html` | Delivery PDF (active) | 订货方, 收货人, 电话, delivery items, delivery info, signature blocks |

---

---

## Test Accounts

| Username | Password | Role |
|----------|----------|------|
| `testuser` | `testpass123` | Viewer |
| `admin` | `hjadmpass` | Superadmin |

### Database Credentials (PostgreSQL)

| Field | Value |
|-------|-------|
| Database | `waypost_db` |
| Username | `waypost_django` |
| Password | `waypost_djangopass` |
| Host | `127.0.0.1:5433` |

---

## Development Guidelines

1. **Coding Standards**
   - Django best practices
   - Extensive comments for maintainability
   - Bootstrap 5 responsive design

2. **Environment**
   - Use the repo-local virtual environment (`.venv`)
   - SQLite for development, PostgreSQL for production
   - Docker deployment planned

3. **Branching**
   - Work in feature branches
   - Commit message convention: clear, descriptive