# Algorithm Funnel AI — Omnichannel AI Sales & Support SaaS

Multi-tenant omnichannel AI platform built with **FastAPI**, **PostgreSQL**, **Redis**, **Docker**, and **Pydantic AI (Gemini)**. Designed to capture leads from paid ads and e-commerce stores, qualify them instantly across messaging channels, run automated follow-up funnels, and manage conversations in a unified 3-column human-in-the-loop inbox.

> **Portfolio Build / MVP** — Includes production-ready Docker/Caddy templates, security hardening, and simulation fallbacks so every workflow can be tested locally with or without external API credentials.

## Demo y Capturas

- **Video Demo Comercial (1080p Full HD con locución neural y subtítulos):** [demo_output/demo_comercial_final.mp4](demo_output/demo_comercial_final.mp4)
- **Guion comercial sincronizado:** [demo_output/guion_demo.md](demo_output/guion_demo.md)

| Landing Comercial | Inbox Omnicanal IA en Vivo |
| :---: | :---: |
| ![Landing Page](demo_output/screenshots/01_landing.png) | ![Inbox Omnicanal en Tiempo Real](demo_output/screenshots/02_inbox.png) |

| CRM & Pipeline Kanban (`/crm`) | Embudos de Venta IA (`/funnels`) |
| :---: | :---: |
| ![CRM & Pipeline Kanban](demo_output/screenshots/03_crm_kanban.png) | ![Embudos de Venta IA](demo_output/screenshots/04_funnels.png) |

| Mis Agentes IA (`/agents`) | Ventas, Órdenes e Inventario (`/orders`) |
| :---: | :---: |
| ![Mis Agentes IA](demo_output/screenshots/05_agents.png) | ![Ventas y Órdenes](demo_output/screenshots/06_inventory_orders.png) |

## Key Features

- **3-Column Omnichannel Inbox & Real-Time WebSocket Sync (`/inbox`):** Unified view for WhatsApp, Instagram DM, Facebook Messenger, Web Widget, and SMS with live Redis Pub/Sub → WebSocket updates (Cloudflare Tunnel keepalive-ready), customer 360° clickable CRM drawer, and 1-click human handoff (auto-pauses AI and active funnels when a human replies).
- **Dedicated CRM & Pipeline (`/crm`):** Interactive Kanban board (drag & drop + quick stage selector across `Nuevo`, `Calificado`, `En Seguimiento`, `Propuesta Enviada`, `Ganado`, `Perdido`) and compact Table view, live KPIs & conversion rate, real-time AI/Human/Escalated handler badges, manual lead creation, and RBAC-protected CSV export.
- **Editable Multi-Channel AI Agents (`/agents`):** Create, edit (preserving AES-256 encrypted tokens when left blank), pause/resume, and manage per-channel commercial instructions.
- **Inventory, Orders & 3-Tier RBAC (`/inventory`, `/orders`, `/team`):** Stock reservations, blind physical counts, accountant-ready CSV exports with formula-injection protection, and Owner/Admin/Agent role hierarchy.
- **Automated Testing & Red Team Security Suite (`tests/`):** 35 `pytest` tests covering E2E multi-channel flows, CRM Kanban, cross-container pause/resume, RBAC, and 6 Red Team attack vectors.
- **Automated Multi-Step Sales Funnels:** Background worker (`app/worker.py`) executing scheduled sequences:
  1. Immediate WhatsApp qualification message
  2. Delayed AI-generated HTML email with custom tenant branding (logo, banner image, brand color, CTA button, signature + live preview)
  3. Follow-up WhatsApp + optional **BYO Twilio SMS** rescue + Meta Custom Audience retargeting sync
- **Lead & E-commerce Integrations:**
  - **Meta Cloud API:** WhatsApp, Instagram DM, Messenger, and `leadgen` Lead Ads webhooks
  - **Google Ads & Universal Web Forms:** Tenant-scoped webhook (`/webhooks/leads/{tenant_id}`) protected with per-tenant API keys
  - **Shopify:** Order lookup, catalog search, and `checkouts/create` / `orders/create` webhooks for abandoned-cart recovery
  - **Meta Ads Copilot:** Audits campaign spend, CTR, and CPL via Marketing API
- **SaaS Auth & Billing:**
  - Multi-tenant data isolation in PostgreSQL
  - Email/password auth (`PBKDF2-SHA256`), single-use password reset tokens, and Google OAuth 2.0 flow
  - **Stripe Billing** integration (`app/billing.py`): Checkout subscriptions, Customer Portal, webhook handler, and monthly usage quotas
- **Embeddable Web Chat Widget:** Lightweight `/widget.js` script ready to embed on Shopify, WordPress, or custom sites.

## Security Architecture

- Per-tenant credentials (Meta, Shopify, SMTP, Twilio) encrypted at rest with **Fernet (AES-256)**
- HMAC signature verification on Meta, Shopify, and Stripe webhooks
- Strict production secret validation (`validate_production_secrets()`), CSRF same-origin checks, IP login rate limiting via Redis, security headers (CSP/HSTS/X-Frame-Options), and prompt-injection guardrails

## Tech Stack

- **Backend:** Python, FastAPI, Pydantic AI (Google Gemini), `httpx`, `asyncpg`
- **Data & Queue:** PostgreSQL, Redis (async job queue, deduplication, rate limiting, OAuth state)
- **Payments & Messaging:** Stripe Billing, Meta Graph API, Shopify Admin API, Twilio SMS, SMTP/TLS
- **Frontend:** Server-rendered responsive HTML/CSS/JS (Dark & Light modes) + standalone landing page (`landing/index.html`)
- **Infra:** Docker, Docker Compose (local & production), Caddy (automatic HTTPS)

## Project Structure

```text
whatsapp-ai-agent-pro/
├── app/
│   ├── main.py              # FastAPI routes, Auth, Webhooks & 3-column Inbox UI
│   ├── ui.py                # Design system, Dark/Light themes & app shell
│   ├── agent.py             # Pydantic AI agent & 7 business tools
│   ├── processor.py         # Message routing, quotas & funnel step runner
│   ├── worker.py            # Async queue consumer & funnel scheduler
│   ├── database.py          # Multi-tenant PostgreSQL schema & queries
│   ├── redis_client.py      # Queue, locks, rate limiting & OAuth state
│   ├── channels.py          # WhatsApp, Messenger, Instagram & Lead Ads
│   ├── email_service.py     # Branded HTML email renderer & SMTP sender
│   ├── sms_service.py       # BYO Twilio SMS rescue service
│   ├── shopify_service.py   # Shopify Admin API & HMAC verification
│   ├── ads_analyst.py       # Meta Ads insights & Custom Audience sync
│   ├── billing.py           # Stripe Checkout, Portal & webhook handler
│   ├── security.py          # Fernet encryption, PBKDF2, tokens & sanitizers
│   ├── schemas.py           # Pydantic request/response contracts
│   └── config.py            # Environment settings
├── landing/index.html       # Standalone responsive SaaS landing page
├── Dockerfile
├── docker-compose.yml       # Local stack (API + Worker + Postgres + Redis)
├── docker-compose.prod.yml  # Production template with Caddy HTTPS
├── Caddyfile 
├── requirements.txt
└── .env.example