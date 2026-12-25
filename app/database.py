import asyncio
from datetime import datetime, timedelta, timezone
import re
import secrets
from typing import Optional
import asyncpg
from app.auth_helpers import hash_invite_token, safe_avatar_src
from app.config import (
    DATABASE_URL,
    DEFAULT_HUMAN_AGENT_PHONE,
    DEFAULT_PHONE_NUMBER_ID,
    DEFAULT_WHATSAPP_TOKEN,
)
from app.core.permissions import normalize_role
from app.security import (
    decrypt_secret,
    encrypt_secret,
    hash_password,
    safe_hex_color,
    safe_http_url,
)

_pool: Optional[asyncpg.Pool] = None


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24] or "tenant"
    return f"{base}-{secrets.token_hex(3)}"


async def init_db() -> None:
    """Initializes PostgreSQL pool and ensures base SaaS tables exist before Alembic migrations."""
    global _pool
    for attempt in range(8):
        try:
            _pool = await asyncpg.create_pool(DATABASE_URL, min_size=2, max_size=20)
            async with _pool.acquire() as conn:
                await conn.execute("SELECT pg_advisory_lock(101010);")
                try:
                    await conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS tenants (
                            tenant_id TEXT PRIMARY KEY,
                            company_name TEXT NOT NULL,
                            website TEXT NOT NULL DEFAULT '',
                            company_logo_url TEXT NOT NULL DEFAULT '',
                            call_slots TEXT NOT NULL DEFAULT '',
                            escalation_rules TEXT NOT NULL DEFAULT 'Escalar si el cliente pide hablar con un especialista o expresa molestia.',
                            human_agent_phone TEXT NOT NULL DEFAULT '',
                            meta_ad_account_id TEXT NOT NULL DEFAULT '',
                            meta_audience_id TEXT NOT NULL DEFAULT '',
                            encrypted_ads_token TEXT NOT NULL DEFAULT '',
                            shopify_domain TEXT NOT NULL DEFAULT '',
                            encrypted_shopify_token TEXT NOT NULL DEFAULT '',
                            encrypted_shopify_secret TEXT NOT NULL DEFAULT '',
                            smtp_host TEXT NOT NULL DEFAULT '',
                            smtp_port INTEGER NOT NULL DEFAULT 587,
                            smtp_user TEXT NOT NULL DEFAULT '',
                            encrypted_smtp_pass TEXT NOT NULL DEFAULT '',
                            email_logo_url TEXT NOT NULL DEFAULT '',
                            email_banner_url TEXT NOT NULL DEFAULT '',
                            email_brand_color TEXT NOT NULL DEFAULT '#6366f1',
                            email_cta_text TEXT NOT NULL DEFAULT '',
                            email_cta_url TEXT NOT NULL DEFAULT '',
                            email_signature TEXT NOT NULL DEFAULT '',
                            twilio_account_sid TEXT NOT NULL DEFAULT '',
                            encrypted_twilio_token TEXT NOT NULL DEFAULT '',
                            twilio_from_number TEXT NOT NULL DEFAULT '',
                            webhook_lead_key TEXT NOT NULL DEFAULT '',
                            plan_tier TEXT NOT NULL DEFAULT 'trial',
                            stripe_customer_id TEXT NOT NULL DEFAULT '',
                            stripe_subscription_id TEXT NOT NULL DEFAULT '',
                            subscription_status TEXT NOT NULL DEFAULT 'trial',
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        );

                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS company_logo_url TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS meta_ad_account_id TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS meta_audience_id TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS encrypted_ads_token TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS shopify_domain TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS encrypted_shopify_token TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS encrypted_shopify_secret TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS smtp_host TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS smtp_port INTEGER NOT NULL DEFAULT 587;
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS smtp_user TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS encrypted_smtp_pass TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS email_logo_url TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS email_banner_url TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS email_brand_color TEXT NOT NULL DEFAULT '#6366f1';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS email_cta_text TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS email_cta_url TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS email_signature TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS twilio_account_sid TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS encrypted_twilio_token TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS twilio_from_number TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS webhook_lead_key TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS stripe_customer_id TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS stripe_subscription_id TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS subscription_status TEXT NOT NULL DEFAULT 'inactive';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS onboarding_completed BOOLEAN NOT NULL DEFAULT FALSE;
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS industry TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS country TEXT NOT NULL DEFAULT 'MX';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS contact_phone TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS team_size TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS primary_goal TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS vip_setup_status TEXT NOT NULL DEFAULT 'none';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS vip_setup_tier TEXT NOT NULL DEFAULT 'none';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS vip_setup_paid_at TIMESTAMPTZ;
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS vip_setup_notes TEXT NOT NULL DEFAULT '';

                        CREATE TABLE IF NOT EXISTS security_audit_reports (
                            id SERIAL PRIMARY KEY,
                            triggered_by TEXT NOT NULL DEFAULT 'cron',
                            overall_status TEXT NOT NULL DEFAULT 'PASS',
                            critical_count INTEGER NOT NULL DEFAULT 0,
                            high_count INTEGER NOT NULL DEFAULT 0,
                            medium_count INTEGER NOT NULL DEFAULT 0,
                            findings_json JSONB NOT NULL DEFAULT '[]'::jsonb,
                            metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        );
                        CREATE INDEX IF NOT EXISTS idx_sec_audit_created ON security_audit_reports (id DESC);
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS default_currency CHAR(3) NOT NULL DEFAULT 'MXN';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS billing_currency CHAR(3) NOT NULL DEFAULT 'MXN';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS timezone TEXT NOT NULL DEFAULT 'America/Mexico_City';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS overage_mode TEXT NOT NULL DEFAULT 'pay_as_you_go';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS monthly_quota_override INTEGER;
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS allowed_widget_origins TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS quota_alert_sent_month TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS encrypted_meta_app_secret TEXT NOT NULL DEFAULT '';
                        ALTER TABLE tenants ADD COLUMN IF NOT EXISTS webhook_verify_token TEXT NOT NULL DEFAULT '';

                        UPDATE tenants
                        SET webhook_lead_key = md5(random()::text || clock_timestamp()::text || tenant_id)
                        WHERE webhook_lead_key = '';

                        CREATE TABLE IF NOT EXISTS users (
                            id SERIAL PRIMARY KEY,
                            email TEXT UNIQUE NOT NULL,
                            password_hash TEXT NOT NULL,
                            tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
                            role TEXT NOT NULL DEFAULT 'owner',
                            auth_provider TEXT NOT NULL DEFAULT 'local',
                            full_name TEXT NOT NULL DEFAULT '',
                            avatar_url TEXT NOT NULL DEFAULT '',
                            is_active BOOLEAN NOT NULL DEFAULT TRUE,
                            is_superadmin BOOLEAN NOT NULL DEFAULT FALSE,
                            session_version INTEGER NOT NULL DEFAULT 1,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        );
                        ALTER TABLE users ADD COLUMN IF NOT EXISTS auth_provider TEXT NOT NULL DEFAULT 'local';
                        ALTER TABLE users ADD COLUMN IF NOT EXISTS full_name TEXT NOT NULL DEFAULT '';
                        ALTER TABLE users ADD COLUMN IF NOT EXISTS avatar_url TEXT NOT NULL DEFAULT '';
                        ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;
                        ALTER TABLE users ADD COLUMN IF NOT EXISTS is_superadmin BOOLEAN NOT NULL DEFAULT FALSE;
                        ALTER TABLE users ADD COLUMN IF NOT EXISTS session_version INTEGER NOT NULL DEFAULT 1;
                        UPDATE users SET role = 'owner' WHERE role IS NULL OR role = '';

                        CREATE TABLE IF NOT EXISTS user_sessions (
                            jti TEXT PRIMARY KEY,
                            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                            tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
                            ip_address TEXT NOT NULL DEFAULT '',
                            user_agent TEXT NOT NULL DEFAULT '',
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                            expires_at TIMESTAMPTZ NOT NULL,
                            revoked_at TIMESTAMPTZ
                        );
                        CREATE INDEX IF NOT EXISTS idx_user_sessions_user_active
                            ON user_sessions (user_id, revoked_at, expires_at);

                        CREATE TABLE IF NOT EXISTS team_invites (
                            id SERIAL PRIMARY KEY,
                            tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
                            email TEXT NOT NULL,
                            full_name TEXT NOT NULL DEFAULT '',
                            role TEXT NOT NULL DEFAULT 'agent',
                            token_hash TEXT UNIQUE NOT NULL,
                            invited_by_email TEXT NOT NULL DEFAULT '',
                            expires_at TIMESTAMPTZ NOT NULL,
                            accepted_at TIMESTAMPTZ,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        );
                        CREATE INDEX IF NOT EXISTS idx_team_invites_tenant
                            ON team_invites (tenant_id, id DESC);

                        CREATE TABLE IF NOT EXISTS agents (
                            id SERIAL PRIMARY KEY,
                            tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
                            agent_name TEXT NOT NULL,
                            channel TEXT NOT NULL,
                            channel_account_id TEXT NOT NULL DEFAULT '',
                            waba_id TEXT NOT NULL DEFAULT '',
                            encrypted_token TEXT NOT NULL DEFAULT '',
                            system_instructions TEXT NOT NULL DEFAULT '',
                            is_active BOOLEAN NOT NULL DEFAULT TRUE,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        );
                        ALTER TABLE agents ADD COLUMN IF NOT EXISTS waba_id TEXT NOT NULL DEFAULT '';
                        CREATE UNIQUE INDEX IF NOT EXISTS idx_agents_channel_acct
                            ON agents (channel, channel_account_id)
                            WHERE channel_account_id <> '';
                        CREATE INDEX IF NOT EXISTS idx_agents_tenant ON agents (tenant_id, id ASC);

                        CREATE TABLE IF NOT EXISTS funnels (
                            id SERIAL PRIMARY KEY,
                            tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
                            funnel_name TEXT NOT NULL,
                            trigger_event TEXT NOT NULL,
                            step1_wa_prompt TEXT NOT NULL,
                            step2_delay_mins INTEGER NOT NULL DEFAULT 60,
                            step2_email_subject TEXT NOT NULL DEFAULT '',
                            step2_email_prompt TEXT NOT NULL DEFAULT '',
                            step3_delay_mins INTEGER NOT NULL DEFAULT 1440,
                            step3_wa_prompt TEXT NOT NULL DEFAULT '',
                            step3_send_sms BOOLEAN NOT NULL DEFAULT FALSE,
                            step3_sms_prompt TEXT NOT NULL DEFAULT '',
                            sync_meta_retargeting BOOLEAN NOT NULL DEFAULT TRUE,
                            is_active BOOLEAN NOT NULL DEFAULT TRUE,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        );
                        ALTER TABLE funnels ADD COLUMN IF NOT EXISTS step3_send_sms BOOLEAN NOT NULL DEFAULT FALSE;
                        ALTER TABLE funnels ADD COLUMN IF NOT EXISTS step3_sms_prompt TEXT NOT NULL DEFAULT '';

                        CREATE TABLE IF NOT EXISTS funnel_runs (
                            id SERIAL PRIMARY KEY,
                            tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
                            funnel_id INTEGER NOT NULL REFERENCES funnels(id) ON DELETE CASCADE,
                            prospect_name TEXT NOT NULL,
                            prospect_phone TEXT NOT NULL DEFAULT '',
                            prospect_email TEXT NOT NULL DEFAULT '',
                            context_data TEXT NOT NULL DEFAULT '',
                            current_step INTEGER NOT NULL DEFAULT 1,
                            status TEXT NOT NULL DEFAULT 'active',
                            next_run_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                            last_log TEXT NOT NULL DEFAULT '',
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        );
                        CREATE INDEX IF NOT EXISTS idx_funnel_runs_due
                            ON funnel_runs (status, next_run_at) WHERE status = 'active';

                        CREATE TABLE IF NOT EXISTS knowledge_docs (
                            id SERIAL PRIMARY KEY,
                            tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
                            title TEXT NOT NULL,
                            content TEXT NOT NULL,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        );

                        CREATE TABLE IF NOT EXISTS conversations (
                            tenant_id TEXT NOT NULL,
                            channel TEXT NOT NULL DEFAULT 'whatsapp',
                            user_phone TEXT NOT NULL,
                            customer_name TEXT NOT NULL,
                            ai_paused BOOLEAN NOT NULL DEFAULT FALSE,
                            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                            PRIMARY KEY (tenant_id, channel, user_phone)
                        );
                        ALTER TABLE conversations ADD COLUMN IF NOT EXISTS channel TEXT NOT NULL DEFAULT 'whatsapp';

                        CREATE TABLE IF NOT EXISTS messages (
                            id SERIAL PRIMARY KEY,
                            tenant_id TEXT NOT NULL,
                            channel TEXT NOT NULL DEFAULT 'whatsapp',
                            user_phone TEXT NOT NULL,
                            sender TEXT NOT NULL,
                            content TEXT NOT NULL,
                            intent TEXT,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        );
                        ALTER TABLE messages ADD COLUMN IF NOT EXISTS channel TEXT NOT NULL DEFAULT 'whatsapp';

                        CREATE TABLE IF NOT EXISTS qualified_leads (
                            id SERIAL PRIMARY KEY,
                            tenant_id TEXT NOT NULL,
                            channel TEXT NOT NULL DEFAULT 'whatsapp',
                            user_phone TEXT NOT NULL,
                            client_name TEXT NOT NULL,
                            service_needed TEXT NOT NULL,
                            project_goal TEXT NOT NULL,
                            status TEXT NOT NULL DEFAULT 'Nuevo',
                            notes TEXT NOT NULL DEFAULT '',
                            assigned_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                            assigned_user_name TEXT NOT NULL DEFAULT '',
                            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        );
                        ALTER TABLE qualified_leads ADD COLUMN IF NOT EXISTS channel TEXT NOT NULL DEFAULT 'whatsapp';
                        ALTER TABLE qualified_leads ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'Nuevo';
                        ALTER TABLE qualified_leads ADD COLUMN IF NOT EXISTS notes TEXT NOT NULL DEFAULT '';
                        ALTER TABLE qualified_leads ADD COLUMN IF NOT EXISTS assigned_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL;
                        ALTER TABLE qualified_leads ADD COLUMN IF NOT EXISTS assigned_user_name TEXT NOT NULL DEFAULT '';
                        ALTER TABLE qualified_leads ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
                        ALTER TABLE qualified_leads ADD COLUMN IF NOT EXISTS utm_source TEXT NOT NULL DEFAULT '';
                        ALTER TABLE qualified_leads ADD COLUMN IF NOT EXISTS utm_medium TEXT NOT NULL DEFAULT '';
                        ALTER TABLE qualified_leads ADD COLUMN IF NOT EXISTS utm_campaign TEXT NOT NULL DEFAULT '';
                        ALTER TABLE qualified_leads ADD COLUMN IF NOT EXISTS gclid TEXT NOT NULL DEFAULT '';
                        ALTER TABLE qualified_leads ADD COLUMN IF NOT EXISTS external_lead_id TEXT NOT NULL DEFAULT '';

                        CREATE INDEX IF NOT EXISTS idx_messages_tenant_ch_phone
                            ON messages (tenant_id, channel, user_phone, id DESC);
                        CREATE INDEX IF NOT EXISTS idx_messages_tenant_month
                            ON messages (tenant_id, created_at DESC);
                        CREATE INDEX IF NOT EXISTS idx_conversations_tenant_updated
                            ON conversations (tenant_id, updated_at DESC);
                        CREATE INDEX IF NOT EXISTS idx_leads_tenant_created
                            ON qualified_leads (tenant_id, id DESC);
                        """
                    )

                    exists = await conn.fetchval(
                        "SELECT 1 FROM tenants WHERE tenant_id = 'algorithm';"
                    )
                    if not exists:
                        lead_key = secrets.token_hex(16)
                        await conn.execute(
                            """
                            INSERT INTO tenants (
                                tenant_id, company_name, website, call_slots,
                                escalation_rules, human_agent_phone, webhook_lead_key,
                                email_cta_text, email_cta_url, email_signature, plan_tier,
                                subscription_status, onboarding_completed
                            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, 'agency', 'active', TRUE);
                            """,
                            "algorithm",
                            "Algorithm Soluciones",
                            "https://algorithmsoluciones.com",
                            "",
                            "Escalar a humano si pide cotización empresarial compleja a medida, pide hablar con un especialista o expresa molestia.",
                            DEFAULT_HUMAN_AGENT_PHONE,
                            lead_key,
                            "Agendar reunión de 15 min",
                            "https://algorithmsoluciones.com",
                            "Un saludo,\nEquipo Comercial — Algorithm Soluciones",
                        )
                        enc_wa = encrypt_secret(DEFAULT_WHATSAPP_TOKEN)
                        await conn.execute(
                            """
                            INSERT INTO agents (tenant_id, agent_name, channel, channel_account_id, encrypted_token, system_instructions)
                            VALUES
                            ('algorithm', 'Closer Comercial WhatsApp', 'whatsapp', $1, $2,
                             'Eres el especialista comercial de Algorithm en WhatsApp. Califica qué servicio digital necesita el prospecto, guarda el lead en CRM e invítalo a una llamada de 15 minutos.'),
                            ('algorithm', 'Agente Email & Propuestas', 'email_agent', '', '',
                             'Redacta correos comerciales claros, persuasivos y ejecutivos con llamada a la acción para agendar una reunión estratégica con Algorithm.'),
                            ('algorithm', 'Copiloto Analista Meta Ads', 'meta_ads_copilot', '', '',
                             'Audita gasto, CTR y costo por lead (CPL) en Meta Ads y entrega recomendaciones accionables.');
                            """,
                            DEFAULT_PHONE_NUMBER_ID,
                            enc_wa,
                        )
                        await conn.execute(
                            """
                            INSERT INTO funnels (
                                tenant_id, funnel_name, trigger_event, step1_wa_prompt,
                                step2_delay_mins, step2_email_subject, step2_email_prompt,
                                step3_delay_mins, step3_wa_prompt, step3_send_sms, step3_sms_prompt,
                                sync_meta_retargeting
                            ) VALUES (
                                'algorithm',
                                'Embudo Meta Lead Ads -> WhatsApp + Email + SMS + Retargeting',
                                'meta_lead_ad',
                                'Saluda por su nombre al prospecto que acaba de dejar sus datos en nuestro anuncio, menciona su interés y pregúntale cuál es su objetivo principal este mes.',
                                60,
                                'Propuesta rápida y siguientes pasos — Algorithm Soluciones',
                                'Redacta un correo breve agradeciendo su interés en nuestros servicios digitales, explica cómo escalamos ventas con web + pauta + IA e invítalo a responder.',
                                1440,
                                'Haz un seguimiento amable de 2 líneas por WhatsApp preguntando si pudo revisar el correo que le enviamos ayer y ofreciendo dos horarios de llamada.',
                                FALSE,
                                'Hola, te escribimos de Algorithm Soluciones. Te enviamos una propuesta breve a tu correo y WhatsApp, avísanos si deseas ver horarios.',
                                TRUE
                            );
                            """
                        )
                        await conn.execute(
                            """
                            INSERT INTO knowledge_docs (tenant_id, title, content) VALUES
                            ('algorithm', 'Desarrollo Web y E-commerce', 'Sitios web corporativos, landing pages de alta conversión y tiendas online en Shopify o a medida con SEO técnico y GA4/GTM. Entrega: 1 a 3 semanas.'),
                            ('algorithm', 'Campañas Meta Ads, Google Ads y TikTok Ads', 'Gestión de tráfico pago enfocada en leads calificados por WhatsApp y retorno de inversión. Implementación: 3 a 5 días hábiles.'),
                            ('algorithm', 'Agentes de IA y Embudos Automatizados', 'Asistentes autónomos omnicanal (WhatsApp, Email, SMS, Instagram, Web) conectados a CRM y Shopify.');
                            """
                        )
                finally:
                    await conn.execute("SELECT pg_advisory_unlock(101010);")
            print("[POSTGRESQL]: SaaS Enterprise schema verified (3-tier RBAC + Team Invites + Billing).")
            return
        except Exception as exc:
            print(f"[POSTGRESQL RETRY {attempt + 1}/8]: {exc}")
            await asyncio.sleep(1.5)
    raise RuntimeError("Could not connect to PostgreSQL database.")


async def close_db() -> None:
    global _pool
    if _pool:
        await _pool.close()
        _pool = None


async def register_tenant_and_owner(
    company_name: str,
    email: str,
    password: str,
    website: str = "",
    auth_provider: str = "local",
    plan_tier: str = "none",
    full_name: str = "",
    avatar_url: str = "",
    onboarding_completed: bool = False,
    subscription_status: str = "",
) -> tuple[str, int]:
    clean_email = email.strip().lower()
    tenant_id = _slugify(company_name)
    pwd_hash = hash_password(password)
    lead_key = secrets.token_hex(16)
    safe_plan = plan_tier if plan_tier in {"none", "trial", "starter", "growth", "agency"} else "none"
    if subscription_status:
        safe_sub_status = subscription_status[:30]
    else:
        safe_sub_status = "inactive" if safe_plan in {"none", "trial"} else "inactive"
    display_name = (full_name.strip() or clean_email.split("@")[0].title())[:80]
    safe_av = safe_avatar_src(avatar_url)

    async with _pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                INSERT INTO tenants (
                    tenant_id, company_name, website, webhook_lead_key,
                    plan_tier, subscription_status, onboarding_completed, email_signature
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8);
                """,
                tenant_id,
                company_name.strip()[:80],
                safe_http_url(website) or website.strip()[:120],
                lead_key,
                safe_plan,
                safe_sub_status,
                bool(onboarding_completed),
                f"Atentamente,\nEquipo {company_name.strip()[:60]}",
            )
            user_id = await conn.fetchval(
                """
                INSERT INTO users (
                    email, password_hash, tenant_id, role, auth_provider, full_name, avatar_url, is_active
                ) VALUES ($1, $2, $3, 'owner', $4, $5, $6, TRUE) RETURNING id;
                """,
                clean_email,
                pwd_hash,
                tenant_id,
                auth_provider,
                display_name,
                safe_av,
            )
    return tenant_id, int(user_id)


async def get_user_by_email(email: str) -> Optional[dict]:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, email, password_hash, tenant_id, role, auth_provider,
                   full_name, avatar_url, is_active, is_superadmin, session_version
            FROM users WHERE email = $1;
            """,
            email.strip().lower(),
        )
        return dict(row) if row else None


async def get_user_by_id(user_id: int) -> Optional[dict]:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, email, password_hash, tenant_id, role, auth_provider,
                   full_name, avatar_url, is_active, is_superadmin, session_version
            FROM users WHERE id = $1;
            """,
            user_id,
        )
        return dict(row) if row else None


async def update_user_password(user_id: int, new_password: str) -> None:
    pwd_hash = hash_password(new_password)
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE users SET password_hash = $2, session_version = session_version + 1 WHERE id = $1;",
            user_id,
            pwd_hash,
        )
        await conn.execute(
            "UPDATE user_sessions SET revoked_at = NOW() WHERE user_id = $1 AND revoked_at IS NULL;",
            user_id,
        )


async def bump_user_session_version(user_id: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE users SET session_version = session_version + 1 WHERE id = $1;",
            user_id,
        )
        await conn.execute(
            "UPDATE user_sessions SET revoked_at = NOW() WHERE user_id = $1 AND revoked_at IS NULL;",
            user_id,
        )


async def register_user_session(
    jti: str,
    user_id: int,
    tenant_id: str,
    ip_address: str = "",
    user_agent: str = "",
    ttl_sec: int = 604_800,
) -> None:
    clean_jti = (jti or "").strip()
    if not clean_jti or not _pool:
        return
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=max(60, int(ttl_sec)))
    async with _pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO user_sessions (jti, user_id, tenant_id, ip_address, user_agent, expires_at, revoked_at)
            VALUES ($1, $2, $3, $4, $5, $6, NULL)
            ON CONFLICT (jti) DO UPDATE
            SET ip_address = EXCLUDED.ip_address,
                user_agent = EXCLUDED.user_agent,
                expires_at = EXCLUDED.expires_at,
                revoked_at = NULL;
            """,
            clean_jti[:120],
            int(user_id),
            tenant_id,
            (ip_address or "")[:100],
            (user_agent or "")[:240],
            expires_at,
        )


async def revoke_user_session(
    jti: str,
    user_id: Optional[int] = None,
    tenant_id: str = "",
    ttl_sec: int = 604_800,
) -> None:
    clean_jti = (jti or "").strip()
    if not clean_jti or not _pool:
        return
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=max(60, int(ttl_sec)))
    async with _pool.acquire() as conn:
        if user_id is not None and tenant_id:
            await conn.execute(
                """
                INSERT INTO user_sessions (jti, user_id, tenant_id, expires_at, revoked_at)
                VALUES ($1, $2, $3, $4, NOW())
                ON CONFLICT (jti) DO UPDATE SET revoked_at = COALESCE(user_sessions.revoked_at, NOW());
                """,
                clean_jti[:120],
                int(user_id),
                tenant_id,
                expires_at,
            )
        else:
            await conn.execute(
                "UPDATE user_sessions SET revoked_at = COALESCE(revoked_at, NOW()) WHERE jti = $1;",
                clean_jti[:120],
            )


async def is_db_session_revoked(jti: str) -> bool:
    clean_jti = (jti or "").strip()
    if not clean_jti or not _pool:
        return False
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT revoked_at, expires_at FROM user_sessions WHERE jti = $1;",
            clean_jti[:120],
        )
        if not row:
            return False
        if row["revoked_at"] is not None:
            return True
        if row["expires_at"] and row["expires_at"] <= datetime.now(timezone.utc):
            return True
        return False


async def count_active_user_sessions(user_id: int) -> int:
    if not _pool:
        return 0
    async with _pool.acquire() as conn:
        val = await conn.fetchval(
            """
            SELECT COUNT(*) FROM user_sessions
            WHERE user_id = $1 AND revoked_at IS NULL AND expires_at > NOW();
            """,
            int(user_id),
        )
        return int(val or 0)


async def update_tenant_billing_and_region(
    tenant_id: str,
    default_currency: str,
    billing_currency: str,
    timezone: str,
    overage_mode: str,
    allowed_widget_origins: str,
) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE tenants SET
                default_currency = $2,
                billing_currency = $3,
                timezone = $4,
                overage_mode = $5,
                allowed_widget_origins = $6
            WHERE tenant_id = $1;
            """,
            tenant_id,
            default_currency[:3],
            billing_currency[:3],
            timezone.strip()[:60] or "America/Mexico_City",
            overage_mode[:20],
            allowed_widget_origins.strip()[:500],
        )       

async def update_user_profile(
    user_id: int, full_name: str, avatar_url: Optional[str] = None
) -> None:
    async with _pool.acquire() as conn:
        if avatar_url is not None:
            await conn.execute(
                "UPDATE users SET full_name = $2, avatar_url = $3 WHERE id = $1;",
                user_id,
                full_name.strip()[:80],
                safe_avatar_src(avatar_url),
            )
        else:
            await conn.execute(
                "UPDATE users SET full_name = $2 WHERE id = $1;",
                user_id,
                full_name.strip()[:80],
            )


async def update_company_logo(tenant_id: str, logo_url: str) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE tenants SET company_logo_url = $2 WHERE tenant_id = $1;",
            tenant_id,
            safe_avatar_src(logo_url),
        )


# --- Team & 3-Tier RBAC Management ---
async def list_tenant_users(tenant_id: str) -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, email, role, auth_provider, full_name, avatar_url, is_active,
                   to_char(created_at, 'DD/MM/YYYY') AS joined_at
            FROM users WHERE tenant_id = $1
            ORDER BY CASE role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 ELSE 2 END, id ASC;
            """,
            tenant_id,
        )
        return [dict(r) for r in rows]


async def count_active_owners(tenant_id: str) -> int:
    async with _pool.acquire() as conn:
        val = await conn.fetchval(
            "SELECT COUNT(*) FROM users WHERE tenant_id = $1 AND role = 'owner' AND is_active = TRUE;",
            tenant_id,
        )
        return int(val or 0)


async def create_team_user(
    tenant_id: str,
    email: str,
    full_name: str,
    role: str,
    password: str,
    auth_provider: str = "local",
    avatar_url: str = "",
) -> int:
    clean_email = email.strip().lower()
    safe_role = normalize_role(role)
    display_name = (full_name.strip() or clean_email.split("@")[0].title())[:80]
    pwd_hash = hash_password(password)
    async with _pool.acquire() as conn:
        uid = await conn.fetchval(
            """
            INSERT INTO users (
                email, password_hash, tenant_id, role, auth_provider, full_name, avatar_url, is_active
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, TRUE)
            RETURNING id;
            """,
            clean_email,
            pwd_hash,
            tenant_id,
            safe_role,
            auth_provider,
            display_name,
            safe_avatar_src(avatar_url),
        )
        return int(uid)


async def set_user_role(tenant_id: str, target_user_id: int, new_role: str) -> None:
    safe_role = normalize_role(new_role)
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE users SET role = $3 WHERE tenant_id = $1 AND id = $2;",
            tenant_id,
            target_user_id,
            safe_role,
        )


async def set_user_active(tenant_id: str, target_user_id: int, is_active: bool) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE users SET is_active = $3 WHERE tenant_id = $1 AND id = $2;",
            tenant_id,
            target_user_id,
            bool(is_active),
        )


async def delete_team_user(tenant_id: str, target_user_id: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM users WHERE tenant_id = $1 AND id = $2;",
            tenant_id,
            target_user_id,
        )


async def create_team_invite(
    tenant_id: str,
    email: str,
    full_name: str,
    role: str,
    invited_by_email: str,
    days_valid: int = 7,
) -> str:
    raw_token = secrets.token_urlsafe(32)
    tok_hash = hash_invite_token(raw_token)
    clean_email = email.strip().lower()
    safe_role = normalize_role(role)
    expires_at = datetime.now(timezone.utc) + timedelta(days=days_valid)
    async with _pool.acquire() as conn:
        await conn.execute(
            """
            DELETE FROM team_invites
            WHERE tenant_id = $1 AND email = $2 AND accepted_at IS NULL;
            """,
            tenant_id,
            clean_email,
        )
        await conn.execute(
            """
            INSERT INTO team_invites (
                tenant_id, email, full_name, role, token_hash, invited_by_email, expires_at
            ) VALUES ($1, $2, $3, $4, $5, $6, $7);
            """,
            tenant_id,
            clean_email,
            full_name.strip()[:80],
            safe_role,
            tok_hash,
            invited_by_email.strip().lower()[:120],
            expires_at,
        )
    return raw_token


async def get_valid_invite_by_token(raw_token: str) -> Optional[dict]:
    if not raw_token:
        return None
    tok_hash = hash_invite_token(raw_token)
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT i.*, t.company_name, t.company_logo_url
            FROM team_invites i
            JOIN tenants t ON t.tenant_id = i.tenant_id
            WHERE i.token_hash = $1
              AND i.accepted_at IS NULL
              AND i.expires_at > NOW();
            """,
            tok_hash,
        )
        return dict(row) if row else None


async def list_pending_invites(tenant_id: str) -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, email, full_name, role, invited_by_email,
                   to_char(expires_at, 'DD/MM/YYYY') AS expires_label
            FROM team_invites
            WHERE tenant_id = $1 AND accepted_at IS NULL AND expires_at > NOW()
            ORDER BY id DESC;
            """,
            tenant_id,
        )
        return [dict(r) for r in rows]


async def revoke_invite(tenant_id: str, invite_id: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM team_invites WHERE tenant_id = $1 AND id = $2 AND accepted_at IS NULL;",
            tenant_id,
            invite_id,
        )


async def accept_team_invite(
    raw_token: str,
    full_name: str,
    password: str,
    auth_provider: str = "local",
    avatar_url: str = "",
) -> Optional[tuple[str, int, str]]:
    tok_hash = hash_invite_token(raw_token)
    pwd_hash = hash_password(password)
    safe_av = safe_avatar_src(avatar_url)

    async with _pool.acquire() as conn:
        async with conn.transaction():
            inv = await conn.fetchrow(
                """
                UPDATE team_invites
                SET accepted_at = NOW()
                WHERE token_hash = $1 AND accepted_at IS NULL AND expires_at > NOW()
                RETURNING tenant_id, email, full_name, role;
                """,
                tok_hash,
            )
            if not inv:
                return None
            display_name = (full_name.strip() or inv["full_name"] or inv["email"].split("@")[0].title())[:80]
            uid = await conn.fetchval(
                """
                INSERT INTO users (
                    email, password_hash, tenant_id, role, auth_provider, full_name, avatar_url, is_active
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, TRUE)
                RETURNING id;
                """,
                inv["email"],
                pwd_hash,
                inv["tenant_id"],
                normalize_role(inv["role"]),
                auth_provider,
                display_name,
                safe_av,
            )
            return inv["tenant_id"], int(uid), inv["email"]


async def get_tenant_by_id(tenant_id: str) -> Optional[dict]:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM tenants WHERE tenant_id = $1;", tenant_id)
        if not row:
            return None
        data = dict(row)
        data["ads_access_token"] = decrypt_secret(data.get("encrypted_ads_token", ""))
        data["shopify_access_token"] = decrypt_secret(data.get("encrypted_shopify_token", ""))
        data["shopify_webhook_secret"] = decrypt_secret(data.get("encrypted_shopify_secret", ""))
        data["smtp_password"] = decrypt_secret(data.get("encrypted_smtp_pass", ""))
        data["twilio_auth_token"] = decrypt_secret(data.get("encrypted_twilio_token", ""))
        data["meta_app_secret"] = decrypt_secret(data.get("encrypted_meta_app_secret", ""))
        return data


async def update_tenant_subscription(
    tenant_id: str,
    plan_tier: str,
    stripe_customer_id: str,
    stripe_subscription_id: str,
    subscription_status: str,
) -> None:
    safe_plan = plan_tier if plan_tier in {"none", "trial", "starter", "growth", "agency"} else "none"
    safe_status = subscription_status[:30]
    async with _pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE tenants SET
                plan_tier = $2,
                stripe_customer_id = COALESCE(NULLIF($3, ''), stripe_customer_id),
                stripe_subscription_id = COALESCE(NULLIF($4, ''), stripe_subscription_id),
                subscription_status = $5,
                onboarding_completed = CASE WHEN $5 IN ('active', 'trialing') THEN TRUE ELSE onboarding_completed END
            WHERE tenant_id = $1;
            """,
            tenant_id,
            safe_plan,
            stripe_customer_id,
            stripe_subscription_id,
            safe_status,
        )


async def complete_tenant_onboarding(
    tenant_id: str,
    company_name: str,
    industry: str,
    country: str,
    currency: str,
    timezone_str: str,
    contact_phone: str,
    team_size: str,
    primary_goal: str,
    website: str = "",
) -> None:
    clean_company = company_name.strip()[:80]
    clean_curr = currency.strip().upper()[:3] or "MXN"
    clean_tz = timezone_str.strip()[:60] or "America/Mexico_City"
    clean_phone = contact_phone.strip()[:30]
    clean_web = safe_http_url(website) or website.strip()[:120]
    async with _pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE tenants SET
                company_name = $2,
                industry = $3,
                country = $4,
                default_currency = $5,
                billing_currency = $5,
                timezone = $6,
                contact_phone = $7,
                human_agent_phone = CASE WHEN human_agent_phone = '' THEN $7 ELSE human_agent_phone END,
                team_size = $8,
                primary_goal = $9,
                website = CASE WHEN $10 <> '' THEN $10 ELSE website END,
                email_signature = $11,
                onboarding_completed = TRUE
            WHERE tenant_id = $1;
            """,
            tenant_id,
            clean_company,
            industry.strip()[:60],
            country.strip().upper()[:10] or "MX",
            clean_curr,
            clean_tz,
            clean_phone,
            team_size.strip()[:30],
            primary_goal.strip()[:120],
            clean_web,
            f"Atentamente,\nEquipo {clean_company[:60]}",
        )


async def update_tenant_vip_setup(
    tenant_id: str,
    vip_setup_status: str,
    stripe_customer_id: str = "",
    notes: str = "",
    vip_setup_tier: str = "",
) -> None:
    safe_status = vip_setup_status if vip_setup_status in {"none", "requested", "paid", "completed"} else "none"
    safe_tier = vip_setup_tier.strip().lower() if vip_setup_tier.strip().lower() in {"none", "chico", "mediano", "enterprise"} else ""
    async with _pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE tenants SET
                vip_setup_status = $2,
                vip_setup_tier = COALESCE(NULLIF($5, ''), vip_setup_tier),
                stripe_customer_id = COALESCE(NULLIF($3, ''), stripe_customer_id),
                vip_setup_paid_at = CASE WHEN $2 IN ('paid', 'completed') AND vip_setup_paid_at IS NULL THEN NOW() ELSE vip_setup_paid_at END,
                vip_setup_notes = CASE WHEN $4 <> '' THEN $4 ELSE vip_setup_notes END
            WHERE tenant_id = $1;
            """,
            tenant_id,
            safe_status,
            stripe_customer_id,
            notes.strip()[:500],
            safe_tier,
        )


async def tenant_has_superadmin_owner(tenant_id: str) -> bool:
    if not _pool or not tenant_id:
        return False
    from app.config import SUPERADMIN_EMAILS

    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT email, is_superadmin FROM users WHERE tenant_id = $1 AND is_active = TRUE;",
            tenant_id,
        )
        for r in rows:
            if r["is_superadmin"] or (r["email"] or "").strip().lower() in SUPERADMIN_EMAILS:
                return True
    return False


async def count_tenant_seats(tenant_id: str) -> int:
    async with _pool.acquire() as conn:
        active_users = await conn.fetchval(
            "SELECT COUNT(*) FROM users WHERE tenant_id = $1 AND is_active = TRUE;",
            tenant_id,
        )
        pending_invites = await conn.fetchval(
            "SELECT COUNT(*) FROM team_invites WHERE tenant_id = $1 AND accepted_at IS NULL AND expires_at > NOW();",
            tenant_id,
        )
        return int(active_users or 0) + int(pending_invites or 0)


async def list_all_tenants_for_superadmin() -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT
                t.tenant_id,
                t.company_name,
                t.industry,
                t.country,
                t.contact_phone,
                t.plan_tier,
                t.subscription_status,
                t.billing_currency,
                t.onboarding_completed,
                t.vip_setup_status,
                t.vip_setup_tier,
                t.vip_setup_notes,
                t.monthly_quota_override,
                t.webhook_verify_token,
                (t.encrypted_meta_app_secret <> '') AS has_meta_app_secret,
                wa.id AS wa_agent_id,
                COALESCE(wa.agent_name, '') AS wa_agent_name,
                COALESCE(wa.channel_account_id, '') AS wa_phone_id,
                COALESCE(wa.waba_id, '') AS wa_waba_id,
                COALESCE(wa.encrypted_token <> '', FALSE) AS wa_has_token,
                COALESCE(wa.system_instructions, '') AS wa_instructions,
                to_char(t.created_at, 'DD/MM/YYYY') AS created_label,
                COALESCE((
                    SELECT u.email FROM users u
                    WHERE u.tenant_id = t.tenant_id
                    ORDER BY CASE u.role WHEN 'owner' THEN 0 ELSE 1 END, u.id ASC
                    LIMIT 1
                ), '—') AS owner_email,
                COALESCE((SELECT COUNT(*) FROM users u WHERE u.tenant_id = t.tenant_id AND u.is_active = TRUE), 0) AS seats_count,
                COALESCE((SELECT COUNT(*) FROM agents a WHERE a.tenant_id = t.tenant_id AND a.is_active = TRUE AND a.channel_account_id <> ''), 0) AS configured_channels,
                COALESCE((
                    SELECT COUNT(*) FROM messages m
                    WHERE m.tenant_id = t.tenant_id
                      AND (m.sender LIKE 'Asistente:%' OR m.sender LIKE '🤖%' OR m.sender LIKE '🚀%')
                      AND date_trunc('month', m.created_at) = date_trunc('month', NOW())
                ), 0) AS monthly_ai_used
            FROM tenants t
            LEFT JOIN LATERAL (
                SELECT a.id, a.agent_name, a.channel_account_id, a.waba_id, a.encrypted_token, a.system_instructions
                FROM agents a
                WHERE a.tenant_id = t.tenant_id AND a.channel = 'whatsapp'
                ORDER BY a.is_active DESC, a.id ASC
                LIMIT 1
            ) wa ON TRUE
            ORDER BY t.created_at DESC;
            """
        )
        return [dict(r) for r in rows]


async def superadmin_update_tenant(
    tenant_id: str,
    plan_tier: str,
    subscription_status: str,
    vip_setup_status: str,
    vip_setup_notes: str = "",
    monthly_quota_override: int | None = None,
    onboarding_completed: bool | None = None,
    vip_setup_tier: str = "none",
) -> None:
    safe_plan = plan_tier if plan_tier in {"none", "trial", "starter", "growth", "agency"} else "none"
    safe_sub = subscription_status if subscription_status in {"inactive", "active", "trialing", "past_due", "canceled", "unpaid"} else "inactive"
    safe_vip = vip_setup_status if vip_setup_status in {"none", "requested", "paid", "completed"} else "none"
    safe_vip_tier = vip_setup_tier if vip_setup_tier in {"none", "chico", "mediano", "enterprise"} else "none"
    quota_val = int(monthly_quota_override) if (monthly_quota_override and int(monthly_quota_override) > 0) else None

    async with _pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE tenants SET
                plan_tier = $2,
                subscription_status = $3,
                vip_setup_status = $4,
                vip_setup_tier = $8,
                vip_setup_paid_at = CASE WHEN $4 IN ('paid', 'completed') AND vip_setup_paid_at IS NULL THEN NOW() ELSE vip_setup_paid_at END,
                vip_setup_notes = $5,
                monthly_quota_override = $6,
                onboarding_completed = COALESCE($7, onboarding_completed)
            WHERE tenant_id = $1;
            """,
            tenant_id,
            safe_plan,
            safe_sub,
            safe_vip,
            vip_setup_notes.strip()[:500],
            quota_val,
            onboarding_completed,
            safe_vip_tier,
        )


async def save_security_audit_report(
    triggered_by: str,
    overall_status: str,
    critical_count: int,
    high_count: int,
    medium_count: int,
    findings: list[dict],
    metrics: dict,
) -> int:
    import json

    async with _pool.acquire() as conn:
        rid = await conn.fetchval(
            """
            INSERT INTO security_audit_reports (
                triggered_by, overall_status, critical_count, high_count, medium_count,
                findings_json, metrics_json
            ) VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7::jsonb)
            RETURNING id;
            """,
            triggered_by[:60],
            overall_status[:20],
            int(critical_count),
            int(high_count),
            int(medium_count),
            json.dumps(findings, ensure_ascii=False, default=str),
            json.dumps(metrics, ensure_ascii=False, default=str),
        )
        return int(rid)


async def list_security_audit_reports(limit: int = 10) -> list[dict]:
    import json

    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, triggered_by, overall_status, critical_count, high_count, medium_count,
                   findings_json, metrics_json,
                   to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI UTC') AS created_label
            FROM security_audit_reports
            ORDER BY id DESC
            LIMIT $1;
            """,
            max(1, min(limit, 50)),
        )
        out = []
        for r in rows:
            d = dict(r)
            if isinstance(d.get("findings_json"), str):
                d["findings_json"] = json.loads(d["findings_json"])
            if isinstance(d.get("metrics_json"), str):
                d["metrics_json"] = json.loads(d["metrics_json"])
            out.append(d)
        return out


async def list_recent_security_alerts(limit: int = 20) -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, tenant_id, actor_label, action, entity_type, ip_address,
                   to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI UTC') AS created_label
            FROM audit_logs
            WHERE action IN (
                'auth.login_failed', 'webhook.invalid_signature', 'webhook.invalid_google_key',
                'superadmin.tenant_updated', 'billing.subscription_activated', 'billing.vip_setup_paid'
            )
            ORDER BY id DESC
            LIMIT $1;
            """,
            max(1, min(limit, 100)),
        )
        return [dict(r) for r in rows]


async def update_subscription_status_by_sub_id(
    stripe_subscription_id: str, status: str
) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE tenants SET subscription_status = $2 WHERE stripe_subscription_id = $1;",
            stripe_subscription_id,
            status[:30],
        )


async def get_monthly_usage_count(tenant_id: str) -> int:
    async with _pool.acquire() as conn:
        val = await conn.fetchval(
            """
            SELECT COUNT(*) FROM messages
            WHERE tenant_id = $1
              AND (
                  sender LIKE 'Asistente:%'
                  OR sender LIKE 'Embudo Comercial%'
                  OR sender LIKE '🤖%'
                  OR sender LIKE '🚀%'
              )
              AND date_trunc('month', created_at) = date_trunc('month', NOW());
            """,
            tenant_id,
        )
        return int(val or 0)


async def update_tenant_email_branding(
    tenant_id: str,
    logo_url: str,
    banner_url: str,
    brand_color: str,
    cta_text: str,
    cta_url: str,
    signature: str,
) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE tenants SET
                email_logo_url = $2,
                email_banner_url = $3,
                email_brand_color = $4,
                email_cta_text = $5,
                email_cta_url = $6,
                email_signature = $7
            WHERE tenant_id = $1;
            """,
            tenant_id,
            safe_http_url(logo_url),
            safe_http_url(banner_url),
            safe_hex_color(brand_color),
            cta_text.strip()[:60],
            safe_http_url(cta_url),
            signature.strip()[:600],
        )


async def regenerate_webhook_lead_key(tenant_id: str) -> str:
    new_key = secrets.token_hex(16)
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE tenants SET webhook_lead_key = $2 WHERE tenant_id = $1;",
            tenant_id,
            new_key,
        )
    return new_key


async def set_webhook_lead_key(tenant_id: str, new_key: str) -> str:
    clean = (new_key or "").strip()[:120]
    if not clean:
        return await regenerate_webhook_lead_key(tenant_id)
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE tenants SET webhook_lead_key = $2 WHERE tenant_id = $1;",
            tenant_id,
            clean,
        )
    return clean


async def update_tenant_settings(
    tenant_id: str,
    company_name: str,
    website: str,
    call_slots: str,
    escalation_rules: str,
    human_agent_phone: str,
    meta_ad_account_id: str,
    meta_audience_id: str,
    new_ads_token: str,
    shopify_domain: str,
    new_shopify_token: str,
    new_shopify_secret: str,
    smtp_host: str,
    smtp_port: int,
    smtp_user: str,
    new_smtp_pass: str,
    twilio_account_sid: str = "",
    new_twilio_token: str = "",
    twilio_from_number: str = "",
) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE tenants SET
                company_name = $2, website = $3, call_slots = $4, escalation_rules = $5,
                human_agent_phone = $6, meta_ad_account_id = $7, meta_audience_id = $8,
                shopify_domain = $9, smtp_host = $10, smtp_port = $11, smtp_user = $12,
                twilio_account_sid = $13, twilio_from_number = $14
            WHERE tenant_id = $1;
            """,
            tenant_id,
            company_name.strip()[:80],
            safe_http_url(website) or website.strip()[:120],
            call_slots.strip()[:250],
            escalation_rules.strip()[:500],
            human_agent_phone.strip()[:25],
            meta_ad_account_id.strip()[:40],
            meta_audience_id.strip()[:40],
            (
                __import__("app.shopify_service", fromlist=["sanitize_shopify_domain"]).sanitize_shopify_domain(shopify_domain)
                if shopify_domain.strip()
                else ""
            ),
            smtp_host.strip()[:120],
            smtp_port,
            smtp_user.strip()[:120],
            twilio_account_sid.strip()[:64],
            twilio_from_number.strip()[:25],
        )
        if new_ads_token.strip():
            await conn.execute(
                "UPDATE tenants SET encrypted_ads_token = $2 WHERE tenant_id = $1;",
                tenant_id,
                encrypt_secret(new_ads_token.strip()),
            )
        if new_shopify_token.strip():
            await conn.execute(
                "UPDATE tenants SET encrypted_shopify_token = $2 WHERE tenant_id = $1;",
                tenant_id,
                encrypt_secret(new_shopify_token.strip()),
            )
        if new_shopify_secret.strip():
            await conn.execute(
                "UPDATE tenants SET encrypted_shopify_secret = $2 WHERE tenant_id = $1;",
                tenant_id,
                encrypt_secret(new_shopify_secret.strip()),
            )
        if new_smtp_pass.strip():
            await conn.execute(
                "UPDATE tenants SET encrypted_smtp_pass = $2 WHERE tenant_id = $1;",
                tenant_id,
                encrypt_secret(new_smtp_pass.strip()),
            )
        if new_twilio_token.strip():
            await conn.execute(
                "UPDATE tenants SET encrypted_twilio_token = $2 WHERE tenant_id = $1;",
                tenant_id,
                encrypt_secret(new_twilio_token.strip()),
            )


async def list_tenant_agents(tenant_id: str) -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM agents WHERE tenant_id = $1 ORDER BY id ASC;", tenant_id
        )
        result = []
        for r in rows:
            d = dict(r)
            d["access_token"] = decrypt_secret(d.get("encrypted_token", ""))
            result.append(d)
        return result


async def get_agent_by_id(tenant_id: str, agent_id: int) -> Optional[dict]:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM agents WHERE tenant_id = $1 AND id = $2;", tenant_id, agent_id
        )
        if not row:
            return None
        d = dict(row)
        d["access_token"] = decrypt_secret(d.get("encrypted_token", ""))
        return d


async def resolve_agent_for_webhook(
    channel: str,
    channel_account_id: Optional[str],
    expected_tenant_id: Optional[str] = None,
) -> Optional[dict]:
    clean_acct = str(channel_account_id or "").strip()
    clean_expected = str(expected_tenant_id or "").strip()
    async with _pool.acquire() as conn:
        row = None
        if clean_expected:
            # Per-tenant webhook (/webhook/{tenant_id}): strictly require explicit channel_account_id
            # owned by expected_tenant_id; never cross tenant boundaries or fall back to default.
            if not clean_acct:
                return None
            row = await conn.fetchrow(
                """
                SELECT * FROM agents
                WHERE tenant_id = $1 AND channel = $2 AND channel_account_id = $3 AND is_active = TRUE
                LIMIT 1;
                """,
                clean_expected,
                channel,
                clean_acct,
            )
            if not row:
                return None
        elif clean_acct:
            row = await conn.fetchrow(
                """
                SELECT * FROM agents
                WHERE channel = $1 AND channel_account_id = $2 AND is_active = TRUE
                LIMIT 1;
                """,
                channel,
                clean_acct,
            )
            # Strict multi-tenant isolation: an explicit unknown Page ID / IG ID / Phone ID
            # must never fall back to another tenant's agent.
            if not row:
                return None
        else:
            row = await conn.fetchrow(
                """
                SELECT * FROM agents
                WHERE tenant_id = 'algorithm' AND channel = $1 AND is_active = TRUE
                ORDER BY id ASC LIMIT 1;
                """,
                channel,
            )
        if not row:
            return None
        d = dict(row)
        d["access_token"] = decrypt_secret(d.get("encrypted_token", ""))
        return d


async def update_tenant_meta_webhook_creds(
    tenant_id: str,
    meta_app_secret: str = "",
    webhook_verify_token: str = "",
    rotate_verify_token: bool = False,
) -> dict:
    """Stores per-tenant encrypted Meta App Secret and Webhook Verify Token for BYO Meta App webhooks."""
    clean_secret = (meta_app_secret or "").strip()
    clean_verify = (webhook_verify_token or "").strip()[:120]
    async with _pool.acquire() as conn:
        cur = await conn.fetchrow(
            "SELECT encrypted_meta_app_secret, webhook_verify_token FROM tenants WHERE tenant_id = $1;",
            tenant_id,
        )
        if not cur:
            return {"webhook_verify_token": "", "has_meta_app_secret": False}
        new_enc_secret = encrypt_secret(clean_secret) if clean_secret else (cur["encrypted_meta_app_secret"] or "")
        if rotate_verify_token:
            new_verify = "alg_wh_" + secrets.token_urlsafe(24)
        elif clean_verify:
            new_verify = clean_verify
        elif (cur["webhook_verify_token"] or "").strip():
            new_verify = cur["webhook_verify_token"]
        elif new_enc_secret:
            new_verify = "alg_wh_" + secrets.token_urlsafe(24)
        else:
            new_verify = ""

        await conn.execute(
            """
            UPDATE tenants
            SET encrypted_meta_app_secret = $2,
                webhook_verify_token = $3
            WHERE tenant_id = $1;
            """,
            tenant_id,
            new_enc_secret,
            new_verify,
        )
        return {
            "webhook_verify_token": new_verify,
            "has_meta_app_secret": bool(new_enc_secret),
        }


async def upsert_tenant_whatsapp_agent(
    tenant_id: str,
    agent_name: str,
    channel_account_id: str,
    waba_id: str,
    access_token: str,
    system_instructions: str,
) -> tuple[int, str]:
    """Creates or updates the primary WhatsApp Business agent for a tenant (preserves token if blank)."""
    clean_name = (agent_name or "").strip()[:80] or "Asistente WhatsApp"
    clean_phone = (channel_account_id or "").strip()[:60]
    clean_waba = (waba_id or "").strip()[:60]
    clean_tok = (access_token or "").strip()
    clean_instr = (system_instructions or "").strip()[:2000] or (
        "Atiende con amabilidad, responde dudas con la base de conocimiento y califica prospectos."
    )
    async with _pool.acquire() as conn:
        existing = await conn.fetchrow(
            """
            SELECT id FROM agents
            WHERE tenant_id = $1 AND channel = 'whatsapp'
            ORDER BY is_active DESC, id ASC
            LIMIT 1;
            """,
            tenant_id,
        )
        if existing:
            aid = int(existing["id"])
            if clean_tok:
                await conn.execute(
                    """
                    UPDATE agents
                    SET agent_name = $3,
                        channel_account_id = $4,
                        waba_id = $5,
                        encrypted_token = $6,
                        system_instructions = $7,
                        is_active = TRUE
                    WHERE tenant_id = $1 AND id = $2;
                    """,
                    tenant_id,
                    aid,
                    clean_name,
                    clean_phone,
                    clean_waba,
                    encrypt_secret(clean_tok),
                    clean_instr,
                )
            else:
                await conn.execute(
                    """
                    UPDATE agents
                    SET agent_name = $3,
                        channel_account_id = $4,
                        waba_id = $5,
                        system_instructions = $6,
                        is_active = TRUE
                    WHERE tenant_id = $1 AND id = $2;
                    """,
                    tenant_id,
                    aid,
                    clean_name,
                    clean_phone,
                    clean_waba,
                    clean_instr,
                )
            return aid, "updated"
        new_id = await conn.fetchval(
            """
            INSERT INTO agents (
                tenant_id, agent_name, channel, channel_account_id, waba_id,
                encrypted_token, system_instructions, is_active
            ) VALUES ($1, $2, 'whatsapp', $3, $4, $5, $6, TRUE)
            RETURNING id;
            """,
            tenant_id,
            clean_name,
            clean_phone,
            clean_waba,
            encrypt_secret(clean_tok),
            clean_instr,
        )
        return int(new_id), "created"


async def get_default_web_agent(tenant_id: str) -> Optional[dict]:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT * FROM agents
            WHERE tenant_id = $1 AND is_active = TRUE
            ORDER BY CASE WHEN channel = 'web_widget' THEN 0 ELSE 1 END, id ASC
            LIMIT 1;
            """,
            tenant_id,
        )
        if not row:
            return None
        d = dict(row)
        d["access_token"] = decrypt_secret(d.get("encrypted_token", ""))
        return d


async def create_agent(
    tenant_id: str,
    agent_name: str,
    channel: str,
    channel_account_id: str,
    access_token: str,
    system_instructions: str,
    waba_id: str = "",
) -> None:
    enc_tok = encrypt_secret(access_token)
    clean_waba = str(waba_id or "").strip()[:60]
    async with _pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agents (
                tenant_id, agent_name, channel, channel_account_id, waba_id, encrypted_token, system_instructions
            ) VALUES ($1, $2, $3, $4, $5, $6, $7);
            """,
            tenant_id,
            agent_name.strip()[:80],
            channel.strip()[:30],
            channel_account_id.strip()[:60],
            clean_waba,
            enc_tok,
            system_instructions.strip()[:2000],
        )


async def update_agent(
    tenant_id: str,
    agent_id: int,
    agent_name: str,
    channel_account_id: str,
    system_instructions: str,
    access_token: str = "",
    waba_id: Optional[str] = None,
) -> bool:
    clean_name = agent_name.strip()[:80]
    clean_acct = channel_account_id.strip()[:60]
    clean_instr = system_instructions.strip()[:2000]
    clean_token = (access_token or "").strip()
    update_waba = waba_id is not None
    clean_waba = str(waba_id or "").strip()[:60] if update_waba else ""

    async with _pool.acquire() as conn:
        if clean_token and update_waba:
            enc_tok = encrypt_secret(clean_token)
            res = await conn.execute(
                """
                UPDATE agents
                SET agent_name = $3,
                    channel_account_id = $4,
                    system_instructions = $5,
                    encrypted_token = $6,
                    waba_id = $7
                WHERE tenant_id = $1 AND id = $2;
                """,
                tenant_id,
                agent_id,
                clean_name,
                clean_acct,
                clean_instr,
                enc_tok,
                clean_waba,
            )
        elif clean_token:
            enc_tok = encrypt_secret(clean_token)
            res = await conn.execute(
                """
                UPDATE agents
                SET agent_name = $3,
                    channel_account_id = $4,
                    system_instructions = $5,
                    encrypted_token = $6
                WHERE tenant_id = $1 AND id = $2;
                """,
                tenant_id,
                agent_id,
                clean_name,
                clean_acct,
                clean_instr,
                enc_tok,
            )
        elif update_waba:
            res = await conn.execute(
                """
                UPDATE agents
                SET agent_name = $3,
                    channel_account_id = $4,
                    system_instructions = $5,
                    waba_id = $6
                WHERE tenant_id = $1 AND id = $2;
                """,
                tenant_id,
                agent_id,
                clean_name,
                clean_acct,
                clean_instr,
                clean_waba,
            )
        else:
            res = await conn.execute(
                """
                UPDATE agents
                SET agent_name = $3,
                    channel_account_id = $4,
                    system_instructions = $5
                WHERE tenant_id = $1 AND id = $2;
                """,
                tenant_id,
                agent_id,
                clean_name,
                clean_acct,
                clean_instr,
            )
    return str(res).endswith(" 1")


async def toggle_agent_status(tenant_id: str, agent_id: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE agents SET is_active = NOT is_active WHERE tenant_id = $1 AND id = $2;",
            tenant_id,
            agent_id,
        )


async def delete_agent(tenant_id: str, agent_id: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM agents WHERE tenant_id = $1 AND id = $2;", tenant_id, agent_id
        )


# --- Funnels CRUD & Execution ---
async def list_funnels(tenant_id: str) -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM funnels WHERE tenant_id = $1 ORDER BY id DESC;", tenant_id
        )
        return [dict(r) for r in rows]


async def create_funnel(
    tenant_id: str,
    funnel_name: str,
    trigger_event: str,
    step1_wa_prompt: str,
    step2_delay_mins: int,
    step2_email_subject: str,
    step2_email_prompt: str,
    step3_delay_mins: int,
    step3_wa_prompt: str,
    step3_send_sms: bool,
    step3_sms_prompt: str,
    sync_meta_retargeting: bool,
) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO funnels (
                tenant_id, funnel_name, trigger_event, step1_wa_prompt,
                step2_delay_mins, step2_email_subject, step2_email_prompt,
                step3_delay_mins, step3_wa_prompt, step3_send_sms, step3_sms_prompt,
                sync_meta_retargeting
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12);
            """,
            tenant_id,
            funnel_name.strip()[:100],
            trigger_event.strip()[:40],
            step1_wa_prompt.strip()[:1500],
            max(1, step2_delay_mins),
            step2_email_subject.strip()[:150],
            step2_email_prompt.strip()[:1500],
            max(1, step3_delay_mins),
            step3_wa_prompt.strip()[:1500],
            step3_send_sms,
            step3_sms_prompt.strip()[:300],
            sync_meta_retargeting,
        )


async def toggle_funnel(tenant_id: str, funnel_id: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE funnels SET is_active = NOT is_active WHERE tenant_id = $1 AND id = $2;",
            tenant_id,
            funnel_id,
        )


async def enqueue_funnel_runs_for_trigger(
    tenant_id: str,
    trigger_event: str,
    prospect_name: str,
    prospect_phone: str,
    prospect_email: str,
    context_data: str,
) -> list[int]:
    run_ids = []
    async with _pool.acquire() as conn:
        funnels = await conn.fetch(
            """
            SELECT id FROM funnels
            WHERE tenant_id = $1 AND trigger_event = $2 AND is_active = TRUE;
            """,
            tenant_id,
            trigger_event,
        )
        for f in funnels:
            rid = await conn.fetchval(
                """
                INSERT INTO funnel_runs (
                    tenant_id, funnel_id, prospect_name, prospect_phone, prospect_email,
                    context_data, current_step, status, next_run_at
                ) VALUES ($1, $2, $3, $4, $5, $6, 1, 'active', NOW())
                RETURNING id;
                """,
                tenant_id,
                f["id"],
                prospect_name[:80],
                prospect_phone[:30],
                prospect_email[:120],
                context_data[:1000],
            )
            run_ids.append(int(rid))
    return run_ids


async def fetch_due_funnel_runs(limit: int = 10) -> list[dict]:
    if not _pool:
        return []
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT r.*, f.funnel_name, f.step1_wa_prompt, f.step2_delay_mins,
                   f.step2_email_subject, f.step2_email_prompt,
                   f.step3_delay_mins, f.step3_wa_prompt,
                   f.step3_send_sms, f.step3_sms_prompt, f.sync_meta_retargeting
            FROM funnel_runs r
            JOIN funnels f ON f.id = r.funnel_id
            WHERE r.status = 'active' AND r.next_run_at <= NOW()
            ORDER BY r.next_run_at ASC LIMIT $1;
            """,
            limit,
        )
        return [dict(r) for r in rows]


async def advance_funnel_run(
    run_id: int, next_step: int, delay_mins: int, log_msg: str, completed: bool = False
) -> None:
    next_time = datetime.now(timezone.utc) + timedelta(minutes=delay_mins)
    status = "completed" if completed else "active"
    async with _pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE funnel_runs
            SET current_step = $2, status = $3, next_run_at = $4, last_log = $5
            WHERE id = $1;
            """,
            run_id,
            next_step,
            status,
            next_time,
            log_msg[:500],
        )


async def pause_active_funnel_runs_for_contact(
    tenant_id: str, contact_identifier: str, reason: str
) -> int:
    """Pausa embudos activos para un prospecto cuando responde o un humano toma el control."""
    clean_contact = (contact_identifier or "").strip()
    if not clean_contact or not _pool:
        return 0
    digits = "".join(ch for ch in clean_contact if ch.isdigit())
    async with _pool.acquire() as conn:
        res = await conn.execute(
            """
            UPDATE funnel_runs
            SET status = 'paused', last_log = $3
            WHERE tenant_id = $1
              AND status = 'active'
              AND (
                  prospect_phone = $2
                  OR prospect_email = $2
                  OR ($4 <> '' AND regexp_replace(prospect_phone, '[^0-9]', '', 'g') = $4)
              );
            """,
            tenant_id,
            clean_contact,
            reason.strip()[:500],
            digits,
        )
    try:
        return int(str(res).split()[-1])
    except Exception:
        return 0


async def list_recent_funnel_runs(tenant_id: str) -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT r.*, f.funnel_name, to_char(r.created_at, 'YYYY-MM-DD HH24:MI') AS started_at
            FROM funnel_runs r
            JOIN funnels f ON f.id = r.funnel_id
            WHERE r.tenant_id = $1
            ORDER BY r.id DESC LIMIT 20;
            """,
            tenant_id,
        )
        return [dict(r) for r in rows]


# --- Knowledge, Messages & Leads ---
async def add_knowledge_doc(tenant_id: str, title: str, content: str) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO knowledge_docs (tenant_id, title, content) VALUES ($1, $2, $3);",
            tenant_id,
            title.strip()[:120],
            content.strip()[:4000],
        )


async def update_knowledge_doc(
    tenant_id: str, doc_id: int, title: str, content: str
) -> Optional[dict]:
    clean_title = (title or "").strip()[:120]
    clean_content = (content or "").strip()[:4000]
    if not clean_title or not clean_content:
        return None
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            UPDATE knowledge_docs
            SET title = $3, content = $4
            WHERE tenant_id = $1 AND id = $2
            RETURNING id, title, content;
            """,
            tenant_id,
            int(doc_id),
            clean_title,
            clean_content,
        )
        return dict(row) if row else None


async def delete_knowledge_doc(tenant_id: str, doc_id: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM knowledge_docs WHERE tenant_id = $1 AND id = $2;",
            tenant_id,
            doc_id,
        )


async def get_knowledge_docs(tenant_id: str) -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, title, content FROM knowledge_docs WHERE tenant_id = $1 ORDER BY id DESC LIMIT 30;",
            tenant_id,
        )
        return [dict(r) for r in rows]


async def save_message(
    tenant_id: str,
    channel: str,
    user_phone: str,
    customer_name: str,
    sender: str,
    content: str,
    intent: Optional[str] = None,
) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO conversations (tenant_id, channel, user_phone, customer_name, updated_at)
            VALUES ($1, $2, $3, $4, NOW())
            ON CONFLICT (tenant_id, channel, user_phone)
            DO UPDATE SET
                customer_name = CASE
                    WHEN EXCLUDED.customer_name IN ('', 'Usuario')
                         AND conversations.customer_name NOT IN ('', 'Usuario')
                    THEN conversations.customer_name
                    ELSE EXCLUDED.customer_name
                END,
                updated_at = NOW();
            """,
            tenant_id,
            channel,
            user_phone,
            customer_name,
        )
        await conn.execute(
            """
            INSERT INTO messages (tenant_id, channel, user_phone, sender, content, intent)
            VALUES ($1, $2, $3, $4, $5, $6);
            """,
            tenant_id,
            channel,
            user_phone,
            sender,
            content,
            intent,
        )


async def get_recent_context(tenant_id: str, channel: str, user_phone: str, limit: int = 8) -> str:
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT sender, content FROM messages
            WHERE tenant_id = $1 AND channel = $2 AND user_phone = $3
            ORDER BY id DESC LIMIT $4;
            """,
            tenant_id,
            channel,
            user_phone,
            limit,
        )
    return "\n".join(f"{r['sender']}: {r['content']}" for r in reversed(rows))


async def set_db_conversation_paused(
    tenant_id: str, channel: str, user_phone: str, paused: bool
) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO conversations (tenant_id, channel, user_phone, customer_name, ai_paused, updated_at)
            VALUES ($1, $2, $3, 'Usuario', $4, NOW())
            ON CONFLICT (tenant_id, channel, user_phone)
            DO UPDATE SET ai_paused = EXCLUDED.ai_paused, updated_at = NOW();
            """,
            tenant_id,
            channel,
            user_phone,
            paused,
        )


async def is_db_conversation_paused(tenant_id: str, channel: str, user_phone: str) -> bool:
    async with _pool.acquire() as conn:
        val = await conn.fetchval(
            """
            SELECT ai_paused FROM conversations
            WHERE tenant_id = $1 AND channel = $2 AND user_phone = $3;
            """,
            tenant_id,
            channel,
            user_phone,
        )
        return bool(val)


async def find_existing_conversation_phone(
    tenant_id: str, channel: str, raw_phone: str
) -> str:
    """Matches an existing WhatsApp thread even across Mexico 521/52 or '+' formatting variants."""
    clean = str(raw_phone or "").strip()
    if not clean or not _pool:
        return clean
    digits = "".join(ch for ch in clean if ch.isdigit())
    candidates = [clean]
    if digits and digits not in candidates:
        candidates.append(digits)
    if digits and f"+{digits}" not in candidates:
        candidates.append(f"+{digits}")
    if digits.startswith("521") and len(digits) == 13:
        alt = "52" + digits[3:]
        candidates.extend([alt, f"+{alt}"])
    elif digits.startswith("52") and len(digits) == 12:
        alt = "521" + digits[2:]
        candidates.extend([alt, f"+{alt}"])

    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT user_phone FROM conversations
            WHERE tenant_id = $1 AND channel = $2 AND user_phone = ANY($3::text[])
            ORDER BY updated_at DESC
            LIMIT 1;
            """,
            tenant_id,
            channel,
            candidates,
        )
        return str(row["user_phone"]) if row else clean


LEAD_STATUSES = (
    "Nuevo",
    "Calificado",
    "En Seguimiento",
    "Propuesta Enviada",
    "Ganado",
    "Perdido",
)


def _normalize_lead_status(raw_status: str | None) -> str:
    clean = (raw_status or "").strip()
    for st in LEAD_STATUSES:
        if st.lower() == clean.lower():
            return st
    return "Nuevo"


async def save_lead(
    tenant_id: str,
    channel: str,
    user_phone: str,
    client_name: str,
    service_needed: str,
    project_goal: str,
    status: str = "Nuevo",
    utm_source: str = "",
    utm_medium: str = "",
    utm_campaign: str = "",
    gclid: str = "",
    external_lead_id: str = "",
) -> int:
    clean_status = _normalize_lead_status(status)
    async with _pool.acquire() as conn:
        lid = await conn.fetchval(
            """
            INSERT INTO qualified_leads (
                tenant_id, channel, user_phone, client_name, service_needed, project_goal, status,
                utm_source, utm_medium, utm_campaign, gclid, external_lead_id
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
            RETURNING id;
            """,
            tenant_id,
            channel,
            user_phone,
            client_name,
            service_needed,
            project_goal,
            clean_status,
            (utm_source or "").strip()[:120],
            (utm_medium or "").strip()[:120],
            (utm_campaign or "").strip()[:160],
            (gclid or "").strip()[:160],
            (external_lead_id or "").strip()[:120],
        )
        return int(lid)


async def upsert_web_attribution_lead(
    tenant_id: str,
    visitor_id: str,
    visitor_name: str,
    text_preview: str,
    utm_source: str = "",
    utm_medium: str = "",
    utm_campaign: str = "",
    gclid: str = "",
) -> int:
    clean_src = (utm_source or "").strip()[:120]
    clean_med = (utm_medium or "").strip()[:120]
    clean_cmp = (utm_campaign or "").strip()[:160]
    clean_gcl = (gclid or "").strip()[:160]
    async with _pool.acquire() as conn:
        existing_id = await conn.fetchval(
            """
            SELECT id FROM qualified_leads
            WHERE tenant_id = $1 AND user_phone = $2
            ORDER BY id DESC LIMIT 1;
            """,
            tenant_id,
            visitor_id,
        )
        if existing_id:
            await conn.execute(
                """
                UPDATE qualified_leads
                SET utm_source = CASE WHEN utm_source = '' THEN $3 ELSE utm_source END,
                    utm_medium = CASE WHEN utm_medium = '' THEN $4 ELSE utm_medium END,
                    utm_campaign = CASE WHEN utm_campaign = '' THEN $5 ELSE utm_campaign END,
                    gclid = CASE WHEN gclid = '' THEN $6 ELSE gclid END,
                    updated_at = NOW()
                WHERE tenant_id = $1 AND id = $2;
                """,
                tenant_id,
                int(existing_id),
                clean_src,
                clean_med,
                clean_cmp,
                clean_gcl,
            )
            return int(existing_id)
        service_lbl = (
            f"Chat Web · {clean_cmp}"
            if clean_cmp
            else (f"Chat Web · {clean_src}" if clean_src else "Chat Web (Google Ads)")
        )
        lid = await conn.fetchval(
            """
            INSERT INTO qualified_leads (
                tenant_id, channel, user_phone, client_name, service_needed, project_goal, status,
                utm_source, utm_medium, utm_campaign, gclid
            ) VALUES ($1, 'web_widget', $2, $3, $4, $5, 'Nuevo', $6, $7, $8, $9)
            RETURNING id;
            """,
            tenant_id,
            visitor_id[:40],
            (visitor_name or "Visitante Web")[:80],
            service_lbl[:120],
            text_preview[:400],
            clean_src,
            clean_med,
            clean_cmp,
            clean_gcl,
        )
        return int(lid)


def _compute_lead_handler(
    conv_row: Optional[dict],
    msgs: list[dict],
    agents_by_ch: dict[str, str],
    default_agent_name: str,
    assigned_user_name: str,
    lead_channel: str,
) -> dict:
    """Determina en tiempo real si el lead está atendido por IA, Humano o Escalado esperando humano."""
    conv_ch = (conv_row or {}).get("channel") or lead_channel or "whatsapp"
    ai_paused = bool((conv_row or {}).get("ai_paused", False))

    if ai_paused:
        human_name = ""
        for m in reversed(msgs):
            sender = str(m.get("sender") or "")
            content = str(m.get("content") or "")
            if sender.startswith("🎧"):
                human_name = sender.replace("🎧", "").strip()
                break
            if sender.startswith("Asesor:"):
                human_name = sender.split(":", 1)[1].strip()
                break
            if sender in {"⚙️ Sistema", "Sistema"} and content.startswith("Control humano tomado por "):
                human_name = content.replace("Control humano tomado por ", "").rstrip(".").strip()
                break
            if sender.startswith("🤖") or sender.startswith("Asistente:"):
                break

        if human_name:
            return {
                "handler_mode": "human",
                "handler_badge": "Atendido por Humano",
                "handler_name": human_name,
                "ai_paused": True,
                "conv_channel": conv_ch,
            }
        return {
            "handler_mode": "escalated",
            "handler_badge": "Escalado / Esperando humano",
            "handler_name": assigned_user_name or "Pendiente de asesor",
            "ai_paused": True,
            "conv_channel": conv_ch,
        }

    ai_name = agents_by_ch.get(conv_ch) or agents_by_ch.get("whatsapp") or default_agent_name or "Asistente"
    return {
        "handler_mode": "ai",
        "handler_badge": "Atendido por IA",
        "handler_name": ai_name,
        "ai_paused": False,
        "conv_channel": conv_ch,
    }


async def _find_lead_funnel(conn, tenant_id: str, user_phone: str) -> Optional[dict]:
    clean = (user_phone or "").strip()
    if not clean:
        return None
    digits = "".join(ch for ch in clean if ch.isdigit())
    row = await conn.fetchrow(
        """
        SELECT r.id, r.funnel_id, r.current_step, r.status, r.last_log,
               to_char(r.next_run_at, 'YYYY-MM-DD HH24:MI') AS next_run_at,
               f.funnel_name
        FROM funnel_runs r
        JOIN funnels f ON f.id = r.funnel_id
        WHERE r.tenant_id = $1
          AND (
              r.prospect_phone = $2
              OR r.prospect_email = $2
              OR ($3 <> '' AND regexp_replace(r.prospect_phone, '[^0-9]', '', 'g') = $3)
          )
        ORDER BY r.id DESC
        LIMIT 1;
        """,
        tenant_id,
        clean,
        digits,
    )
    return dict(row) if row else None


async def get_lead_detail(tenant_id: str, lead_id: int) -> Optional[dict]:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, tenant_id, channel, user_phone, client_name, service_needed, project_goal,
                   status, notes, assigned_user_id, assigned_user_name,
                   utm_source, utm_medium, utm_campaign, gclid, external_lead_id,
                   to_char(created_at, 'YYYY-MM-DD HH24:MI') AS created_at,
                   to_char(updated_at, 'YYYY-MM-DD HH24:MI') AS updated_at
            FROM qualified_leads
            WHERE tenant_id = $1 AND id = $2;
            """,
            tenant_id,
            lead_id,
        )
        if not row:
            return None
        lead = dict(row)

        # Conversación asociada (mismo canal o fallback al último canal de ese contacto)
        conv = await conn.fetchrow(
            """
            SELECT channel, user_phone, customer_name, ai_paused
            FROM conversations
            WHERE tenant_id = $1 AND user_phone = $2
            ORDER BY CASE WHEN channel = $3 THEN 0 ELSE 1 END, updated_at DESC
            LIMIT 1;
            """,
            tenant_id,
            lead["user_phone"],
            lead["channel"],
        )
        conv_dict = dict(conv) if conv else None
        msgs: list[dict] = []
        if conv_dict:
            mrows = await conn.fetch(
                """
                SELECT sender, content, to_char(created_at, 'HH24:MI') AS time
                FROM messages
                WHERE tenant_id = $1 AND channel = $2 AND user_phone = $3
                ORDER BY id DESC LIMIT 15;
                """,
                tenant_id,
                conv_dict["channel"],
                conv_dict["user_phone"],
            )
            msgs = [dict(m) for m in reversed(mrows)]

        agent_rows = await conn.fetch(
            "SELECT channel, agent_name FROM agents WHERE tenant_id = $1 AND is_active = TRUE ORDER BY id ASC;",
            tenant_id,
        )
        agents_by_ch: dict[str, str] = {}
        default_agent_name = "Agente IA"
        for ar in agent_rows:
            if default_agent_name == "Agente IA":
                default_agent_name = ar["agent_name"]
            agents_by_ch.setdefault(ar["channel"], ar["agent_name"])

        handler = _compute_lead_handler(
            conv_dict,
            msgs,
            agents_by_ch,
            default_agent_name,
            lead.get("assigned_user_name") or "",
            lead["channel"],
        )
        funnel = await _find_lead_funnel(conn, tenant_id, lead["user_phone"])

        lead.update(handler)
        lead["has_conversation"] = conv_dict is not None
        lead["conv_user_phone"] = conv_dict["user_phone"] if conv_dict else lead["user_phone"]
        lead["funnel"] = funnel
        return lead


async def update_lead_crm(
    tenant_id: str,
    lead_id: int,
    status: str,
    notes: Optional[str] = None,
    assigned_user_id: Optional[int] = None,
    update_assignee: bool = True,
) -> Optional[dict]:
    clean_status = _normalize_lead_status(status)

    async with _pool.acquire() as conn:
        existing = await conn.fetchrow(
            "SELECT notes, assigned_user_id, assigned_user_name FROM qualified_leads WHERE tenant_id = $1 AND id = $2;",
            tenant_id,
            lead_id,
        )
        if not existing:
            return None

        final_notes = (notes or "").strip()[:2000] if notes is not None else existing["notes"]
        resolved_uid: Optional[int] = existing["assigned_user_id"]
        resolved_uname: str = existing["assigned_user_name"] or ""

        if update_assignee:
            resolved_uid = None
            resolved_uname = ""
            if assigned_user_id is not None:
                urow = await conn.fetchrow(
                    "SELECT id, full_name, email FROM users WHERE tenant_id = $1 AND id = $2 AND is_active = TRUE;",
                    tenant_id,
                    int(assigned_user_id),
                )
                if urow:
                    resolved_uid = int(urow["id"])
                    resolved_uname = (urow["full_name"] or urow["email"].split("@")[0].title())[:80]

        res = await conn.execute(
            """
            UPDATE qualified_leads
            SET status = $3,
                notes = $4,
                assigned_user_id = $5,
                assigned_user_name = $6,
                updated_at = NOW()
            WHERE tenant_id = $1 AND id = $2;
            """,
            tenant_id,
            lead_id,
            clean_status,
            final_notes,
            resolved_uid,
            resolved_uname,
        )
        if not str(res).endswith(" 1"):
            return None

    return await get_lead_detail(tenant_id, lead_id)


async def create_manual_lead(
    tenant_id: str,
    client_name: str,
    user_phone: str,
    channel: str,
    service_needed: str,
    project_goal: str = "",
    status: str = "Nuevo",
    notes: str = "",
    assigned_user_id: Optional[int] = None,
) -> dict:
    clean_status = _normalize_lead_status(status)
    clean_ch = (channel or "whatsapp").strip().lower()[:30] or "whatsapp"
    resolved_uid: Optional[int] = None
    resolved_uname = ""

    async with _pool.acquire() as conn:
        if assigned_user_id is not None:
            urow = await conn.fetchrow(
                "SELECT id, full_name, email FROM users WHERE tenant_id = $1 AND id = $2 AND is_active = TRUE;",
                tenant_id,
                int(assigned_user_id),
            )
            if urow:
                resolved_uid = int(urow["id"])
                resolved_uname = (urow["full_name"] or urow["email"].split("@")[0].title())[:80]

        lid = await conn.fetchval(
            """
            INSERT INTO qualified_leads (
                tenant_id, channel, user_phone, client_name, service_needed,
                project_goal, status, notes, assigned_user_id, assigned_user_name
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
            RETURNING id;
            """,
            tenant_id,
            clean_ch,
            (user_phone or "").strip()[:40],
            (client_name or "Prospecto").strip()[:80],
            (service_needed or "Consulta general").strip()[:120],
            (project_goal or "").strip()[:500],
            clean_status,
            (notes or "").strip()[:2000],
            resolved_uid,
            resolved_uname,
        )
    detail = await get_lead_detail(tenant_id, int(lid))
    return detail or {"id": int(lid)}


async def list_crm_leads(
    tenant_id: str,
    q: str = "",
    channel: str = "",
    status: str = "",
    handler_mode: str = "",
    assigned: str = "",
    limit: int = 500,
) -> list[dict]:
    safe_limit = max(1, min(int(limit), 2000))
    async with _pool.acquire() as conn:
        lead_rows = await conn.fetch(
            """
            SELECT id, tenant_id, channel, user_phone, client_name, service_needed, project_goal,
                   status, notes, assigned_user_id, assigned_user_name,
                   utm_source, utm_medium, utm_campaign, gclid, external_lead_id,
                   to_char(created_at, 'YYYY-MM-DD HH24:MI') AS created_at,
                   to_char(updated_at, 'YYYY-MM-DD HH24:MI') AS updated_at
            FROM qualified_leads
            WHERE tenant_id = $1
            ORDER BY id DESC
            LIMIT $2;
            """,
            tenant_id,
            safe_limit,
        )
        if not lead_rows:
            return []

        conv_rows = await conn.fetch(
            """
            SELECT channel, user_phone, customer_name, ai_paused
            FROM conversations
            WHERE tenant_id = $1
            ORDER BY updated_at DESC;
            """,
            tenant_id,
        )
        conv_by_key: dict[tuple[str, str], dict] = {}
        conv_by_phone: dict[str, dict] = {}
        for c in conv_rows:
            cd = dict(c)
            conv_by_key[(cd["channel"], cd["user_phone"])] = cd
            conv_by_phone.setdefault(cd["user_phone"], cd)

        # Últimos mensajes por conversación pausada para distinguir Humano vs Escalado
        paused_msgs_by_conv: dict[tuple[str, str], list[dict]] = {}
        for key, cd in conv_by_key.items():
            if cd.get("ai_paused"):
                mrows = await conn.fetch(
                    """
                    SELECT sender, content
                    FROM messages
                    WHERE tenant_id = $1 AND channel = $2 AND user_phone = $3
                    ORDER BY id DESC LIMIT 12;
                    """,
                    tenant_id,
                    key[0],
                    key[1],
                )
                paused_msgs_by_conv[key] = [dict(m) for m in reversed(mrows)]

        agent_rows = await conn.fetch(
            "SELECT channel, agent_name FROM agents WHERE tenant_id = $1 AND is_active = TRUE ORDER BY id ASC;",
            tenant_id,
        )
        agents_by_ch: dict[str, str] = {}
        default_agent_name = "Agente IA"
        for ar in agent_rows:
            if default_agent_name == "Agente IA":
                default_agent_name = ar["agent_name"]
            agents_by_ch.setdefault(ar["channel"], ar["agent_name"])

        funnel_rows = await conn.fetch(
            """
            SELECT r.id, r.prospect_phone, r.prospect_email, r.current_step, r.status,
                   r.last_log, f.funnel_name
            FROM funnel_runs r
            JOIN funnels f ON f.id = r.funnel_id
            WHERE r.tenant_id = $1
            ORDER BY r.id DESC
            LIMIT 500;
            """,
            tenant_id,
        )
        funnel_by_contact: dict[str, dict] = {}
        funnel_by_digits: dict[str, dict] = {}
        for fr in funnel_rows:
            fd = dict(fr)
            p_raw = (fd.get("prospect_phone") or "").strip()
            e_raw = (fd.get("prospect_email") or "").strip().lower()
            if p_raw:
                funnel_by_contact.setdefault(p_raw, fd)
                dig = "".join(ch for ch in p_raw if ch.isdigit())
                if dig:
                    funnel_by_digits.setdefault(dig, fd)
            if e_raw:
                funnel_by_contact.setdefault(e_raw, fd)

        clean_q = (q or "").strip().lower()
        clean_ch = (channel or "").strip().lower()
        clean_st = (status or "").strip().lower()
        clean_hm = (handler_mode or "").strip().lower()
        clean_asg = (assigned or "").strip().lower()

        items: list[dict] = []
        for lr in lead_rows:
            ld = dict(lr)
            ld["status"] = _normalize_lead_status(ld.get("status"))
            conv_match = conv_by_key.get((ld["channel"], ld["user_phone"])) or conv_by_phone.get(ld["user_phone"])
            c_msgs = (
                paused_msgs_by_conv.get((conv_match["channel"], conv_match["user_phone"]), [])
                if conv_match
                else []
            )
            handler = _compute_lead_handler(
                conv_match,
                c_msgs,
                agents_by_ch,
                default_agent_name,
                ld.get("assigned_user_name") or "",
                ld["channel"],
            )
            ld.update(handler)
            ld["has_conversation"] = conv_match is not None
            ld["conv_user_phone"] = conv_match["user_phone"] if conv_match else ld["user_phone"]

            phone_str = (ld.get("user_phone") or "").strip()
            phone_dig = "".join(ch for ch in phone_str if ch.isdigit())
            ld["funnel"] = (
                funnel_by_contact.get(phone_str)
                or funnel_by_contact.get(phone_str.lower())
                or (funnel_by_digits.get(phone_dig) if phone_dig else None)
            )

            # Aplicar filtros
            if clean_q:
                hay = " ".join(
                    [
                        str(ld.get("client_name") or ""),
                        str(ld.get("user_phone") or ""),
                        str(ld.get("service_needed") or ""),
                        str(ld.get("project_goal") or ""),
                        str(ld.get("notes") or ""),
                        str(ld.get("utm_source") or ""),
                        str(ld.get("utm_campaign") or ""),
                        str(ld.get("gclid") or ""),
                    ]
                ).lower()
                if clean_q not in hay:
                    continue
            if clean_ch and clean_ch != "all" and (ld.get("channel") or "").lower() != clean_ch:
                continue
            if clean_st and clean_st != "all" and ld["status"].lower() != clean_st:
                continue
            if clean_hm and clean_hm != "all" and (ld.get("handler_mode") or "").lower() != clean_hm:
                continue
            if clean_asg and clean_asg != "all":
                if clean_asg == "unassigned":
                    if ld.get("assigned_user_id") is not None:
                        continue
                elif clean_asg.isdigit():
                    if str(ld.get("assigned_user_id") or "") != clean_asg:
                        continue

            items.append(ld)

        return items


async def fetch_dashboard_data(tenant_id: str) -> tuple[list[dict], list[dict]]:
    async with _pool.acquire() as conn:
        conv_rows = await conn.fetch(
            """
            SELECT channel, user_phone, customer_name, ai_paused
            FROM conversations WHERE tenant_id = $1
            ORDER BY updated_at DESC LIMIT 30;
            """,
            tenant_id,
        )
        conversations = []
        conv_by_key: dict[tuple[str, str], dict] = {}
        conv_by_phone: dict[str, dict] = {}
        msgs_by_conv: dict[tuple[str, str], list[dict]] = {}
        for c in conv_rows:
            msg_rows = await conn.fetch(
                """
                SELECT sender, content, to_char(created_at, 'HH24:MI') AS time
                FROM messages WHERE tenant_id = $1 AND channel = $2 AND user_phone = $3
                ORDER BY id ASC LIMIT 40;
                """,
                tenant_id,
                c["channel"],
                c["user_phone"],
            )
            msg_list = [dict(m) for m in msg_rows]
            conv_obj = {
                "channel": c["channel"],
                "user_phone": c["user_phone"],
                "customer_name": c["customer_name"],
                "ai_paused": c["ai_paused"],
                "messages": msg_list,
            }
            conversations.append(conv_obj)
            conv_by_key[(c["channel"], c["user_phone"])] = conv_obj
            conv_by_phone.setdefault(c["user_phone"], conv_obj)
            msgs_by_conv[(c["channel"], c["user_phone"])] = msg_list

        agent_rows = await conn.fetch(
            "SELECT channel, agent_name FROM agents WHERE tenant_id = $1 AND is_active = TRUE ORDER BY id ASC;",
            tenant_id,
        )
        agents_by_ch: dict[str, str] = {}
        default_agent_name = "Agente IA"
        for ar in agent_rows:
            if default_agent_name == "Agente IA":
                default_agent_name = ar["agent_name"]
            agents_by_ch.setdefault(ar["channel"], ar["agent_name"])

        lead_rows = await conn.fetch(
            """
            SELECT id, channel, user_phone, client_name, service_needed, project_goal,
                   status, notes, assigned_user_id, assigned_user_name,
                   utm_source, utm_medium, utm_campaign, gclid, external_lead_id,
                   to_char(created_at, 'YYYY-MM-DD HH24:MI') AS created_at
            FROM qualified_leads WHERE tenant_id = $1
            ORDER BY id DESC LIMIT 25;
            """,
            tenant_id,
        )
        leads = []
        for l in lead_rows:
            ld = dict(l)
            conv_match = conv_by_key.get((ld["channel"], ld["user_phone"])) or conv_by_phone.get(ld["user_phone"])
            c_msgs = (
                msgs_by_conv.get((conv_match["channel"], conv_match["user_phone"]), [])
                if conv_match
                else []
            )
            handler = _compute_lead_handler(
                conv_match,
                c_msgs,
                agents_by_ch,
                default_agent_name,
                ld.get("assigned_user_name") or "",
                ld["channel"],
            )
            ld.update(handler)
            ld["has_conversation"] = conv_match is not None
            leads.append(ld)

        return conversations, leads