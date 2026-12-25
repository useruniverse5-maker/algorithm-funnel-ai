import asyncio
from contextlib import asynccontextmanager
import hashlib
import hmac
import html
import json
from pathlib import Path
import secrets
import time
from urllib.parse import quote, urlencode
import asyncpg
import httpx
from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from app.auth_helpers import (
    PASSWORD_CHECKLIST_JS,
    decode_data_uri_image,
    password_checklist_html,
    safe_avatar_src,
    validate_and_encode_image,
    validate_strong_password,
)
from app.billing import (
    PLAN_LIMITS,
    VIP_SETUP_TIERS,
    build_sales_whatsapp_url,
    create_checkout_redirect,
    create_customer_portal_redirect,
    get_billing_overview,
    is_stripe_checkout_ready,
    router as billing_router,
)
from app.channels import (
    WHATSAPP_TEMPLATE_CATEGORIES,
    WHATSAPP_TEMPLATE_LANGUAGES,
    create_whatsapp_template,
    list_whatsapp_templates,
    parse_meta_webhook,
    sanitize_waba_id,
)
from app.config import (
    ALLOW_INSECURE_WEBHOOK,
    APP_BASE_URL,
    APP_SECRET,
    CORS_ALLOWED_ORIGINS,
    DEBUG,
    DEBUG_DOCS,
    FREE_TRIAL_DAYS,
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    IS_PRODUCTION,
    SALES_CONTACT_EMAIL,
    SALES_WHATSAPP_DISPLAY,
    SALES_WHATSAPP_NUMBER,
    SPECIALIST_WHATSAPP_DISPLAY,
    SPECIALIST_WHATSAPP_NUMBER,
    VERIFY_TOKEN,
)
from app.core.audit import log_audit_event, log_security_event
from app.core.deps import (
    COOKIE_NAME,
    INVITE_OAUTH_COOKIE,
    LAST_INVITE_COOKIE,
    PermissionDeniedError,
    SubscriptionRequiredError,
    UnauthenticatedRedirectError,
    clear_auth_cookies,
    get_client_ip as _get_client_ip,
    notice_box as _notice_box,
    require_current_tenant,
    require_permission,
    resolve_session_tenant,
    set_session_cookies,
    shell as _shell,
    verify_csrf_protection,
    verify_same_origin,
)
from app.core.permissions import (
    ROLE_LABELS,
    assignable_roles_for,
    can_manage_target,
    has_permission,
    normalize_role,
)
from app.core.quotas import (
    evaluate_ai_quota,
    get_currency_catalog,
    get_effective_plan_spec,
    get_plan_spec,
    has_active_subscription,
    is_channel_configured,
    is_superadmin_tenant,
    normalize_currency,
    normalize_overage_mode,
)
from app.core.rate_limit import check_rate_limit, is_widget_origin_allowed
from app.database import (
    LEAD_STATUSES,
    accept_team_invite,
    add_knowledge_doc,
    bump_user_session_version,
    close_db,
    count_active_owners,
    count_tenant_seats,
    create_agent,
    create_funnel,
    create_team_invite,
    create_team_user,
    delete_agent,
    delete_knowledge_doc,
    delete_team_user,
    enqueue_funnel_runs_for_trigger,
    fetch_dashboard_data,
    get_knowledge_docs,
    get_monthly_usage_count,
    get_tenant_by_id,
    get_user_by_email,
    get_user_by_id,
    get_valid_invite_by_token,
    init_db,
    list_crm_leads,
    list_funnels,
    list_pending_invites,
    list_recent_funnel_runs,
    list_tenant_agents,
    list_tenant_users,
    regenerate_webhook_lead_key,
    register_tenant_and_owner,
    register_user_session,
    resolve_agent_for_webhook,
    revoke_invite,
    revoke_user_session,
    save_lead,
    save_message,
    set_user_active,
    set_user_role,
    set_webhook_lead_key,
    tenant_has_superadmin_owner,
    toggle_agent_status,
    toggle_funnel,
    update_agent,
    update_company_logo,
    update_knowledge_doc,
    update_tenant_billing_and_region,
    update_tenant_email_branding,
    update_tenant_meta_webhook_creds,
    update_tenant_settings,
    update_user_password,
    update_user_profile,
)
from app.email_service import render_branded_email_html, send_commercial_email
from app.modules.growth_flows import (
    render_vip_setup_card,
    router as growth_flows_router,
)
from app.modules.public_landing import router as public_landing_router
from app.modules.inventory.router import router as inventory_router
from app.api.v1.router import router as api_v1_router
from app.core.realtime import inbox_hub
from app.modules.orders.router import router as orders_router
from app.processor import (
    close_http_client,
    init_http_client,
    process_incoming_message,
    process_whatsapp_echo,
    send_outbound_message,
    set_ai_paused,
)
from app.redis_client import (
    clear_failed_logins,
    close_redis,
    consume_oauth_state,
    consume_oauth_state_with_meta,
    enqueue_job,
    init_redis,
    is_duplicate_message,
    is_login_blocked,
    record_failed_login,
    revoke_session_jti,
    store_oauth_state,
)
from app.schemas import WidgetChatRequest
from app.security import (
    create_password_reset_token,
    create_session_token,
    get_session_jti,
    sanitize_next_url,
    validate_production_secrets,
    verify_password,
    verify_password_reset_token,
    verify_session_token,
)
from app.shopify_service import verify_shopify_hmac
from app.ui import (
    BRAND_HEAD_ASSETS,
    SAAS_CSS,
    THEME_INIT_SCRIPT,
    UI_ICONS,
    brand_logo_html,
    password_input_html,
    render_auth_shell,
    render_landing_page,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_MESSAGE_CHARS = 1500

CHANNEL_BADGES = {
    "whatsapp": ("WhatsApp", "rgba(8, 115, 84, 0.14)", "#087354"),
    "messenger": ("Messenger", "rgba(37, 99, 235, 0.14)", "#2563eb"),
    "instagram": ("Instagram", "rgba(190, 24, 93, 0.13)", "#be185d"),
    "web_widget": ("Web Chat", "rgba(15, 118, 110, 0.14)", "#0f766e"),
    "email_agent": ("Email", "rgba(71, 85, 105, 0.15)", "#475569"),
    "sms": ("SMS", "rgba(109, 40, 217, 0.13)", "#6d28d9"),
    "meta_ads_copilot": ("Analista Ads", "rgba(180, 83, 9, 0.14)", "#b45309"),
    "meta_lead_ads": ("Meta Lead Ads", "rgba(190, 24, 93, 0.13)", "#be185d"),
    "google_ads": ("Google Ads", "rgba(37, 99, 235, 0.14)", "#1d4ed8"),
    "web_form": ("Form Web", "rgba(14, 116, 144, 0.14)", "#0e7490"),
    "shopify": ("Shopify", "rgba(21, 128, 61, 0.14)", "#15803d"),
}

PLAN_LABELS = {
    "starter": "Starter ($1,290 MXN / 69 € al mes)",
    "growth": (
        f"Growth ($2,990 MXN / 149 € al mes · {FREE_TRIAL_DAYS} días gratis)"
        if FREE_TRIAL_DAYS > 0
        else "Growth ($2,990 MXN / 149 € al mes)"
    ),
    "agency": "Agency / Scale ($5,990 MXN / 329 € al mes)",
    "setup": "Setup llave en mano",
}

GOOGLE_SVG = (
    '<svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">'
    '<path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/>'
    '<path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/>'
    '<path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/>'
    '<path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/>'
    "</svg>"
)

INBOX_JS = """
<script>
  (function() {
    var searchInp = document.getElementById("ibxSearch");
    var pills = Array.prototype.slice.call(document.querySelectorAll(".fpill"));
    var simBtn = document.getElementById("toggleSimBtn");
    var simBox = document.getElementById("simPanel");
    var wsBadge = document.getElementById("wsStatusBadge");
    var inboxShell = document.getElementById("inboxShell");
    var ctxColEl = document.getElementById("ibxCtxCol");
    var ctxBackdrop = document.getElementById("ibxCtxBackdrop");
    var ctxCloseBtn = document.getElementById("ibxCtxCloseBtn");
    var activeChannel = "all";
    var activeKey = "";

    var CHANNEL_BADGES_JS = {
      whatsapp: ["WhatsApp", "rgba(8, 115, 84, 0.14)", "#087354"],
      messenger: ["Messenger", "rgba(37, 99, 235, 0.14)", "#2563eb"],
      instagram: ["Instagram", "rgba(190, 24, 93, 0.13)", "#be185d"],
      web_widget: ["Web Chat", "rgba(15, 118, 110, 0.14)", "#0f766e"],
      email_agent: ["Email", "rgba(71, 85, 105, 0.15)", "#475569"],
      sms: ["SMS", "rgba(109, 40, 217, 0.13)", "#6d28d9"],
      meta_ads_copilot: ["Analista Ads", "rgba(180, 83, 9, 0.14)", "#b45309"],
      meta_lead_ads: ["Meta Lead Ads", "rgba(190, 24, 93, 0.13)", "#be185d"],
      google_ads: ["Google Ads", "rgba(37, 99, 235, 0.14)", "#1d4ed8"],
      web_form: ["Form Web", "rgba(14, 116, 144, 0.14)", "#0e7490"],
      shopify: ["Shopify", "rgba(21, 128, 61, 0.14)", "#15803d"]
    };

    function esc(s) {
      return String(s == null ? "" : s)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
    }

    function cleanSender(s) {
      return String(s == null ? "" : s)
        .replace(/^[\\uD800-\\uDBFF][\\uDC00-\\uDFFF]\\s*/g, "")
        .replace(/^[⚙️🤖👤🎧🚀📲🔴🟢🚨]+\\s*/g, "")
        .trim();
    }

    function isInboundSender(s) {
      var raw = String(s || "");
      return raw.indexOf("👤") === 0 || raw.indexOf("Cliente:") === 0;
    }

    function convKey(ch, phone) {
      return String(ch || "") + "::" + String(phone || "");
    }

    function isMobileViewport() { return window.innerWidth < 1024; }
    function setMobileView(view) {
      if (inboxShell) inboxShell.setAttribute("data-mobile-view", view);
      if (view === "list") setMobileCtxOpen(false);
    }
    function setMobileCtxOpen(open) {
      if (ctxColEl) ctxColEl.classList.toggle("mobile-open", !!open);
      if (ctxBackdrop) ctxBackdrop.classList.toggle("open", !!open);
    }
    if (ctxBackdrop) ctxBackdrop.addEventListener("click", function() { setMobileCtxOpen(false); });
    if (ctxCloseBtn) ctxCloseBtn.addEventListener("click", function() { setMobileCtxOpen(false); });

    function getRows() { return Array.prototype.slice.call(document.querySelectorAll(".conv-row")); }
    function getThreads() { return Array.prototype.slice.call(document.querySelectorAll(".thread-pane")); }
    function getCtxs() { return Array.prototype.slice.call(document.querySelectorAll(".ctx-pane")); }

    function selectChatByKey(key, openMobileChat) {
      if (!key) return;
      activeKey = key;
      try { sessionStorage.setItem("inbox_active_key", key); } catch (e) {}
      getRows().forEach(function(r) { r.classList.toggle("active", r.getAttribute("data-key") === key); });
      getThreads().forEach(function(t) { t.classList.toggle("active", t.getAttribute("data-key") === key); });
      getCtxs().forEach(function(c) { c.classList.toggle("active", c.getAttribute("data-key") === key); });
      if (openMobileChat && isMobileViewport()) setMobileView("chat");
      var activeMsgs = document.querySelector(".thread-pane.active .thread-msgs");
      if (activeMsgs) activeMsgs.scrollTop = activeMsgs.scrollHeight;
    }

    function bindRowEvents(root) {
      (root || document).querySelectorAll(".conv-row").forEach(function(r) {
        if (r.dataset.bound) return;
        r.dataset.bound = "1";
        r.addEventListener("click", function() { selectChatByKey(r.getAttribute("data-key"), true); });
      });
      (root || document).querySelectorAll("[data-mobile-back]").forEach(function(btn) {
        if (btn.dataset.bound) return;
        btn.dataset.bound = "1";
        btn.addEventListener("click", function() { setMobileView("list"); });
      });
      (root || document).querySelectorAll("[data-mobile-ctx]").forEach(function(btn) {
        if (btn.dataset.bound) return;
        btn.dataset.bound = "1";
        btn.addEventListener("click", function() { setMobileCtxOpen(true); });
      });
      (root || document).querySelectorAll("[data-ai-toggle]").forEach(function(btn) {
        if (btn.dataset.bound) return;
        btn.dataset.bound = "1";
        btn.addEventListener("click", function() {
          var action = btn.getAttribute("data-ai-toggle") || "takeover";
          var ch = btn.getAttribute("data-channel") || "whatsapp";
          var phone = btn.getAttribute("data-phone") || "";
          if (!phone) return;
          var nextPaused = action !== "resume";
          var endpoint = action === "resume" ? "/api/v1/inbox/resume" : "/api/v1/inbox/takeover";
          btn.disabled = true;
          fetch(endpoint, {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ channel: ch, user_phone: phone })
          })
            .then(function(r) {
              if (r.status === 402) {
                var pwBd = document.getElementById("paywallModalBackdrop");
                if (pwBd) pwBd.classList.add("open");
                return Promise.reject("paywall");
              }
              return r.ok ? r.json() : Promise.reject("err");
            })
            .then(function() {
              syncConversationControlUi(ch, phone, nextPaused);
              if (nextPaused) {
                setMobileCtxOpen(false);
                if (isMobileViewport()) setMobileView("chat");
                var inp = document.querySelector(".thread-pane.active input[name='reply_text']");
                if (inp) inp.focus();
              }
              scheduleSync(80);
            })
            .catch(function() {
              btn.disabled = false;
            });
        });
      });
      (root || document).querySelectorAll("form[action='/inbox/simulate'], form[action='/inbox/reply']").forEach(function(f) {
        if (f.dataset.bound) return;
        f.dataset.bound = "1";
        f.addEventListener("submit", function() {
          var b = f.querySelector("button[type='submit']");
          if (b) { b.disabled = true; b.textContent = "Enviando..."; }
        });
      });
    }

    function applyFilter() {
      var q = (searchInp ? searchInp.value : "").toLowerCase().trim();
      var firstVisibleKey = null;
      var rows = getRows();
      rows.forEach(function(r) {
        var ch = r.getAttribute("data-channel") || "";
        var hay = (r.getAttribute("data-search") || "").toLowerCase();
        var okCh = activeChannel === "all" || ch === activeChannel;
        var okQ = !q || hay.indexOf(q) !== -1;
        var show = okCh && okQ;
        r.style.display = show ? "flex" : "none";
        if (show && firstVisibleKey === null) firstVisibleKey = r.getAttribute("data-key");
      });
      var currentActive = document.querySelector(".conv-row.active");
      if ((!currentActive || currentActive.style.display === "none") && firstVisibleKey !== null) {
        selectChatByKey(firstVisibleKey, false);
      }
    }

    bindRowEvents(document);

    var urlParams = new URLSearchParams(window.location.search || "");
    var paramChat = urlParams.get("chat") || "";
    var paramPhone = urlParams.get("phone") || "";
    var savedKey = "";
    try { savedKey = sessionStorage.getItem("inbox_active_key") || ""; } catch (e) {}
    var initialRow = null;
    var openedFromUrl = false;
    if (paramChat) {
      initialRow = document.querySelector('.conv-row[data-key="' + CSS.escape(paramChat) + '"]');
      if (initialRow) openedFromUrl = true;
    }
    if (!initialRow && (paramChat || paramPhone)) {
      var targetPhone = paramPhone || (paramChat.split("::")[1] || "");
      if (targetPhone) {
        var allInitRows = getRows();
        for (var idxR = 0; idxR < allInitRows.length; idxR++) {
          if ((allInitRows[idxR].getAttribute("data-key") || "").endsWith("::" + targetPhone)) {
            initialRow = allInitRows[idxR];
            openedFromUrl = true;
            break;
          }
        }
      }
    }
    if (!initialRow && savedKey) {
      initialRow = document.querySelector('.conv-row[data-key="' + CSS.escape(savedKey) + '"]');
    }
    if (initialRow) {
      selectChatByKey(initialRow.getAttribute("data-key"), openedFromUrl);
    } else {
      var firstRow = document.querySelector(".conv-row.active") || document.querySelector(".conv-row");
      if (firstRow) selectChatByKey(firstRow.getAttribute("data-key"), false);
    }

    if (searchInp) searchInp.addEventListener("input", applyFilter);
    pills.forEach(function(p) {
      p.addEventListener("click", function() {
        pills.forEach(function(x) { x.classList.remove("active"); });
        p.classList.add("active");
        activeChannel = p.getAttribute("data-filter") || "all";
        applyFilter();
      });
    });

    if (simBtn && simBox) {
      simBtn.addEventListener("click", function() { simBox.classList.toggle("open"); });
    }

    function setWsBadge(connected) {
      if (!wsBadge) return;
      if (connected) {
        wsBadge.textContent = "En vivo";
        wsBadge.style.background = "var(--brand-soft)";
        wsBadge.style.color = "var(--brand)";
      } else {
        wsBadge.textContent = "Sincronizando...";
        wsBadge.style.background = "var(--warning-soft)";
        wsBadge.style.color = "var(--warning)";
      }
    }

    function renderBubblesHtml(msgs) {
      if (!msgs || !msgs.length) {
        return "<div style='color:var(--muted);font-size:13px;'>Sin mensajes todavía.</div>";
      }
      return msgs.map(function(m) {
        var sender = String(m.sender || "");
        var cls = isInboundSender(sender) ? "in" : "out";
        return '<div class="bubble-wrap ' + cls + '">' +
          '<div class="bubble-meta">' + esc(cleanSender(sender)) + ' · ' + esc(m.time || "") + '</div>' +
          '<div class="bubble">' + esc(m.content || "") + '</div></div>';
      }).join("");
    }

    function renderStatusControls(ch, phone, paused) {
      var badge = paused
        ? '<span class="badge" style="background:var(--danger-soft);color:var(--danger);">Control humano</span>'
        : '<span class="badge" style="background:var(--brand-soft);color:var(--brand);">Asistente activo</span>';
      var btn = paused
        ? '<button type="button" data-ai-toggle="resume" data-channel="' + esc(ch) + '" data-phone="' + esc(phone) + '" class="btn btn-primary" style="padding:5px 11px;min-height:32px;font-size:12px;">Devolver control a IA</button>'
        : '<button type="button" data-ai-toggle="takeover" data-channel="' + esc(ch) + '" data-phone="' + esc(phone) + '" class="btn btn-ghost" style="padding:5px 11px;min-height:32px;font-size:12px;">Tomar control humano</button>';
      return badge + btn;
    }

    function renderCtxControlHtml(ch, phone, paused) {
      if (paused) {
        return '<div style="margin-bottom:6px;"><span class="badge" style="background:var(--danger-soft);color:var(--danger);">Control humano activo</span></div>' +
          '<button type="button" data-ai-toggle="resume" data-channel="' + esc(ch) + '" data-phone="' + esc(phone) + '" class="btn btn-primary" style="width:100%;font-size:12px;">Devolver control a IA</button>';
      }
      return '<button type="button" data-ai-toggle="takeover" data-channel="' + esc(ch) + '" data-phone="' + esc(phone) + '" class="btn btn-ghost" style="width:100%;font-size:12px;">Tomar control humano</button>';
    }

    function syncConversationControlUi(ch, phone, paused) {
      var key = convKey(ch, phone);
      var escKey = CSS.escape(key);
      var pane = document.querySelector('.thread-pane[data-key="' + escKey + '"]');
      if (pane) {
        var statusWrap = pane.querySelector(".thread-status-wrap");
        if (statusWrap) {
          statusWrap.innerHTML = renderStatusControls(ch, phone, paused);
          statusWrap.setAttribute("data-paused", String(!!paused));
          bindRowEvents(statusWrap);
        }
      }
      var ctx = document.querySelector('.ctx-pane[data-key="' + escKey + '"]');
      if (ctx) {
        var ctxCtrl = ctx.querySelector(".ctx-control-wrap");
        if (ctxCtrl) {
          ctxCtrl.innerHTML = renderCtxControlHtml(ch, phone, paused);
          ctxCtrl.setAttribute("data-paused", String(!!paused));
          bindRowEvents(ctxCtrl);
        }
      }
      var row = document.querySelector('.conv-row[data-key="' + escKey + '"]');
      if (row) {
        var dot = row.querySelector(".status-dot");
        if (dot) {
          dot.classList.toggle("paused", !!paused);
          dot.classList.toggle("ok", !paused);
        }
      }
    }

    function renderAttributionHtml(l) {
      var parts = [];
      if (l.utm_source) parts.push('<span class="attr-chip">Fuente: ' + esc(l.utm_source) + '</span>');
      if (l.utm_campaign) parts.push('<span class="attr-chip">Campaña: ' + esc(l.utm_campaign) + '</span>');
      if (l.gclid) parts.push('<span class="attr-chip">gclid: ' + esc(String(l.gclid).slice(0, 18)) + '</span>');
      return parts.length ? ('<div style="display:flex;flex-wrap:wrap;gap:5px;margin-top:6px;">' + parts.join("") + '</div>') : "";
    }

    function applyInboxData(data) {
      if (!data) return;
      var stats = data.stats || {};
      var elConvs = document.getElementById("kpiConvs");
      var elEsc = document.getElementById("kpiEscalated");
      var elLeads = document.getElementById("kpiLeads");
      var elAgents = document.getElementById("kpiAgents");
      if (elConvs) elConvs.textContent = String(stats.conversations || 0);
      if (elEsc) {
        elEsc.textContent = String(stats.escalated || 0);
        elEsc.style.color = stats.escalated ? "var(--danger)" : "var(--brand)";
      }
      if (elLeads) elLeads.textContent = String(stats.leads || 0);
      if (elAgents) elAgents.textContent = String(stats.active_agents || 0);

      var convs = data.conversations || [];
      var listWrap = document.querySelector(".conv-scroll");
      var threadsCol = document.getElementById("ibxThreadsCol");
      var ctxCol = document.getElementById("ibxCtxCol");

      if (!listWrap || !threadsCol || !ctxCol) {
        if (convs.length > 0 && document.activeElement && document.activeElement.tagName !== "INPUT") {
          window.location.reload();
        }
        return;
      }

      var leads = data.leads || [];
      var leadsByPhone = {};
      leads.forEach(function(l) {
        (leadsByPhone[l.user_phone] = leadsByPhone[l.user_phone] || []).push(l);
      });

      function handlerPillClass(mode) {
        if (mode === "human") return "lead-pill-human";
        if (mode === "escalated") return "lead-pill-escalated";
        return "lead-pill-ai";
      }

      function renderLeadCardJs(l, isGlobal) {
        var chForConv = l.conv_channel || l.channel || "whatsapp";
        var targetKey = convKey(chForConv, l.user_phone || "");
        var mode = l.handler_mode || "ai";
        var hBadge = cleanSender(l.handler_badge || "Atendido por IA");
        var hName = l.handler_name ? (" · " + l.handler_name) : "";
        var st = l.status || "Nuevo";
        var topLine = isGlobal
          ? ("<strong>" + esc(l.client_name) + "</strong><span class='lead-pill lead-pill-status'>" + esc(st) + "</span>")
          : ("<span style='color:var(--brand);font-weight:700;'>" + esc(l.service_needed) + "</span><span class='lead-pill lead-pill-status'>" + esc(st) + "</span>");
        var subLine = isGlobal
          ? ("<div style='color:var(--brand);font-size:11.5px;font-weight:600;'>" + esc(l.service_needed) + "</div><div style='color:var(--muted);font-size:11px;'>" + esc(l.channel) + " · " + esc(l.user_phone) + "</div>")
          : ("<div style='color:var(--muted);font-size:11.5px;margin-top:2px;'>" + esc(String(l.project_goal || "").slice(0, 90)) + "</div>");
        return '<button type="button" class="lead-card" data-lead-id="' + esc(l.id) + '" data-conv-key="' + esc(targetKey) + '" data-is-global="' + (isGlobal ? "1" : "0") + '">' +
          '<div class="lead-card-top">' + topLine + '</div>' +
          subLine +
          renderAttributionHtml(l) +
          '<div class="lead-meta-row"><span class="lead-pill ' + handlerPillClass(mode) + '">' + esc(hBadge + hName) + '</span></div>' +
        '</button>';
      }

      var recentGlobalHtml = leads.slice(0, 8).map(function(l) {
        return renderLeadCardJs(l, true);
      }).join("") || "<div style='color:var(--muted);font-size:12px;'>Sin leads recientes aún.</div>";

      var agentName = threadsCol.getAttribute("data-agent-name") || "Agente";

      convs.forEach(function(conv) {
        var ch = conv.channel || "whatsapp";
        var phone = conv.user_phone || "";
        var key = convKey(ch, phone);
        var cname = conv.customer_name || phone;
        var paused = !!conv.ai_paused;
        var msgs = conv.messages || [];
        var lastMsg = msgs.length ? msgs[msgs.length - 1] : { content: "Sin mensajes todavía", time: "" };
        var badgeInfo = CHANNEL_BADGES_JS[ch] || [ch, "var(--card-2)", "var(--text)"];
        var initial = (cname.slice(0, 1) || phone.slice(0, 1) || "U").toUpperCase();
        var searchBlob = (cname + " " + phone + " " + ch + " " + (lastMsg.content || "")).toLowerCase();

        var row = listWrap.querySelector('.conv-row[data-key="' + CSS.escape(key) + '"]');
        var rowHtml =
          '<div class="avatar">' + esc(initial) + '</div>' +
          '<div class="conv-meta">' +
            '<div class="conv-top">' +
              '<strong style="display:flex;align-items:center;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;"><span class="status-dot ' + (paused ? "paused" : "ok") + '"></span>' + esc(cname) + '</strong>' +
              '<span style="font-size:11px;color:var(--muted);" class="tabular">' + esc(lastMsg.time || "") + '</span>' +
            '</div>' +
            '<div style="margin-top:3px;"><span class="badge" style="background:' + badgeInfo[1] + ';color:' + badgeInfo[2] + ';padding:2px 7px;font-size:10px;">' + esc(badgeInfo[0]) + '</span></div>' +
            '<div class="conv-preview">' + esc(String(lastMsg.content || "").slice(0, 65)) + '</div>' +
          '</div>';
        if (!row) {
          row = document.createElement("button");
          row.type = "button";
          row.className = "conv-row" + (key === activeKey ? " active" : "");
          row.setAttribute("data-key", key);
          row.setAttribute("data-channel", ch);
        }
        row.setAttribute("data-search", searchBlob);
        row.innerHTML = rowHtml;
        listWrap.appendChild(row);

        var pane = threadsCol.querySelector('.thread-pane[data-key="' + CSS.escape(key) + '"]');
        if (!pane) {
          pane = document.createElement("div");
          pane.className = "thread-pane" + (key === activeKey ? " active" : "");
          pane.setAttribute("data-key", key);
          pane.innerHTML =
            '<div class="thread-head">' +
              '<div class="thread-head-left">' +
                '<button type="button" class="mobile-thread-btn" data-mobile-back="1" aria-label="Volver">←</button>' +
                '<div class="avatar">' + esc(initial) + '</div>' +
                '<div style="min-width:0;flex:1;">' +
                  '<div class="thread-cname" style="font-weight:700;font-size:14px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + esc(cname) + '</div>' +
                  '<div style="font-size:11.5px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + esc(phone) + ' · ' + esc(badgeInfo[0]) + '</div>' +
                '</div>' +
                '<button type="button" class="mobile-thread-btn" data-mobile-ctx="1">Info / CRM</button>' +
              '</div>' +
              '<div class="thread-head-actions">' +
                '<div class="thread-status-wrap" data-paused="' + String(paused) + '" style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">' + renderStatusControls(ch, phone, paused) + '</div>' +
              '</div>' +
            '</div>' +
            '<div class="thread-msgs">' + renderBubblesHtml(msgs) + '</div>' +
            '<form method="post" action="/inbox/reply" class="composer">' +
              '<input type="hidden" name="channel" value="' + esc(ch) + '">' +
              '<input type="hidden" name="user_phone" value="' + esc(phone) + '">' +
              '<input class="input" name="reply_text" maxlength="1500" placeholder="Responder como ' + esc(agentName) + '..." required>' +
              '<button type="submit" class="btn btn-primary">Enviar</button>' +
            '</form>';
          threadsCol.appendChild(pane);
        } else {
          var nameEl = pane.querySelector(".thread-cname");
          if (nameEl) nameEl.textContent = cname;
          var statusWrap = pane.querySelector(".thread-status-wrap");
          if (statusWrap) {
            var newStatusHtml = renderStatusControls(ch, phone, paused);
            if (statusWrap.getAttribute("data-paused") !== String(paused)) {
              statusWrap.innerHTML = newStatusHtml;
              statusWrap.setAttribute("data-paused", String(paused));
            }
          }
          var msgsBox = pane.querySelector(".thread-msgs");
          if (msgsBox) {
            var wasNearBottom = (msgsBox.scrollHeight - msgsBox.scrollTop - msgsBox.clientHeight) < 80;
            var newHtml = renderBubblesHtml(msgs);
            if (msgsBox.getAttribute("data-msg-count") !== String(msgs.length) || msgsBox.innerHTML !== newHtml) {
              msgsBox.innerHTML = newHtml;
              msgsBox.setAttribute("data-msg-count", String(msgs.length));
              if (wasNearBottom) msgsBox.scrollTop = msgsBox.scrollHeight;
            }
          }
        }

        var ctx = ctxCol.querySelector('.ctx-pane[data-key="' + CSS.escape(key) + '"]');
        var contactLeads = (leadsByPhone[phone] || []).map(function(l) {
          return renderLeadCardJs(l, false);
        }).join("") || "<div style='color:var(--muted);'>Sin ficha calificada aún.</div>";
        if (!ctx) {
          ctx = document.createElement("div");
          ctx.className = "ctx-pane" + (key === activeKey ? " active" : "");
          ctx.setAttribute("data-key", key);
          ctx.innerHTML =
            '<div class="ctx-box">' +
              '<div class="ctx-title">Perfil de contacto</div>' +
              '<div style="font-weight:700;font-size:14px;">' + esc(cname) + '</div>' +
              '<div style="color:var(--muted);margin-top:2px;">' + esc(phone) + '</div>' +
              '<div style="margin-top:8px;"><span class="badge" style="background:' + badgeInfo[1] + ';color:' + badgeInfo[2] + ';">' + esc(badgeInfo[0]) + '</span></div>' +
              '<div class="ctx-control-wrap" data-paused="' + String(paused) + '" style="margin-top:10px;">' + renderCtxControlHtml(ch, phone, paused) + '</div>' +
            '</div>' +
            '<div class="ctx-box"><div class="ctx-title">CRM · Leads de este contacto</div><div class="ctx-contact-leads">' + contactLeads + '</div></div>' +
            '<div class="ctx-box"><div class="ctx-title">Últimos leads globales</div><div class="ctx-global-leads">' + recentGlobalHtml + '</div></div>';
          ctxCol.appendChild(ctx);
        } else {
          var ctxCtrlEl = ctx.querySelector(".ctx-control-wrap");
          if (ctxCtrlEl && ctxCtrlEl.getAttribute("data-paused") !== String(paused)) {
            ctxCtrlEl.innerHTML = renderCtxControlHtml(ch, phone, paused);
            ctxCtrlEl.setAttribute("data-paused", String(paused));
          }
          var cLeadsEl = ctx.querySelector(".ctx-contact-leads");
          if (cLeadsEl) cLeadsEl.innerHTML = contactLeads;
          var gLeadsEl = ctx.querySelector(".ctx-global-leads");
          if (gLeadsEl) gLeadsEl.innerHTML = recentGlobalHtml;
        }
      });

      bindRowEvents(document);
      if (!activeKey && convs.length) {
        selectChatByKey(convKey(convs[0].channel, convs[0].user_phone), false);
      } else if (activeKey) {
        getRows().forEach(function(r) { r.classList.toggle("active", r.getAttribute("data-key") === activeKey); });
        getThreads().forEach(function(t) { t.classList.toggle("active", t.getAttribute("data-key") === activeKey); });
        getCtxs().forEach(function(c) { c.classList.toggle("active", c.getAttribute("data-key") === activeKey); });
      }
      applyFilter();
    }

    var syncInFlight = false;
    var syncQueued = false;
    var syncTimer = null;
    var authStopped = false;
    var wsReconnectTimer = null;

    function stopRealtimeInbox() {
      authStopped = true;
      if (syncTimer) { clearTimeout(syncTimer); syncTimer = null; }
      if (wsReconnectTimer) { clearTimeout(wsReconnectTimer); wsReconnectTimer = null; }
      if (pingTimer) { clearInterval(pingTimer); pingTimer = null; }
      if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      if (ws) {
        try { ws.close(1000, "logout"); } catch (e) {}
      }
    }

    if (window.__algAuth) {
      window.__algAuth.onLogout(stopRealtimeInbox);
    }

    function syncInbox() {
      if (authStopped || (window.__algAuth && window.__algAuth.isLoggingOut)) return;
      if (syncInFlight) { syncQueued = true; return; }
      syncInFlight = true;
      fetch("/api/v1/inbox", { cache: "no-store", credentials: "same-origin" })
        .then(function(r) {
          if (r.status === 401) {
            stopRealtimeInbox();
            if (window.__algAuth) window.__algAuth.redirectToLogin("/login");
            return null;
          }
          return r.ok ? r.json() : null;
        })
        .then(function(data) { if (data && !authStopped) applyInboxData(data); })
        .catch(function() {})
        .finally(function() {
          syncInFlight = false;
          if (syncQueued && !authStopped) {
            syncQueued = false;
            scheduleSync(150);
          }
        });
    }

    function scheduleSync(delayMs) {
      if (authStopped) return;
      if (syncTimer) clearTimeout(syncTimer);
      syncTimer = setTimeout(syncInbox, delayMs || 150);
    }

    var ws = null;
    var wsConnected = false;
    var pingTimer = null;
    var reconnectDelay = 1500;

    function connectWs() {
      if (authStopped || (window.__algAuth && window.__algAuth.isLoggingOut)) return;
      if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
      var proto = window.location.protocol === "https:" ? "wss://" : "ws://";
      try {
        ws = new WebSocket(proto + window.location.host + "/ws/inbox");
      } catch (e) {
        setWsBadge(false);
        return;
      }
      if (window.__algAuth) window.__algAuth.registerWs(ws);

      ws.onopen = function() {
        wsConnected = true;
        reconnectDelay = 1500;
        setWsBadge(true);
        if (pingTimer) clearInterval(pingTimer);
        pingTimer = setInterval(function() {
          if (ws && ws.readyState === WebSocket.OPEN) {
            try { ws.send("ping"); } catch (e) {}
          }
        }, 25000);
        if (window.__algAuth) window.__algAuth.registerTimer(pingTimer);
        scheduleSync(100);
      };

      ws.onmessage = function(ev) {
        try {
          var msg = JSON.parse(ev.data || "{}");
          if (msg.type === "ping") {
            if (ws && ws.readyState === WebSocket.OPEN) ws.send("ping");
            return;
          }
          if (msg.type === "inbox.message" || msg.type === "inbox.ai_status" || msg.type === "inbox.lead_updated") {
            scheduleSync(120);
            if (currentLeadId && drawerBackdrop && drawerBackdrop.classList.contains("open")) {
              loadLeadDetail(currentLeadId, false);
            }
          }
        } catch (e) {}
      };

      ws.onclose = function(ev) {
        wsConnected = false;
        setWsBadge(false);
        if (window.__algAuth && ws) window.__algAuth.unregisterWs(ws);
        if (pingTimer) { clearInterval(pingTimer); pingTimer = null; }
        var closeCode = ev ? ev.code : 0;
        if (
          authStopped ||
          (window.__algAuth && window.__algAuth.isLoggingOut) ||
          closeCode === 4401 ||
          closeCode === 4403 ||
          closeCode === 1008
        ) {
          stopRealtimeInbox();
          if (closeCode === 4401 && window.__algAuth) {
            window.__algAuth.redirectToLogin("/login");
          }
          return;
        }
        var wait = reconnectDelay;
        reconnectDelay = Math.min(reconnectDelay * 1.7, 15000);
        wsReconnectTimer = setTimeout(connectWs, wait);
      };

      ws.onerror = function() {
        try { ws.close(); } catch (e) {}
      };
    }

    connectWs();

    var tick = 0;
    var pollTimer = setInterval(function() {
      if (authStopped || document.hidden) return;
      tick++;
      if (!wsConnected || tick % 5 === 0) {
        syncInbox();
      }
    }, 4000);
    if (window.__algAuth) window.__algAuth.registerTimer(pollTimer);

    document.addEventListener("visibilitychange", function() {
      if (!document.hidden && !authStopped) {
        if (!wsConnected) connectWs();
        scheduleSync(100);
      }
    });

    var drawerBackdrop = document.getElementById("crmLeadBackdrop");
    var drawerBody = document.getElementById("crmLeadBody");
    var drawerTitle = document.getElementById("crmLeadTitle");
    var drawerSub = document.getElementById("crmLeadSub");
    var drawerClose = document.getElementById("crmLeadClose");
    var currentLeadId = null;

    function closeLeadDrawer() {
      if (drawerBackdrop) drawerBackdrop.classList.remove("open");
      currentLeadId = null;
    }

    if (drawerClose) drawerClose.addEventListener("click", closeLeadDrawer);
    if (drawerBackdrop) {
      drawerBackdrop.addEventListener("click", function(ev) {
        if (ev.target === drawerBackdrop) closeLeadDrawer();
      });
    }
    document.addEventListener("keydown", function(ev) {
      if (ev.key === "Escape") { closeLeadDrawer(); setMobileCtxOpen(false); }
    });

    function jumpToConversation(convKeyVal) {
      if (!convKeyVal) return false;
      var targetRow = document.querySelector('.conv-row[data-key="' + CSS.escape(convKeyVal) + '"]');
      if (!targetRow) {
        var phonePart = convKeyVal.split("::")[1] || "";
        if (phonePart) {
          var allRows = getRows();
          for (var i = 0; i < allRows.length; i++) {
            var k = allRows[i].getAttribute("data-key") || "";
            if (k.endsWith("::" + phonePart)) {
              targetRow = allRows[i];
              convKeyVal = k;
              break;
            }
          }
        }
      }
      if (targetRow) {
        activeChannel = "all";
        pills.forEach(function(p) { p.classList.toggle("active", p.getAttribute("data-filter") === "all"); });
        if (searchInp) searchInp.value = "";
        applyFilter();
        selectChatByKey(convKeyVal, true);
        targetRow.scrollIntoView({ behavior: "smooth", block: "nearest" });
        return true;
      }
      return false;
    }

    function renderLeadDrawer(payload) {
      var l = payload.lead || {};
      var team = payload.team || [];
      var statuses = payload.statuses || ["Nuevo", "Calificado", "En Seguimiento", "Propuesta Enviada", "Ganado", "Perdido"];
      var badgeInfo = CHANNEL_BADGES_JS[l.channel] || [l.channel || "canal", "var(--card-2)", "var(--text)"];
      var hMode = l.handler_mode || "ai";
      var hClass = hMode === "human" ? "lead-pill-human" : (hMode === "escalated" ? "lead-pill-escalated" : "lead-pill-ai");
      var hTitle = cleanSender(l.handler_badge || "Atendido por IA");
      var hDetail = l.handler_name || "";
      var convCh = l.conv_channel || l.channel || "whatsapp";
      var convPhone = l.conv_user_phone || l.user_phone || "";
      var targetKey = convKey(convCh, convPhone);

      if (drawerTitle) drawerTitle.textContent = l.client_name || "Detalle de Lead";
      if (drawerSub) drawerSub.textContent = (l.user_phone || "") + " · Creado: " + (l.created_at || "—");

      var funnelHtml = "<div style='font-size:12.5px;color:var(--muted);'>No inscrito en ningún embudo comercial.</div>";
      if (l.funnel) {
        var f = l.funnel;
        var fColors = {
          active: ["var(--brand-soft)", "var(--brand)", "Activo"],
          paused: ["var(--warning-soft)", "var(--warning)", "Pausado"],
          completed: ["var(--info-soft)", "var(--info)", "Completado"]
        };
        var fc = fColors[f.status] || ["var(--card-2)", "var(--muted)", f.status];
        funnelHtml =
          '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">' +
            '<strong style="font-size:13px;">' + esc(f.funnel_name) + '</strong>' +
            '<span class="badge" style="background:' + fc[0] + ';color:' + fc[1] + ';">' + esc(fc[2]) + ' · Paso ' + esc(f.current_step) + '</span>' +
          '</div>' +
          '<div style="font-size:12px;color:var(--muted);margin-top:6px;">' + esc(f.last_log || "En cola de ejecución") + '</div>';
      }

      var statusOpts = statuses.map(function(s) {
        return '<option value="' + esc(s) + '"' + (s === l.status ? " selected" : "") + '>' + esc(s) + '</option>';
      }).join("");
      var teamOpts = '<option value="">— Sin asignar —</option>' + team.map(function(m) {
        var sel = (l.assigned_user_id && Number(l.assigned_user_id) === Number(m.id)) ? " selected" : "";
        return '<option value="' + esc(m.id) + '"' + sel + '>' + esc(m.full_name) + ' (' + esc(m.role) + ')</option>';
      }).join("");

      var toggleBtnLabel = l.ai_paused ? "Devolver control" : "Tomar control humano";
      var toggleBtnCls = l.ai_paused ? "btn btn-primary" : "btn btn-ghost";
      var toggleAction = l.ai_paused ? "resume" : "takeover";
      var attrBlock = renderAttributionHtml(l);

      drawerBody.innerHTML =
        '<div class="crm-sec">' +
          '<div class="crm-sec-lbl">Atención en tiempo real</div>' +
          '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">' +
            '<span class="lead-pill ' + hClass + '" style="font-size:12px;padding:4px 10px;">' + esc(hTitle) + '</span>' +
            '<span class="badge" style="background:' + badgeInfo[1] + ';color:' + badgeInfo[2] + ';">' + esc(badgeInfo[0]) + '</span>' +
          '</div>' +
          '<div style="font-size:13px;margin-top:8px;color:var(--text);">Responsable actual: <strong>' + esc(hDetail || "Sin asignar") + '</strong></div>' +
          '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;">' +
            '<button type="button" id="crmGoConvBtn" class="btn btn-primary" style="flex:1;font-size:12px;">Ir a la conversación</button>' +
            '<button type="button" id="crmToggleAiBtn" data-action="' + toggleAction + '" class="' + toggleBtnCls + '" style="flex:1;font-size:12px;">' + toggleBtnLabel + '</button>' +
          '</div>' +
        '</div>' +
        '<div class="crm-sec">' +
          '<div class="crm-sec-lbl">Detalle comercial del lead</div>' +
          '<div style="font-size:12.5px;display:grid;gap:6px;">' +
            '<div><span style="color:var(--muted);">Interés:</span> <strong style="color:var(--brand);">' + esc(l.service_needed || "—") + '</strong></div>' +
            '<div><span style="color:var(--muted);">Resumen:</span><div style="margin-top:3px;color:var(--text);">' + esc(l.project_goal || "Sin resumen.") + '</div></div>' +
            '<div><span style="color:var(--muted);">Contacto:</span> ' + esc(l.user_phone || "—") + ' · <span style="color:var(--muted);">Fecha:</span> ' + esc(l.created_at || "—") + '</div>' +
            (attrBlock ? ('<div style="margin-top:4px;"><span style="color:var(--muted);font-size:11px;">Atribución de campaña:</span>' + attrBlock + '</div>') : '') +
          '</div>' +
        '</div>' +
        '<div class="crm-sec">' +
          '<div class="crm-sec-lbl">Embudo comercial</div>' +
          funnelHtml +
        '</div>' +
        '<form id="crmLeadForm" class="crm-sec" style="display:flex;flex-direction:column;gap:10px;">' +
          '<div class="crm-sec-lbl">Gestión CRM</div>' +
          '<div><label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Estado del lead</label>' +
            '<select id="crmLeadStatus" class="select">' + statusOpts + '</select></div>' +
          '<div><label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Asignar asesor</label>' +
            '<select id="crmLeadAssignee" class="select">' + teamOpts + '</select></div>' +
          '<div><label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Notas internas</label>' +
            '<textarea id="crmLeadNotes" class="textarea" rows="3" maxlength="2000" placeholder="Acuerdos, presupuesto, seguimiento...">' + esc(l.notes || "") + '</textarea></div>' +
          '<div id="crmSaveFeedback" style="font-size:12px;min-height:18px;"></div>' +
          '<button type="submit" class="btn btn-primary" style="width:100%;">Guardar ficha CRM</button>' +
        '</form>';

      var goBtn = document.getElementById("crmGoConvBtn");
      if (goBtn) {
        goBtn.addEventListener("click", function() {
          var found = jumpToConversation(targetKey);
          closeLeadDrawer();
          setMobileCtxOpen(false);
          if (found) {
            var inp = document.querySelector(".thread-pane.active input[name='reply_text']");
            if (inp) inp.focus();
          }
        });
      }

      var togBtn = document.getElementById("crmToggleAiBtn");
      if (togBtn) {
        togBtn.addEventListener("click", function() {
          var act = togBtn.getAttribute("data-action");
          var endpoint = act === "resume" ? "/api/v1/inbox/resume" : "/api/v1/inbox/takeover";
          togBtn.disabled = true;
          fetch(endpoint, {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ channel: convCh, user_phone: convPhone })
          })
            .then(function(r) { return r.ok ? r.json() : Promise.reject(); })
            .then(function() {
              loadLeadDetail(l.id, false);
              scheduleSync(100);
            })
            .catch(function() { togBtn.disabled = false; });
        });
      }

      var form = document.getElementById("crmLeadForm");
      if (form) {
        form.addEventListener("submit", function(ev) {
          ev.preventDefault();
          var fb = document.getElementById("crmSaveFeedback");
          var rawUid = document.getElementById("crmLeadAssignee").value;
          var bodyObj = {
            status: document.getElementById("crmLeadStatus").value,
            notes: document.getElementById("crmLeadNotes").value,
            assigned_user_id: rawUid ? Number(rawUid) : null
          };
          if (fb) { fb.style.color = "var(--muted)"; fb.textContent = "Guardando..."; }
          fetch("/api/v1/leads/" + encodeURIComponent(l.id), {
            method: "PATCH",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(bodyObj)
          })
            .then(function(r) { return r.ok ? r.json() : Promise.reject(); })
            .then(function() {
              if (fb) { fb.style.color = "var(--brand)"; fb.textContent = "Ficha CRM guardada correctamente."; }
              scheduleSync(100);
            })
            .catch(function() {
              if (fb) { fb.style.color = "var(--danger)"; fb.textContent = "No se pudo guardar la ficha."; }
            });
        });
      }
    }

    function loadLeadDetail(leadId, openNow) {
      currentLeadId = leadId;
      if (openNow && drawerBackdrop) {
        setMobileCtxOpen(false);
        drawerBackdrop.classList.add("open");
        if (drawerBody) drawerBody.innerHTML = "<div style='color:var(--muted);font-size:13px;padding:12px;'>Cargando ficha del lead...</div>";
      }
      fetch("/api/v1/leads/" + encodeURIComponent(leadId), { cache: "no-store", credentials: "same-origin" })
        .then(function(r) { return r.ok ? r.json() : Promise.reject(); })
        .then(function(payload) { renderLeadDrawer(payload); })
        .catch(function() {
          if (drawerBody) drawerBody.innerHTML = "<div style='color:var(--danger);font-size:13px;'>No se pudo cargar el detalle de este lead.</div>";
        });
    }

    document.addEventListener("click", function(ev) {
      var card = ev.target && ev.target.closest ? ev.target.closest(".lead-card") : null;
      if (!card) return;
      var lid = card.getAttribute("data-lead-id");
      if (!lid) return;
      if (card.getAttribute("data-is-global") === "1") {
        jumpToConversation(card.getAttribute("data-conv-key") || "");
      }
      loadLeadDetail(lid, true);
    });
  })();
</script>
"""

AVATAR_RESIZE_JS = """
<script>
  (function() {
    document.querySelectorAll("[data-img-resize]").forEach(function(inp) {
      var targetId = inp.getAttribute("data-img-resize");
      var previewId = inp.getAttribute("data-img-preview");
      inp.addEventListener("change", function() {
        var file = inp.files && inp.files[0];
        if (!file) return;
        var reader = new FileReader();
        reader.onload = function(ev) {
          var img = new Image();
          img.onload = function() {
            var maxSide = 256;
            var w = img.width, h = img.height;
            if (w > maxSide || h > maxSide) {
              var scale = Math.min(maxSide / w, maxSide / h);
              w = Math.max(1, Math.round(w * scale));
              h = Math.max(1, Math.round(h * scale));
            }
            var canvas = document.createElement("canvas");
            canvas.width = w;
            canvas.height = h;
            canvas.getContext("2d").drawImage(img, 0, 0, w, h);
            var out = canvas.toDataURL("image/jpeg", 0.85);
            var hid = document.getElementById(targetId);
            if (hid) hid.value = out;
            var prev = document.getElementById(previewId);
            if (prev) {
              if (prev.tagName === "IMG") { prev.src = out; }
              else { prev.innerHTML = '<img class="avatar-img lg" src="' + out + '" alt="Vista previa">'; }
            }
          };
          img.src = ev.target.result;
        };
        reader.readAsDataURL(file);
      });
    });
  })();
</script>
"""


def _make_session_token(
    user_id: int, tenant_id: str, email: str, session_version: int = 1
) -> str:
    try:
        return create_session_token(user_id, tenant_id, email, int(session_version))
    except TypeError:
        return create_session_token(user_id, tenant_id, email)


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_production_secrets()
    await init_redis()
    await init_db()
    await init_http_client()
    await inbox_hub.start()
    yield
    await inbox_hub.stop()
    await close_http_client()
    await close_db()
    await close_redis()


app = FastAPI(
    title="Algorithm Soluciones — Growth OS | Operación Comercial y CRM",
    version="12.2.0",
    debug=DEBUG,
    docs_url="/docs" if (DEBUG_DOCS and not IS_PRODUCTION) else None,
    redoc_url=None,
    openapi_url="/openapi.json" if (DEBUG_DOCS and not IS_PRODUCTION) else None,
    lifespan=lifespan,
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

app.include_router(public_landing_router)
app.include_router(billing_router)
app.include_router(growth_flows_router)
app.include_router(inventory_router)
app.include_router(orders_router)
app.include_router(api_v1_router)


@app.exception_handler(SubscriptionRequiredError)
async def subscription_required_handler(request: Request, exc: SubscriptionRequiredError):
    msg = (
        f"Plan activo requerido para usar {exc.feature_label}. "
        "Activa tu suscripción o solicita la Configuración Inicial Llave en Mano."
    )
    accept = (request.headers.get("accept") or "").lower()
    if request.url.path.startswith("/api/") or ("application/json" in accept and "text/html" not in accept):
        return Response(
            content=json.dumps({"detail": msg, "code": "subscription_required"}, ensure_ascii=False),
            status_code=402,
            media_type="application/json",
        )
    return RedirectResponse(url=f"/billing?error={quote(msg)}", status_code=303)


@app.exception_handler(PermissionDeniedError)
async def permission_denied_handler(request: Request, exc: PermissionDeniedError):
    if request.method != "GET":
        return Response(content="No tienes permisos suficientes para esta acción.", status_code=403)
    body = f"""
    <div class="card" style="max-width:540px;margin:40px auto;text-align:center;padding:36px 26px;">
      <div style="width:48px;height:48px;border-radius:12px;margin:0 auto 14px;display:grid;place-items:center;background:var(--danger-soft);color:var(--danger);">{UI_ICONS["lock"]}</div>
      <h2 style="margin:0 0 8px;">Acceso restringido por tu rol</h2>
      <p style="color:var(--muted);font-size:14px;margin:0 0 20px;">
        Esta sección está reservada para un nivel de privilegio superior (Dueño o Administrador).
      </p>
      <a href="/inbox" class="btn btn-primary">Volver a Inbox & CRM</a>
    </div>
    """
    return HTMLResponse(content=_shell(exc.tenant, "inbox", "Acceso Restringido", body), status_code=403)


_WIDGET_PATHS = {"/widget.js", "/api/widget/chat"}
_PUBLIC_CACHEABLE_PREFIXES = ("/static/",)
_HEALTH_PATHS = {"/health", "/healthz"}
_LEGAL_STATIC_PATHS = frozenset({"/privacidad", "/terminos", "/eliminacion-de-datos"})
_LEGAL_CSP_HEADER = (
    "default-src 'none'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "font-src 'self'; "
    "base-uri 'none'; "
    "form-action 'none'; "
    "frame-ancestors 'none'"
)
_LEGAL_DIR = Path(__file__).resolve().parent.parent / "legal"
_LEGAL_STATIC_HTML: dict[str, str] = {
    "/privacidad": (_LEGAL_DIR / "privacidad.html").read_text(encoding="utf-8"),
    "/terminos": (_LEGAL_DIR / "terminos.html").read_text(encoding="utf-8"),
    "/eliminacion-de-datos": (_LEGAL_DIR / "eliminacion-de-datos.html").read_text(encoding="utf-8"),
}
_NO_STORE_HEADER = "no-store, no-cache, must-revalidate, private, max-age=0"


def _append_vary(headers, token: str) -> None:
    existing = headers.get("Vary") or ""
    parts = [p.strip() for p in existing.split(",") if p.strip()]
    if not any(p.lower() == token.lower() for p in parts):
        parts.append(token)
        headers["Vary"] = ", ".join(parts)


@app.exception_handler(UnauthenticatedRedirectError)
async def unauthenticated_redirect_handler(request: Request, exc: UnauthenticatedRedirectError):
    resp = RedirectResponse(url=exc.location, status_code=303)
    if exc.clear_cookies:
        clear_auth_cookies(resp)
    return resp


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    path = request.url.path or "/"
    origin = (request.headers.get("origin") or "").strip().rstrip("/").lower()
    is_widget = path in _WIDGET_PATHS
    is_static = any(path.startswith(pfx) for pfx in _PUBLIC_CACHEABLE_PREFIXES)
    is_health = path in _HEALTH_PATHS
    is_legal = path in _LEGAL_STATIC_PATHS

    # Strict CORS preflight for non-widget routes
    if not is_widget and request.method == "OPTIONS" and origin:
        if origin in CORS_ALLOWED_ORIGINS:
            return Response(
                status_code=204,
                headers={
                    "Access-Control-Allow-Origin": origin,
                    "Access-Control-Allow-Credentials": "true",
                    "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
                    "Access-Control-Allow-Headers": "Content-Type, Authorization, X-CSRF-Token",
                    "Vary": "Origin",
                },
            )
        return Response(status_code=403, content="CORS origin not allowed")

    response = await call_next(request)
    if "server" in response.headers:
        del response.headers["server"]
    if "x-powered-by" in response.headers:
        del response.headers["x-powered-by"]

    if is_widget:
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if IS_PRODUCTION:
            response.headers["Strict-Transport-Security"] = (
                "max-age=31536000; includeSubDomains; preload"
            )
        return response

    if origin and origin in CORS_ALLOWED_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        _append_vary(response.headers, "Origin")

    if is_legal:
        response.headers["Content-Security-Policy"] = _LEGAL_CSP_HEADER
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Cache-Control"] = "public, max-age=3600"
        if IS_PRODUCTION:
            response.headers["Strict-Transport-Security"] = (
                "max-age=31536000; includeSubDomains; preload"
            )
        return response

    if is_static:
        response.headers.setdefault("Cache-Control", "public, max-age=86400, must-revalidate")
    elif not is_health:
        response.headers["Cache-Control"] = _NO_STORE_HEADER
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        _append_vary(response.headers, "Cookie")

    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = (
        "geolocation=(), microphone=(), camera=(), payment=(), usb=()"
    )
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "connect-src 'self' ws: wss: https://accounts.google.com; "
        "img-src 'self' https: data:; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "script-src 'self' 'unsafe-inline' https://accounts.google.com; "
        "form-action 'self' https://accounts.google.com https://checkout.stripe.com https://billing.stripe.com; "
        "base-uri 'self'; "
        "object-src 'none'; "
        "frame-ancestors 'none';"
    )
    if IS_PRODUCTION:
        response.headers["Strict-Transport-Security"] = (
            "max-age=31536000; includeSubDomains; preload"
        )
    return response


def _base_url(request: Request) -> str:
    return APP_BASE_URL if IS_PRODUCTION else str(request.base_url).rstrip("/")


def verify_meta_signature(
    raw_body: bytes,
    signature_header: str | None,
    secret_override: str | None = None,
) -> bool:
    if secret_override is not None:
        clean_secret = (secret_override or "").strip()
        if not clean_secret:
            return False
        if not signature_header or not signature_header.startswith("sha256="):
            return False
        expected = hmac.new(clean_secret.encode(), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(signature_header.split("=", 1)[1], expected)
    if not APP_SECRET:
        return (not IS_PRODUCTION) and ALLOW_INSECURE_WEBHOOK
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(APP_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature_header.split("=", 1)[1], expected)


def _set_auth_cookie(response: RedirectResponse, token: str, jti: str = "") -> None:
    set_session_cookies(response, token, jti)


def _clear_invite_cookie(response: Response) -> None:
    response.delete_cookie(
        key=INVITE_OAUTH_COOKIE,
        path="/",
        secure=IS_PRODUCTION,
        httponly=True,
        samesite="lax",
    )


async def _issue_session_on_response(
    request: Request,
    response: RedirectResponse,
    user_id: int,
    tenant_id: str,
    email: str,
    session_version: int = 1,
) -> str:
    token = _make_session_token(user_id, tenant_id, email, int(session_version))
    jti = get_session_jti(verify_session_token(token), token)
    await register_user_session(
        jti=jti,
        user_id=int(user_id),
        tenant_id=tenant_id,
        ip_address=_get_client_ip(request),
        user_agent=request.headers.get("user-agent", ""),
    )
    _set_auth_cookie(response, token, jti)
    return jti


# --- Health & Legal (Public Landing "/" lives in app.modules.public_landing) ---
@app.api_route("/healthz", methods=["GET", "HEAD"])
async def healthz_check():
    return {"status": "ok"}


@app.api_route("/health", methods=["GET", "HEAD"])
async def health_check():
    return {"status": "ok"}


@app.get("/privacidad", response_class=HTMLResponse)
async def privacy_policy_page():
    return HTMLResponse(content=_LEGAL_STATIC_HTML["/privacidad"])


@app.get("/terminos", response_class=HTMLResponse)
async def terms_of_service_page():
    return HTMLResponse(content=_LEGAL_STATIC_HTML["/terminos"])


@app.get("/eliminacion-de-datos", response_class=HTMLResponse)
async def data_deletion_page():
    return HTMLResponse(content=_LEGAL_STATIC_HTML["/eliminacion-de-datos"])


# --- Authentication: Local, Strong Passwords, Google OAuth 2.0 & Invites ---
@app.get("/login", response_class=HTMLResponse)
async def login_page(
    request: Request,
    error: str = Query(""),
    info: str = Query(""),
    next: str = Query(""),
    logged_out: str = Query(""),
):
    safe_next = sanitize_next_url(next)
    if logged_out != "1" and request.cookies.get(COOKIE_NAME):
        active_tenant = await resolve_session_tenant(request.cookies.get(COOKIE_NAME, ""))
        if active_tenant:
            if not active_tenant.get("onboarding_completed", False):
                return RedirectResponse(url="/onboarding", status_code=303)
            return RedirectResponse(url=safe_next or "/inbox", status_code=303)

    display_info = info
    if not display_info and logged_out == "1":
        display_info = "Sesión cerrada correctamente."

    google_href = f"/auth/google?next={quote(safe_next, safe='/?=&')}" if safe_next else "/auth/google"
    next_hidden = (
        f'<input type="hidden" name="next" value="{html.escape(safe_next, quote=True)}">'
        if safe_next
        else ""
    )
    card_html = f"""
      <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.1em;color:var(--brand);margin-bottom:6px;">Bienvenido</div>
      <h2 style="margin:0 0 6px;font-size:24px;">Inicia sesión</h2>
      <p style="color:var(--muted);font-size:13.5px;margin:0 0 18px;">Accede al panel operativo de tu empresa como Dueño, Administrador o Agente.</p>
      {_notice_box(error, "err")}{_notice_box(display_info, "ok")}

      <a href="{google_href}" class="btn auth-google-btn">
        {GOOGLE_SVG}<span>Continuar con Google</span>
      </a>

      <div class="auth-divider"><span></span><span>o ingresa con tu correo</span><span></span></div>

      <form method="post" action="/login" style="display:flex;flex-direction:column;gap:12px;">
        {next_hidden}
        <div>
          <label style="display:block;font-size:12px;font-weight:600;color:var(--muted);margin-bottom:5px;">Correo electrónico</label>
          <input class="input" type="email" name="email" autocomplete="email" placeholder="tu@empresa.com" required>
        </div>
        <div>
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:5px;">
            <label style="font-size:12px;font-weight:600;color:var(--muted);">Contraseña</label>
            <a href="/forgot-password" style="font-size:12px;color:var(--brand);text-decoration:none;font-weight:600;">¿La olvidaste?</a>
          </div>
          {password_input_html("password", placeholder="••••••••", autocomplete="current-password", required=True)}
        </div>
        <button type="submit" class="btn btn-primary" style="width:100%;min-height:44px;margin-top:4px;">Entrar a Growth OS</button>
      </form>
      <p style="margin:18px 0 0;font-size:13px;color:var(--muted);text-align:center;">
        ¿Aún no tienes cuenta? <a href="/signup" style="color:var(--brand);font-weight:700;text-decoration:none;">Registra tu empresa</a>
      </p>
      <footer style="margin-top:20px;padding-top:14px;border-top:1px solid var(--border);display:flex;justify-content:center;flex-wrap:wrap;gap:10px 14px;font-size:11.5px;color:var(--muted);">
        <a href="/privacidad" style="color:var(--muted);text-decoration:none;">Política de Privacidad</a>
        <span aria-hidden="true">·</span>
        <a href="/terminos" style="color:var(--muted);text-decoration:none;">Condiciones del Servicio</a>
        <span aria-hidden="true">·</span>
        <a href="/eliminacion-de-datos" style="color:var(--muted);text-decoration:none;">Eliminación de Datos</a>
      </footer>
    """
    resp = HTMLResponse(content=render_auth_shell("Iniciar sesión", card_html))
    if logged_out == "1" and request.cookies.get(COOKIE_NAME):
        clear_auth_cookies(resp)
    return resp


@app.post("/login")
async def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    next: str = Form(""),
):
    verify_same_origin(request)
    safe_next = sanitize_next_url(next)
    next_qs = f"&next={quote(safe_next, safe='/?=&')}" if safe_next else ""
    client_ip = _get_client_ip(request)
    clean_email = email.strip().lower()
    brute_key = f"{client_ip}:{clean_email}"
    ok_rl, _ = await check_rate_limit(f"auth:login:{client_ip}", max_requests=20, window_seconds=300)
    if not ok_rl or await is_login_blocked(client_ip) or await is_login_blocked(brute_key):
        return RedirectResponse(url=f"/login?error=Demasiados+intentos.+Espera+15+minutos+por+seguridad{next_qs}", status_code=303)

    user = await get_user_by_email(clean_email)
    if not user or not verify_password(password, user["password_hash"]):
        await record_failed_login(client_ip)
        await record_failed_login(brute_key)
        await log_security_event(
            "auth.login_failed",
            tenant_id=user["tenant_id"] if user else "",
            actor_type="user",
            actor_id=str(user["id"]) if user else "",
            actor_label=clean_email,
            entity_type="auth",
            ip_address=client_ip,
            details={"channel": "web_form", "reason": "invalid_credentials"},
        )
        return RedirectResponse(url=f"/login?error=Correo+o+contraseña+incorrectos{next_qs}", status_code=303)

    if not user.get("is_active", True):
        return RedirectResponse(
            url="/login?error=Tu+cuenta+fue+desactivada+por+la+empresa", status_code=303
        )

    await clear_failed_logins(client_ip)
    await clear_failed_logins(brute_key)
    tenant_row = await get_tenant_by_id(user["tenant_id"])
    dest = (
        (safe_next or "/inbox")
        if (tenant_row and tenant_row.get("onboarding_completed"))
        else "/onboarding"
    )
    resp = RedirectResponse(url=dest, status_code=303)
    await _issue_session_on_response(
        request, resp, user["id"], user["tenant_id"], user["email"], int(user.get("session_version", 1))
    )
    return resp


@app.get("/signup", response_class=HTMLResponse)
async def signup_page(
    request: Request,
    error: str = Query(""),
    plan: str = Query(""),
    billing: str = Query(""),
):
    if request.cookies.get(COOKIE_NAME):
        active_tenant = await resolve_session_tenant(request.cookies.get(COOKIE_NAME, ""))
        if active_tenant:
            dest = "/inbox" if active_tenant.get("onboarding_completed", False) else "/onboarding"
            return RedirectResponse(url=dest, status_code=303)

    plan_key = plan.strip().lower()
    billing_txt = " · Anual (-16 %)" if billing.strip().lower() == "annual" else ""
    plan_suffix = " · Sin cobro hoy" if FREE_TRIAL_DAYS > 0 else " · Activación inmediata"
    default_badge_txt = (
        f"Periodo inicial de {FREE_TRIAL_DAYS} días"
        if FREE_TRIAL_DAYS > 0
        else "Activación inmediata · Planes flexibles sin permanencia"
    )
    plan_badge = (
        f"<div class='badge' style='background:var(--brand-soft);color:var(--brand);border-color:var(--brand-border);margin-bottom:14px;'>"
        f"Plan seleccionado: {html.escape(PLAN_LABELS[plan_key])}{html.escape(billing_txt)}{plan_suffix}</div>"
        if plan_key in PLAN_LABELS
        else f"<div class='badge' style='background:var(--brand-soft);color:var(--brand);border-color:var(--brand-border);margin-bottom:14px;'>{default_badge_txt}</div>"
    )
    card_html = f"""
      <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.1em;color:var(--brand);margin-bottom:6px;">Alta empresarial</div>
      <h2 style="margin:0 0 6px;font-size:24px;">Crea tu cuenta</h2>
      <p style="color:var(--muted);font-size:13px;margin:0 0 14px;">Quedarás como Dueño principal para invitar administradores y vendedores.</p>
      {plan_badge}{_notice_box(error, "err")}

      <a href="/auth/google" class="btn auth-google-btn">
        {GOOGLE_SVG}<span>Continuar con Google</span>
      </a>

      <div class="auth-divider"><span></span><span>o regístrate con tu correo</span><span></span></div>

      <form method="post" action="/signup" style="display:flex;flex-direction:column;gap:10px;">
        <input class="input" type="text" name="company_name" placeholder="Nombre de tu empresa o tienda" required maxlength="80">
        <input class="input" type="text" name="full_name" placeholder="Tu nombre completo (Dueño)" required maxlength="80">
        <input class="input" type="text" name="website" placeholder="Sitio web o tienda Shopify (opcional)" maxlength="120">
        <input class="input" type="email" name="email" autocomplete="email" placeholder="Correo electrónico corporativo" required>
        {password_input_html("password", placeholder="Contraseña segura", autocomplete="new-password", required=True, minlength=8, pw_check_id="signupPwRules")}
        {password_checklist_html("signupPwRules")}
        <button type="submit" class="btn btn-primary" style="width:100%;min-height:44px;">Crear cuenta empresarial</button>
      </form>
      <p style="margin:18px 0 0;font-size:13px;color:var(--muted);text-align:center;">
        ¿Ya tienes cuenta? <a href="/login" style="color:var(--brand);font-weight:700;text-decoration:none;">Inicia sesión</a>
      </p>
    """
    return render_auth_shell("Crear cuenta", card_html, PASSWORD_CHECKLIST_JS)


@app.post("/signup")
async def signup_submit(
    request: Request,
    company_name: str = Form(...),
    full_name: str = Form(""),
    website: str = Form(""),
    email: str = Form(...),
    password: str = Form(...),
):
    verify_same_origin(request)
    client_ip = _get_client_ip(request)
    ok_rl, _ = await check_rate_limit(f"auth:signup:{client_ip}", max_requests=10, window_seconds=900)
    if not ok_rl:
        return RedirectResponse(
            url="/signup?error=Demasiados+intentos+de+registro.+Intenta+en+15+minutos",
            status_code=303,
        )
    ok_pw, err_pw = validate_strong_password(password)
    if not ok_pw:
        return RedirectResponse(url=f"/signup?error={quote(err_pw)}", status_code=303)
    if await get_user_by_email(email):
        return RedirectResponse(url="/signup?error=Ese+correo+ya+está+registrado", status_code=303)

    tenant_id, user_id = await register_tenant_and_owner(
        company_name=company_name,
        email=email,
        password=password,
        website=website,
        plan_tier="none",
        subscription_status="inactive",
        onboarding_completed=False,
        full_name=full_name,
    )
    resp = RedirectResponse(url="/onboarding", status_code=303)
    await _issue_session_on_response(
        request, resp, user_id, tenant_id, email.strip().lower(), 1
    )
    return resp


@app.get("/auth/google")
async def google_oauth_start(
    request: Request, invite: str = Query(""), next: str = Query("")
):
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        return RedirectResponse(
            url="/login?error=El+acceso+con+Google+aún+no+está+habilitado+en+este+servidor",
            status_code=303,
        )
    if invite and not await get_valid_invite_by_token(invite):
        return RedirectResponse(url="/login?error=La+invitación+caducó+o+no+es+válida", status_code=303)

    safe_next = sanitize_next_url(next)
    state = secrets.token_urlsafe(24)
    await store_oauth_state(state, next_url=safe_next)
    redirect_uri = f"{_base_url(request)}/auth/google/callback"
    params = urlencode(
        {
            "client_id": GOOGLE_CLIENT_ID,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "access_type": "online",
            "prompt": "select_account",
        }
    )
    resp = RedirectResponse(url=f"https://accounts.google.com/o/oauth2/v2/auth?{params}", status_code=302)
    if invite:
        resp.set_cookie(
            key=INVITE_OAUTH_COOKIE,
            value=invite,
            path="/",
            httponly=True,
            secure=IS_PRODUCTION,
            samesite="lax",
            max_age=600,
        )
    else:
        _clear_invite_cookie(resp)
    return resp


@app.get("/auth/google/callback")
async def google_oauth_callback(
    request: Request, code: str = Query(""), state: str = Query(""), error: str = Query("")
):
    invite_tok = request.cookies.get(INVITE_OAUTH_COOKIE, "")
    state_ok, next_url = (False, "") if (error or not code) else await consume_oauth_state_with_meta(state)
    if error or not code or not state_ok:
        # Si el navegador volvió con "Atrás" a un callback OAuth ya consumido y la sesión sigue activa,
        # redirigir limpio al destino real sin generar bucle ni mostrar error falso.
        if not error and request.cookies.get(COOKIE_NAME):
            active_tenant = await resolve_session_tenant(request.cookies.get(COOKIE_NAME, ""))
            if active_tenant:
                dest = "/inbox" if active_tenant.get("onboarding_completed") else "/onboarding"
                resp = RedirectResponse(url=dest, status_code=303)
                _clear_invite_cookie(resp)
                return resp
        resp = RedirectResponse(
            url="/login?error=Autenticación+con+Google+cancelada+o+inválida", status_code=303
        )
        _clear_invite_cookie(resp)
        return resp

    safe_next = sanitize_next_url(next_url)
    redirect_uri = f"{_base_url(request)}/auth/google/callback"
    async with httpx.AsyncClient(timeout=10.0) as client:
        tok_res = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": GOOGLE_CLIENT_ID,
                "client_secret": GOOGLE_CLIENT_SECRET,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        if tok_res.status_code >= 400:
            resp = RedirectResponse(url="/login?error=Error+verificando+token+de+Google", status_code=303)
            _clear_invite_cookie(resp)
            return resp
        access_token = tok_res.json().get("access_token", "")
        info_res = await client.get(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if info_res.status_code >= 400:
            resp = RedirectResponse(url="/login?error=No+se+pudo+obtener+el+perfil+de+Google", status_code=303)
            _clear_invite_cookie(resp)
            return resp
        profile = info_res.json()

    email = (profile.get("email") or "").strip().lower()
    if not email or not profile.get("email_verified"):
        resp = RedirectResponse(url="/login?error=Correo+de+Google+no+verificado", status_code=303)
        _clear_invite_cookie(resp)
        return resp

    google_name = str(profile.get("name") or "")[:80]
    google_pic = str(profile.get("picture") or "")

    if invite_tok:
        inv = await get_valid_invite_by_token(invite_tok)
        if not inv or inv["email"].strip().lower() != email:
            resp = RedirectResponse(
                url="/login?error=Debes+usar+la+cuenta+de+Google+asignada+en+tu+invitación",
                status_code=303,
            )
            _clear_invite_cookie(resp)
            return resp
        existing = await get_user_by_email(email)
        if existing:
            if existing["tenant_id"] != inv["tenant_id"]:
                resp = RedirectResponse(url="/login?error=Ese+correo+ya+pertenece+a+otra+empresa", status_code=303)
                _clear_invite_cookie(resp)
                return resp
            tenant_id, user_id, sv = existing["tenant_id"], existing["id"], int(existing.get("session_version", 1))
        else:
            accepted = await accept_team_invite(
                raw_token=invite_tok,
                full_name=google_name or inv["full_name"],
                password=secrets.token_urlsafe(32),
                auth_provider="google",
                avatar_url=google_pic,
            )
            if not accepted:
                resp = RedirectResponse(url="/login?error=Invitación+ya+utilizada+o+expirada", status_code=303)
                _clear_invite_cookie(resp)
                return resp
            tenant_id, user_id, _ = accepted
            sv = 1
        resp = RedirectResponse(url="/inbox", status_code=303)
        _clear_invite_cookie(resp)
        await _issue_session_on_response(request, resp, user_id, tenant_id, email, sv)
        return resp

    user = await get_user_by_email(email)
    if user:
        if not user.get("is_active", True):
            resp = RedirectResponse(url="/login?error=Tu+cuenta+fue+desactivada+por+la+empresa", status_code=303)
            _clear_invite_cookie(resp)
            return resp
        if not user.get("full_name") or not user.get("avatar_url"):
            await update_user_profile(
                user["id"],
                user.get("full_name") or google_name or email.split("@")[0].title(),
                user.get("avatar_url") or google_pic,
            )
        tenant_id, user_id, sv = user["tenant_id"], user["id"], int(user.get("session_version", 1))
        tenant_row = await get_tenant_by_id(tenant_id)
        dest = (
            (safe_next or "/inbox")
            if (tenant_row and tenant_row.get("onboarding_completed"))
            else "/onboarding"
        )
    else:
        company_guess = (google_name or email.split("@")[0]).title() + " Workspace"
        tenant_id, user_id = await register_tenant_and_owner(
            company_name=company_guess,
            email=email,
            password=secrets.token_urlsafe(32),
            auth_provider="google",
            plan_tier="none",
            subscription_status="inactive",
            onboarding_completed=False,
            full_name=google_name,
            avatar_url=google_pic,
        )
        sv = 1
        dest = "/onboarding"

    resp = RedirectResponse(url=dest, status_code=303)
    _clear_invite_cookie(resp)
    await _issue_session_on_response(request, resp, user_id, tenant_id, email, sv)
    return resp


# --- Employee Invite Onboarding (/invite) ---
@app.get("/invite", response_class=HTMLResponse)
async def invite_page(token: str = Query(""), error: str = Query("")):
    inv = await get_valid_invite_by_token(token)
    if not inv:
        expired_html = """
          <div style="text-align:center;padding:8px 0;">
            <h2 style="margin:0 0 8px;">Enlace expirado o inválido</h2>
            <p style="color:var(--muted);font-size:13.5px;margin:0 0 20px;">Pide a tu empresa una nueva invitación desde <strong>Equipo y Accesos</strong>.</p>
            <a href="/login" class="btn btn-primary" style="width:100%;">Ir a iniciar sesión</a>
          </div>
        """
        return render_auth_shell("Invitación inválida", expired_html)

    role_label = ROLE_LABELS.get(normalize_role(inv["role"]), "Agente")
    safe_logo = safe_avatar_src(inv.get("company_logo_url", ""))
    logo_block = (
        f'<img class="avatar-img lg" style="margin:0 auto 12px;display:block;" src="{html.escape(safe_logo, quote=True)}" alt="Logo">'
        if safe_logo
        else ""
    )
    card_html = f"""
      {logo_block}
      <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.1em;color:var(--brand);margin-bottom:6px;text-align:center;">Invitación de equipo</div>
      <h2 style="margin:0 0 6px;text-align:center;">Únete a {html.escape(inv['company_name'])}</h2>
      <p style="color:var(--muted);font-size:13px;text-align:center;margin:0 0 18px;">
        Correo asignado: <strong>{html.escape(inv['email'])}</strong> · Rol: <strong>{html.escape(role_label)}</strong>
      </p>
      {_notice_box(error, "err")}

      <a href="/auth/google?invite={quote(token)}" class="btn auth-google-btn">
        {GOOGLE_SVG}<span>Continuar con Google</span>
      </a>

      <div class="auth-divider"><span></span><span>o define tu contraseña</span><span></span></div>

      <form method="post" action="/invite" style="display:flex;flex-direction:column;gap:11px;">
        <input type="hidden" name="token" value="{html.escape(token)}">
        <input class="input" type="text" name="full_name" value="{html.escape(inv['full_name'])}" placeholder="Tu nombre completo" required maxlength="80">
        {password_input_html("password", placeholder="Crea una contraseña segura", autocomplete="new-password", required=True, minlength=8, pw_check_id="invPwRules")}
        {password_checklist_html("invPwRules")}
        <button type="submit" class="btn btn-primary" style="width:100%;min-height:44px;">Activar mi perfil</button>
      </form>
    """
    return render_auth_shell(f"Activar perfil — {inv['company_name']}", card_html, PASSWORD_CHECKLIST_JS)


@app.post("/invite")
async def invite_submit(
    request: Request,
    token: str = Form(...),
    full_name: str = Form(...),
    password: str = Form(...),
):
    verify_same_origin(request)
    ok_pw, err_pw = validate_strong_password(password)
    if not ok_pw:
        return RedirectResponse(url=f"/invite?token={quote(token)}&error={quote(err_pw)}", status_code=303)
    inv = await get_valid_invite_by_token(token)
    if not inv:
        return RedirectResponse(url="/login?error=La+invitación+expiró+o+ya+fue+usada", status_code=303)
    if await get_user_by_email(inv["email"]):
        return RedirectResponse(url="/login?error=Ese+correo+ya+tiene+una+cuenta+activa", status_code=303)

    accepted = await accept_team_invite(
        raw_token=token, full_name=full_name, password=password, auth_provider="local"
    )
    if not accepted:
        return RedirectResponse(url="/login?error=La+invitación+ya+fue+utilizada", status_code=303)

    tenant_id, user_id, email = accepted
    resp = RedirectResponse(url="/inbox", status_code=303)
    await _issue_session_on_response(request, resp, user_id, tenant_id, email, 1)
    return resp


@app.get("/forgot-password", response_class=HTMLResponse)
async def forgot_password_page(sent: str = Query("")):
    msg_box = (
        _notice_box("Si el correo existe, enviamos un enlace seguro para restablecer tu contraseña (válido 30 min).", "ok")
        if sent
        else ""
    )
    card_html = f"""
      <a href="/login" style="font-size:12.5px;color:var(--muted);text-decoration:none;font-weight:600;">← Volver a iniciar sesión</a>
      <h2 style="margin:12px 0 6px;font-size:23px;">Recuperar contraseña</h2>
      <p style="color:var(--muted);font-size:13.5px;margin:0 0 18px;">Te enviaremos un enlace cifrado de un solo uso a tu correo corporativo.</p>
      {msg_box}
      <form method="post" action="/forgot-password" style="display:flex;flex-direction:column;gap:12px;">
        <input class="input" type="email" name="email" autocomplete="email" placeholder="Correo electrónico registrado" required>
        <button type="submit" class="btn btn-primary" style="width:100%;min-height:44px;">Enviar enlace de recuperación</button>
      </form>
    """
    return render_auth_shell("Recuperar contraseña", card_html)


@app.post("/forgot-password")
async def forgot_password_submit(request: Request, email: str = Form(...)):
    verify_same_origin(request)
    client_ip = _get_client_ip(request)
    clean_email = email.strip().lower()
    ok_ip, _ = await check_rate_limit(f"auth:forgot:{client_ip}", max_requests=10, window_seconds=900)
    ok_em, _ = await check_rate_limit(f"auth:forgot_email:{clean_email}", max_requests=3, window_seconds=900)
    if not ok_ip or not ok_em:
        return RedirectResponse(url="/forgot-password?sent=1", status_code=303)
    user = await get_user_by_email(clean_email)
    if user and user.get("is_active", True):
        token = create_password_reset_token(user["id"], user["email"], user["password_hash"])
        reset_link = f"{_base_url(request)}/reset-password?token={token}"
        body = (
            f"Recibimos una solicitud para restablecer tu contraseña.\n\n"
            f"Abre este enlace (caduca en 30 minutos):\n{reset_link}"
        )
        await send_commercial_email(user["email"], "Restablecer contraseña — Algorithm Operations AI", body)
    return RedirectResponse(url="/forgot-password?sent=1", status_code=303)


@app.get("/reset-password", response_class=HTMLResponse)
async def reset_password_page(token: str = Query(""), error: str = Query("")):
    card_html = f"""
      <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.1em;color:var(--brand);margin-bottom:6px;">Seguridad de acceso</div>
      <h2 style="margin:0 0 6px;font-size:23px;">Define tu nueva contraseña</h2>
      <p style="color:var(--muted);font-size:13.5px;margin:0 0 18px;">Usa al menos 8 caracteres combinando mayúsculas, números y símbolos.</p>
      {_notice_box(error, "err")}
      <form method="post" action="/reset-password" style="display:flex;flex-direction:column;gap:12px;">
        <input type="hidden" name="token" value="{html.escape(token)}">
        {password_input_html("new_password", placeholder="Nueva contraseña segura", autocomplete="new-password", required=True, minlength=8, pw_check_id="rstPwRules")}
        {password_checklist_html("rstPwRules")}
        <button type="submit" class="btn btn-primary" style="width:100%;min-height:44px;">Guardar nueva contraseña</button>
      </form>
    """
    return render_auth_shell("Nueva contraseña", card_html, PASSWORD_CHECKLIST_JS)


@app.post("/reset-password")
async def reset_password_submit(
    request: Request, token: str = Form(...), new_password: str = Form(...)
):
    verify_same_origin(request)
    client_ip = _get_client_ip(request)
    ok_rl, _ = await check_rate_limit(f"auth:reset:{client_ip}", max_requests=10, window_seconds=900)
    if not ok_rl:
        return RedirectResponse(
            url="/login?error=Demasiados+intentos+de+restablecimiento.+Espera+15+minutos",
            status_code=303,
        )
    ok_pw, err_pw = validate_strong_password(new_password)
    if not ok_pw:
        return RedirectResponse(
            url=f"/reset-password?token={quote(token)}&error={quote(err_pw)}", status_code=303
        )
    data = verify_password_reset_token(token)
    if not data:
        return RedirectResponse(url="/login?error=El+enlace+caducó+o+ya+fue+usado", status_code=303)

    user = await get_user_by_id(int(data["uid"]))
    if not user:
        return RedirectResponse(url="/login?error=Usuario+no+encontrado", status_code=303)

    expected_fp = hashlib.sha256(user["password_hash"].encode("utf-8")).hexdigest()[:16]
    if not secrets.compare_digest(expected_fp, data["fp"]):
        return RedirectResponse(url="/login?error=Este+enlace+ya+fue+utilizado", status_code=303)

    await update_user_password(user["id"], new_password)
    return RedirectResponse(url="/login?info=Contraseña+actualizada.+Ya+puedes+iniciar+sesión", status_code=303)


@app.get("/logout")
async def logout_get_safe_redirect(request: Request):
    """Evita que prefetch del navegador o historial disparen un cierre de sesión por GET."""
    if request.cookies.get(COOKIE_NAME):
        active_tenant = await resolve_session_tenant(request.cookies.get(COOKIE_NAME, ""))
        if active_tenant:
            dest = "/inbox" if active_tenant.get("onboarding_completed") else "/onboarding"
            return RedirectResponse(url=dest, status_code=303)
    return RedirectResponse(url="/login", status_code=303)


@app.post("/logout")
async def logout(request: Request, csrf_token: str = Form("")):
    raw_cookie = request.cookies.get(COOKIE_NAME, "")
    session = verify_session_token(raw_cookie)
    jti = get_session_jti(session, raw_cookie)
    verify_csrf_protection(request, form_csrf_token=csrf_token, session_jti=jti)

    if jti:
        await revoke_session_jti(jti)
        uid = int(session["uid"]) if (session and session.get("uid") is not None) else None
        tid = str(session.get("tid") or "") if session else ""
        email = str(session.get("email") or "") if session else ""
        await revoke_user_session(jti, user_id=uid, tenant_id=tid)
        await inbox_hub.publish_session_revoked(tid, jti=jti)
        await log_security_event(
            "auth.logout",
            tenant_id=tid,
            actor_type="user",
            actor_id=str(uid) if uid is not None else "",
            actor_label=email,
            entity_type="session",
            entity_id=jti[:24],
            ip_address=_get_client_ip(request),
        )

    resp = RedirectResponse(url="/login?logged_out=1", status_code=303)
    clear_auth_cookies(resp)
    return resp


# --- Account / Profile (Todos los roles; Logo solo Dueño) ---
@app.get("/profile", response_class=HTMLResponse)
async def profile_alias_page(
    saved: str = Query(""), error: str = Query(""), tenant: dict = Depends(require_current_tenant)
):
    return await account_page(saved=saved, error=error, tenant=tenant)


@app.get("/account", response_class=HTMLResponse)
async def account_page(
    saved: str = Query(""), error: str = Query(""), tenant: dict = Depends(require_current_tenant)
):
    can_brand = has_permission(tenant["user_role"], "settings.manage")
    safe_av = safe_avatar_src(tenant.get("user_avatar", ""))
    avatar_preview = (
        f'<img id="userAvatarPrev" class="avatar-img lg" src="{html.escape(safe_av, quote=True)}" alt="Avatar">'
        if safe_av
        else f'<div id="userAvatarPrev" class="avatar lg">{html.escape((tenant["user_name"][:1] or "U").upper())}</div>'
    )

    logo_card = ""
    if can_brand:
        safe_lg = safe_avatar_src(tenant.get("company_logo_url", ""))
        logo_prev = (
            f'<img id="compLogoPrev" class="avatar-img lg" style="border-radius:12px;" src="{html.escape(safe_lg, quote=True)}" alt="Logo">'
            if safe_lg
            else f'<div id="compLogoPrev" class="avatar lg" style="border-radius:12px;">{html.escape((tenant["company_name"][:2] or "AS").upper())}</div>'
        )
        logo_card = f"""
        <div class="card">
          <h3 style="margin-top:0;">Logotipo de la empresa (Solo Dueño)</h3>
          <form method="post" action="/account/company-logo" enctype="multipart/form-data" style="display:flex;gap:18px;align-items:center;flex-wrap:wrap;">
            {logo_prev}
            <div style="flex:1;min-width:240px;display:flex;flex-direction:column;gap:10px;">
              <input type="hidden" name="logo_data" id="logoDataInput">
              <input class="input" type="file" name="logo_file" accept="image/png,image/jpeg,image/webp,image/gif" data-img-resize="logoDataInput" data-img-preview="compLogoPrev">
              <input class="input" type="text" name="logo_url" value="{html.escape(safe_lg if safe_lg.startswith('https://') else '')}" placeholder="O pega una URL HTTPS de tu logotipo">
              <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Guardar logotipo</button>
            </div>
          </form>
        </div>
        """

    pw_card = (
        f"""
        <div class="card">
          <h3 style="margin-top:0;display:flex;align-items:center;gap:8px;">{UI_ICONS["key"]}<span>Cambiar contraseña</span></h3>
          <form method="post" action="/account/password" style="display:flex;flex-direction:column;gap:10px;max-width:440px;">
            {password_input_html("current_password", placeholder="Contraseña actual", autocomplete="current-password", required=True)}
            {password_input_html("new_password", placeholder="Nueva contraseña segura", autocomplete="new-password", required=True, minlength=8, pw_check_id="accPwRules")}
            {password_checklist_html("accPwRules")}
            <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Actualizar contraseña</button>
          </form>
        </div>
        """
        if tenant.get("auth_provider") != "google"
        else f"""
        <div class="card">
          <h3 style="margin-top:0;display:flex;align-items:center;gap:8px;">{UI_ICONS["shield"]}<span>Acceso con Google</span></h3>
          <p style="color:var(--muted);font-size:13.5px;margin:0;">Tu perfil está vinculado a Google Sign-In.</p>
        </div>
        """
    )

    body = f"""
    <h1 style="margin:0 0 6px;font-size:24px;">Mi perfil</h1>
    <p style="color:var(--muted);font-size:13.5px;margin-top:0;margin-bottom:20px;">
      Actualiza tu nombre visible en el Inbox, tu foto de perfil, tu contraseña y tus sesiones activas.
    </p>
    {_notice_box(saved, "ok")}{_notice_box(error, "err")}

    <div class="card">
      <h3 style="margin-top:0;">Datos personales y foto</h3>
      <form method="post" action="/account/profile" enctype="multipart/form-data" style="display:flex;gap:18px;align-items:center;flex-wrap:wrap;">
        {avatar_preview}
        <div style="flex:1;min-width:240px;display:flex;flex-direction:column;gap:10px;">
          <input class="input" name="full_name" value="{html.escape(tenant['user_name'])}" placeholder="Tu nombre completo" required maxlength="80">
          <input class="input" value="{html.escape(tenant['user_email'])} ({html.escape(ROLE_LABELS.get(tenant['user_role'], 'Agente'))})" disabled style="opacity:0.7;">
          <input type="hidden" name="avatar_data" id="avatarDataInput">
          <label style="font-size:12px;color:var(--muted);">Sube una foto (JPG, PNG o WebP):</label>
          <input class="input" type="file" name="avatar_file" accept="image/png,image/jpeg,image/webp,image/gif" data-img-resize="avatarDataInput" data-img-preview="userAvatarPrev">
          <input class="input" type="text" name="avatar_url" value="{html.escape(safe_av if safe_av.startswith('https://') else '')}" placeholder="O pega una URL HTTPS (opcional)">
          <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Guardar perfil</button>
        </div>
      </form>
    </div>

    {logo_card}
    {pw_card}

    <div class="card">
      <h3 style="margin-top:0;display:flex;align-items:center;gap:8px;">{UI_ICONS["shield"]}<span>Seguridad de sesiones</span></h3>
      <p style="color:var(--muted);font-size:13px;margin-top:0;">
        Si iniciaste sesión en otra computadora o cambiaste de equipo, cierra todas las sesiones abiertas de inmediato.
      </p>
      <form method="post" action="/account/logout-all" style="margin:0;">
        <input type="hidden" name="csrf_token" value="{html.escape(tenant.get('csrf_token', ''), quote=True)}">
        <button type="submit" class="btn btn-danger">{UI_ICONS["lock"]}<span>Cerrar sesión en todos los dispositivos</span></button>
      </form>
    </div>
    {AVATAR_RESIZE_JS}
    {PASSWORD_CHECKLIST_JS}
    """
    return _shell(tenant, "account", "Mi Perfil", body)


@app.post("/account/profile")
async def account_update_profile(
    request: Request,
    full_name: str = Form(...),
    avatar_url: str = Form(""),
    avatar_data: str = Form(""),
    avatar_file: UploadFile | None = File(None),
    tenant: dict = Depends(require_current_tenant),
):
    verify_same_origin(request)
    new_avatar: str | None = None
    if avatar_data.strip():
        ok, res = decode_data_uri_image(avatar_data)
        if not ok:
            return RedirectResponse(url=f"/account?error={quote(res)}", status_code=303)
        new_avatar = res
    elif avatar_file and avatar_file.filename:
        raw = await avatar_file.read(260 * 1024)
        ok, res = validate_and_encode_image(raw)
        if not ok:
            return RedirectResponse(url=f"/account?error={quote(res)}", status_code=303)
        new_avatar = res
    elif avatar_url.strip():
        cleaned = safe_avatar_src(avatar_url)
        if not cleaned:
            return RedirectResponse(url="/account?error=La+URL+de+imagen+debe+empezar+por+https://", status_code=303)
        new_avatar = cleaned

    await update_user_profile(tenant["user_id"], full_name, new_avatar)
    return RedirectResponse(url="/account?saved=Perfil+actualizado+correctamente", status_code=303)


@app.post("/account/company-logo")
async def account_update_company_logo(
    request: Request,
    logo_url: str = Form(""),
    logo_data: str = Form(""),
    logo_file: UploadFile | None = File(None),
    tenant: dict = Depends(require_permission("settings.manage")),
):
    verify_same_origin(request)
    new_logo = ""
    if logo_data.strip():
        ok, res = decode_data_uri_image(logo_data)
        if not ok:
            return RedirectResponse(url=f"/account?error={quote(res)}", status_code=303)
        new_logo = res
    elif logo_file and logo_file.filename:
        raw = await logo_file.read(260 * 1024)
        ok, res = validate_and_encode_image(raw)
        if not ok:
            return RedirectResponse(url=f"/account?error={quote(res)}", status_code=303)
        new_logo = res
    elif logo_url.strip():
        new_logo = safe_avatar_src(logo_url)
        if not new_logo:
            return RedirectResponse(url="/account?error=La+URL+del+logo+debe+empezar+por+https://", status_code=303)

    await update_company_logo(tenant["tenant_id"], new_logo)
    return RedirectResponse(url="/account?saved=Logotipo+actualizado", status_code=303)


@app.post("/account/password")
async def account_update_password(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    tenant: dict = Depends(require_current_tenant),
):
    verify_same_origin(request)
    user = await get_user_by_id(tenant["user_id"])
    if not user or not verify_password(current_password, user["password_hash"]):
        return RedirectResponse(url="/account?error=La+contraseña+actual+no+coincide", status_code=303)
    ok_pw, err_pw = validate_strong_password(new_password)
    if not ok_pw:
        return RedirectResponse(url=f"/account?error={quote(err_pw)}", status_code=303)
    await update_user_password(user["id"], new_password)
    new_sv = int(user.get("session_version", 1)) + 1
    old_jti = tenant.get("session_jti") or ""
    if old_jti:
        await revoke_session_jti(old_jti)
    await inbox_hub.publish_session_revoked(
        user["tenant_id"], jti=old_jti, user_id=int(user["id"])
    )
    resp = RedirectResponse(url="/account?saved=Contraseña+actualizada+y+sesiones+anteriores+cerradas", status_code=303)
    await _issue_session_on_response(
        request, resp, user["id"], user["tenant_id"], user["email"], new_sv
    )
    return resp


@app.post("/account/logout-all")
async def account_logout_all(
    request: Request,
    csrf_token: str = Form(""),
    tenant: dict = Depends(require_current_tenant),
):
    jti = tenant.get("session_jti") or ""
    verify_csrf_protection(request, form_csrf_token=csrf_token, session_jti=jti)
    if jti:
        await revoke_session_jti(jti)
    await bump_user_session_version(tenant["user_id"])
    await inbox_hub.publish_session_revoked(
        tenant["tenant_id"], jti=jti, user_id=int(tenant["user_id"])
    )
    await log_security_event(
        "auth.logout_all",
        tenant_id=tenant["tenant_id"],
        actor_type="user",
        actor_id=str(tenant["user_id"]),
        actor_label=tenant["user_email"],
        entity_type="session",
        ip_address=_get_client_ip(request),
    )
    resp = RedirectResponse(
        url="/login?logged_out=1&info=Se+cerraron+todas+tus+sesiones+activas+en+todos+los+dispositivos",
        status_code=303,
    )
    clear_auth_cookies(resp)
    return resp


# --- Team & 3-Tier RBAC Management (Dueño gestiona todo; Admin solo Agentes) ---
@app.get("/team", response_class=HTMLResponse)
async def team_page(
    request: Request,
    saved: str = Query(""),
    error: str = Query(""),
    tenant: dict = Depends(require_permission("team.manage_agents")),
):
    actor_role = tenant["user_role"]
    members = await list_tenant_users(tenant["tenant_id"])
    invites = await list_pending_invites(tenant["tenant_id"])
    last_invite_link = request.cookies.get(LAST_INVITE_COOKIE, "")
    assignable = assignable_roles_for(actor_role)

    owners_count = sum(1 for m in members if normalize_role(m["role"]) == "owner" and m["is_active"])
    admins_count = sum(1 for m in members if normalize_role(m["role"]) == "admin" and m["is_active"])
    agents_count = sum(1 for m in members if normalize_role(m["role"]) == "agent" and m["is_active"])

    role_options_html = "".join(
        f'<option value="{r_val}">{html.escape(r_lbl)}</option>' for r_val, r_lbl in assignable
    )

    invite_banner = ""
    if last_invite_link:
        invite_banner = f"""
        <div class="card" style="border-color:var(--brand-border);background:var(--brand-soft);">
          <div style="font-size:13px;font-weight:700;margin-bottom:6px;color:var(--brand);">Enlace de invitación generado (válido 7 días)</div>
          <input class="input" value="{html.escape(last_invite_link, quote=True)}" readonly onclick="this.select();" style="font-family:monospace;font-size:12px;">
        </div>
        """

    role_badges_map = {
        "owner": '<span class="badge" style="background:var(--warning-soft);color:var(--warning);">Dueño</span>',
        "admin": '<span class="badge" style="background:var(--info-soft);color:var(--info);">Admin</span>',
        "agent": '<span class="badge" style="background:var(--brand-soft);color:var(--brand);">Agente</span>',
    }

    rows_html = ""
    for m in members:
        m_role = normalize_role(m["role"])
        is_self = m["id"] == tenant["user_id"]
        status_pill = (
            '<span class="badge" style="background:var(--brand-soft);color:var(--brand);">Activo</span>'
            if m["is_active"]
            else '<span class="badge" style="background:var(--danger-soft);color:var(--danger);">Desactivado</span>'
        )
        prov = "Google SSO" if m.get("auth_provider") == "google" else "Correo + Contraseña"
        display = m.get("full_name") or m["email"].split("@")[0].title()
        safe_av = safe_avatar_src(m.get("avatar_url", ""))
        av_html = (
            f'<img class="avatar-img" src="{html.escape(safe_av, quote=True)}" alt="Avatar">'
            if safe_av
            else f'<div class="avatar">{html.escape((display[:1] or "U").upper())}</div>'
        )

        if is_self:
            actions = "<span style='font-size:11.5px;color:var(--muted);'>Tu cuenta</span>"
        elif not can_manage_target(actor_role, m_role):
            actions = "<span style='font-size:11.5px;color:var(--muted);'>Rango protegido</span>"
        else:
            role_form = ""
            if actor_role == "owner":
                r_opts = "".join(
                    f'<option value="{rk}"{" selected" if rk == m_role else ""}>{ROLE_LABELS[rk]}</option>'
                    for rk in ("agent", "admin", "owner")
                )
                role_form = (
                    f'<form method="post" action="/team/role" style="display:flex;gap:4px;margin:0;">'
                    f'<input type="hidden" name="user_id" value="{m["id"]}">'
                    f'<select name="new_role" class="select" style="padding:4px 7px;font-size:11.5px;width:115px;">{r_opts}</select>'
                    f'<button type="submit" class="btn btn-ghost" style="padding:4px 8px;font-size:11.5px;">Cambiar</button>'
                    f"</form>"
                )
            tog_lbl = "Desactivar" if m["is_active"] else "Reactivar"
            actions = f"""
            <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
              {role_form}
              <form method="post" action="/team/toggle" style="margin:0;">
                <input type="hidden" name="user_id" value="{m['id']}">
                <button type="submit" class="btn btn-ghost" style="padding:5px 10px;font-size:11.5px;">{tog_lbl}</button>
              </form>
              <form method="post" action="/team/delete" style="margin:0;">
                <input type="hidden" name="user_id" value="{m['id']}">
                <button type="submit" class="btn btn-danger">Eliminar</button>
              </form>
            </div>
            """

        rows_html += f"""
        <tr>
          <td><div style="display:flex;align-items:center;gap:10px;">{av_html}<div><strong>{html.escape(display)}</strong><div style="font-size:11.5px;color:var(--muted);">{html.escape(m['email'])}</div></div></div></td>
          <td>{role_badges_map[m_role]}</td>
          <td>{status_pill}</td>
          <td style="color:var(--muted);font-size:12px;">{prov}<br/>{html.escape(m.get('joined_at') or '')}</td>
          <td>{actions}</td>
        </tr>
        """

    inv_rows = "".join(
        f"""
        <tr>
          <td><strong>{html.escape(i['full_name'] or '—')}</strong><div style="font-size:11.5px;color:var(--muted);">{html.escape(i['email'])}</div></td>
          <td>{role_badges_map.get(normalize_role(i['role']), 'Agente')}</td>
          <td style="color:var(--muted);font-size:12px;">Expira: {html.escape(i['expires_label'])}</td>
          <td>
            <form method="post" action="/team/invite-revoke" style="margin:0;">
              <input type="hidden" name="invite_id" value="{i['id']}">
              <button type="submit" class="btn btn-danger">Revocar</button>
            </form>
          </td>
        </tr>
        """
        for i in invites
    )
    pending_card = (
        f'<div class="card"><h3 style="margin-top:0;">Invitaciones pendientes</h3>'
        f'<div class="table-wrap"><table class="clean"><thead><tr><th>Empleado</th><th>Rol</th><th>Vigencia</th><th>Acción</th></tr></thead><tbody>{inv_rows}</tbody></table></div></div>'
        if inv_rows
        else ""
    )

    body = f"""
    <h1 style="margin:0 0 6px;font-size:24px;">Equipo y jerarquía de accesos</h1>
    <p style="color:var(--muted);font-size:13.5px;margin-top:0;margin-bottom:18px;">
      <strong>Dueño</strong> controla pagos, integraciones y administradores. <strong>Admin</strong> opera el negocio, stock, canales y exportación CSV. <strong>Agente</strong> atiende Inbox, registra órdenes y realiza conteos físicos.
    </p>
    {_notice_box(saved, "ok")}{_notice_box(error, "err")}
    {invite_banner}

    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-lbl">Dueños activos</div><div class="kpi-val" style="color:var(--warning);">{owners_count}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Admins</div><div class="kpi-val" style="color:var(--info);">{admins_count}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Agentes activos</div><div class="kpi-val" style="color:var(--brand);">{agents_count}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Invitaciones pendientes</div><div class="kpi-val">{len(invites)}</div></div>
    </div>

    <div class="card">
      <h3 style="margin-top:0;display:flex;align-items:center;gap:8px;">{UI_ICONS["plus"]}<span>Invitar o crear empleado</span></h3>
      <form method="post" action="/team/create" style="display:flex;flex-direction:column;gap:12px;">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="full_name" placeholder="Nombre del empleado" required maxlength="80" style="flex:1;min-width:190px;">
          <input class="input" type="email" name="email" placeholder="Correo corporativo o Google asignado" required style="flex:1;min-width:220px;">
        </div>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <select name="role" class="select" style="flex:1;min-width:220px;">{role_options_html}</select>
          <select name="auth_mode" id="authModeSel" class="select" style="flex:1;min-width:240px;">
            <option value="invite">Generar enlace de invitación (Google o Contraseña)</option>
            <option value="google">Pre-asignar solo acceso con Google (SSO)</option>
            <option value="password">Crear con contraseña temporal</option>
          </select>
        </div>
        <div id="tempPwWrap" style="display:none;flex-direction:column;gap:8px;">
          <input class="input" type="password" name="temp_password" data-pw-check="teamPwRules" placeholder="Contraseña temporal segura">
          {password_checklist_html("teamPwRules")}
        </div>
        <button type="submit" class="btn btn-primary" style="align-self:flex-start;" {'data-paywall-lock="invitar miembros al equipo"' if not has_active_subscription(tenant) else ''}>Añadir al equipo</button>
      </form>
    </div>

    <div class="card">
      <h3 style="margin-top:0;">Miembros del equipo</h3>
      <div class="table-wrap"><table class="clean">
        <thead><tr><th>Usuario</th><th>Rol</th><th>Estado</th><th>Acceso</th><th>Acciones</th></tr></thead>
        <tbody>{rows_html}</tbody>
      </table></div>
    </div>

    {pending_card}

    <script>
      (function() {{
        var sel = document.getElementById("authModeSel");
        var wrap = document.getElementById("tempPwWrap");
        if (sel && wrap) {{
          sel.addEventListener("change", function() {{
            wrap.style.display = sel.value === "password" ? "flex" : "none";
          }});
        }}
      }})();
    </script>
    {PASSWORD_CHECKLIST_JS}
    """
    resp = HTMLResponse(content=_shell(tenant, "team", "Equipo y Accesos", body))
    if last_invite_link:
        resp.delete_cookie(
            key=LAST_INVITE_COOKIE,
            path="/",
            secure=IS_PRODUCTION,
            httponly=True,
            samesite="lax",
        )
    return resp


@app.post("/team/create")
async def team_create(
    request: Request,
    full_name: str = Form(...),
    email: str = Form(...),
    role: str = Form("agent"),
    auth_mode: str = Form("invite"),
    temp_password: str = Form(""),
    tenant: dict = Depends(require_permission("team.manage_agents")),
):
    verify_same_origin(request)
    if not has_active_subscription(tenant):
        raise SubscriptionRequiredError(tenant, "invitar o crear miembros de equipo")
    plan_spec = get_effective_plan_spec(tenant)
    max_seats = int(plan_spec.get("max_seats", 3))
    if not is_superadmin_tenant(tenant) and await count_tenant_seats(tenant["tenant_id"]) >= max_seats:
        return RedirectResponse(
            url=f"/team?error=Alcanzaste+el+límite+de+{max_seats}+usuarios+de+tu+plan.+Actualiza+en+Pagos+y+Suscripción",
            status_code=303,
        )
    allowed_roles = {r for r, _ in assignable_roles_for(tenant["user_role"])}
    clean_role = normalize_role(role)
    if clean_role not in allowed_roles:
        return RedirectResponse(url="/team?error=No+tienes+permiso+para+asignar+ese+rol", status_code=303)

    clean_email = email.strip().lower()
    if await get_user_by_email(clean_email):
        return RedirectResponse(url="/team?error=Ese+correo+ya+está+registrado", status_code=303)

    ip = _get_client_ip(request)
    if auth_mode == "google":
        uid = await create_team_user(
            tenant["tenant_id"], clean_email, full_name, clean_role, secrets.token_urlsafe(32), "google"
        )
        await log_audit_event(
            tenant["tenant_id"], "team.user_created_google", "user", str(tenant["user_id"]),
            tenant["user_email"], "user", str(uid), ip, after_data={"email": clean_email, "role": clean_role}
        )
        return RedirectResponse(url="/team?saved=Cuenta+Google+asignada+correctamente", status_code=303)

    if auth_mode == "password":
        ok_pw, err_pw = validate_strong_password(temp_password)
        if not ok_pw:
            return RedirectResponse(url=f"/team?error={quote(err_pw)}", status_code=303)
        uid = await create_team_user(
            tenant["tenant_id"], clean_email, full_name, clean_role, temp_password, "local"
        )
        await log_audit_event(
            tenant["tenant_id"], "team.user_created_password", "user", str(tenant["user_id"]),
            tenant["user_email"], "user", str(uid), ip, after_data={"email": clean_email, "role": clean_role}
        )
        return RedirectResponse(url="/team?saved=Empleado+creado+con+contraseña+temporal", status_code=303)

    raw_token = await create_team_invite(
        tenant["tenant_id"], clean_email, full_name, clean_role, tenant["user_email"]
    )
    invite_url = f"{_base_url(request)}/invite?token={raw_token}"
    await send_commercial_email(
        clean_email,
        f"Invitación a {tenant['company_name']} — Algorithm Operations AI",
        f"Hola {full_name},\n\nActiva tu perfil como {ROLE_LABELS[clean_role]} en este enlace (7 días):\n{invite_url}",
        company_name=tenant["company_name"],
        tenant_cfg=tenant,
    )
    await log_audit_event(
        tenant["tenant_id"], "team.invite_created", "user", str(tenant["user_id"]),
        tenant["user_email"], "invite", clean_email, ip, after_data={"role": clean_role}
    )
    resp = RedirectResponse(url="/team?saved=Invitación+creada+correctamente", status_code=303)
    resp.set_cookie(
        key=LAST_INVITE_COOKIE,
        value=invite_url,
        path="/",
        httponly=True,
        secure=IS_PRODUCTION,
        samesite="lax",
        max_age=120,
    )
    return resp


@app.post("/team/role")
async def team_change_role(
    request: Request,
    user_id: int = Form(...),
    new_role: str = Form(...),
    tenant: dict = Depends(require_permission("team.manage_admins")),
):
    verify_same_origin(request)
    if user_id == tenant["user_id"]:
        return RedirectResponse(url="/team?error=No+puedes+cambiar+tu+propio+rol", status_code=303)
    target = await get_user_by_id(user_id)
    if not target or target["tenant_id"] != tenant["tenant_id"]:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    target_role = normalize_role(target["role"])
    clean_new = normalize_role(new_role)
    if not can_manage_target(tenant["user_role"], target_role):
        return RedirectResponse(url="/team?error=No+puedes+modificar+a+un+usuario+de+rango+igual+o+superior", status_code=303)
    if clean_new not in {r for r, _ in assignable_roles_for(tenant["user_role"])}:
        return RedirectResponse(url="/team?error=No+tienes+permiso+para+asignar+ese+rol", status_code=303)
    if target_role == "owner" and clean_new != "owner" and await count_active_owners(tenant["tenant_id"]) <= 1:
        return RedirectResponse(url="/team?error=Debe+permanecer+al+menos+un+Dueño+activo", status_code=303)

    await set_user_role(tenant["tenant_id"], user_id, clean_new)
    await log_audit_event(
        tenant["tenant_id"], "team.role_changed", "user", str(tenant["user_id"]),
        tenant["user_email"], "user", str(user_id), _get_client_ip(request),
        before_data={"role": target_role}, after_data={"role": clean_new}
    )
    return RedirectResponse(url="/team?saved=Rol+actualizado+inmediatamente", status_code=303)


@app.post("/team/toggle")
async def team_toggle_user(
    request: Request,
    user_id: int = Form(...),
    tenant: dict = Depends(require_permission("team.manage_agents")),
):
    verify_same_origin(request)
    if user_id == tenant["user_id"]:
        return RedirectResponse(url="/team?error=No+puedes+desactivar+tu+propia+cuenta", status_code=303)
    target = await get_user_by_id(user_id)
    if not target or target["tenant_id"] != tenant["tenant_id"]:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    if not can_manage_target(tenant["user_role"], target["role"]):
        return RedirectResponse(url="/team?error=No+puedes+modificar+a+un+usuario+de+rango+igual+o+superior", status_code=303)
    if normalize_role(target["role"]) == "owner" and target["is_active"] and await count_active_owners(tenant["tenant_id"]) <= 1:
        return RedirectResponse(url="/team?error=Debe+permanecer+al+menos+un+Dueño+activo", status_code=303)

    new_state = not target["is_active"]
    await set_user_active(tenant["tenant_id"], user_id, new_state)
    await log_audit_event(
        tenant["tenant_id"], "team.status_toggled", "user", str(tenant["user_id"]),
        tenant["user_email"], "user", str(user_id), _get_client_ip(request),
        before_data={"is_active": target["is_active"]}, after_data={"is_active": new_state}
    )
    return RedirectResponse(url="/team?saved=Estado+de+la+cuenta+actualizado", status_code=303)


@app.post("/team/delete")
async def team_delete_member(
    request: Request,
    user_id: int = Form(...),
    tenant: dict = Depends(require_permission("team.manage_agents")),
):
    verify_same_origin(request)
    if user_id == tenant["user_id"]:
        return RedirectResponse(url="/team?error=No+puedes+eliminar+tu+propia+cuenta", status_code=303)
    target = await get_user_by_id(user_id)
    if not target or target["tenant_id"] != tenant["tenant_id"]:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    if not can_manage_target(tenant["user_role"], target["role"]):
        return RedirectResponse(url="/team?error=No+puedes+eliminar+a+un+usuario+de+rango+igual+o+superior", status_code=303)
    if normalize_role(target["role"]) == "owner" and await count_active_owners(tenant["tenant_id"]) <= 1:
        return RedirectResponse(url="/team?error=No+puedes+eliminar+al+único+Dueño", status_code=303)

    await delete_team_user(tenant["tenant_id"], user_id)
    await log_audit_event(
        tenant["tenant_id"], "team.user_deleted", "user", str(tenant["user_id"]),
        tenant["user_email"], "user", str(user_id), _get_client_ip(request),
        before_data={"email": target["email"], "role": target["role"]}
    )
    return RedirectResponse(url="/team?saved=Usuario+eliminado+del+equipo", status_code=303)


@app.post("/team/invite-revoke")
async def team_invite_revoke(
    request: Request,
    invite_id: int = Form(...),
    tenant: dict = Depends(require_permission("team.manage_agents")),
):
    verify_same_origin(request)
    await revoke_invite(tenant["tenant_id"], invite_id)
    return RedirectResponse(url="/team?saved=Invitación+revocada", status_code=303)


# --- Billing, Multi-Currency, Quotas & Saved Cards (SOLO Dueño) ---
@app.get("/billing", response_class=HTMLResponse)
async def billing_page(
    saved: str = Query(""),
    error: str = Query(""),
    assisted: str = Query(""),
    req_plan: str = Query(""),
    req_billing: str = Query(""),
    req_curr: str = Query(""),
    tenant: dict = Depends(require_permission("billing.manage")),
):
    plan_key = (tenant.get("plan_tier") or "none").strip().lower()
    bill_curr = normalize_currency(req_curr or tenant.get("billing_currency") or tenant.get("default_currency"))
    op_curr = normalize_currency(tenant.get("default_currency"))
    tz_val = (tenant.get("timezone") or "America/Mexico_City").strip()
    overage_mode = normalize_overage_mode(tenant.get("overage_mode"))
    allowed_origins = (tenant.get("allowed_widget_origins") or "").strip()

    cat = get_currency_catalog(bill_curr)
    is_active_sub = has_active_subscription(tenant)
    plan_info = get_effective_plan_spec(tenant)
    raw_sub_status = (tenant.get("subscription_status") or "inactive").strip().lower()
    sub_status_labels = {
        "inactive": "MODO EXPLORACIÓN (SIN PLAN)",
        "trial": f"PRUEBA ({FREE_TRIAL_DAYS} DÍAS)" if FREE_TRIAL_DAYS > 0 else "MODO EXPLORACIÓN (SIN PLAN)",
        "active": "ACTIVA",
        "trialing": "ACTIVA (PRUEBA)",
        "past_due": "PAGO PENDIENTE",
        "canceled": "CANCELADA",
        "unpaid": "IMPAGADA",
    }
    sub_status = (
        "SUPERADMIN · ACCESO TOTAL"
        if is_superadmin_tenant(tenant)
        else sub_status_labels.get(raw_sub_status, raw_sub_status.upper())
    )
    used_convs = await get_monthly_usage_count(tenant["tenant_id"])
    quota = evaluate_ai_quota(tenant, used_convs)
    pct_bar = min(100, quota["pct"])

    overview = await asyncio.to_thread(get_billing_overview, tenant)
    stripe_ready = is_stripe_checkout_ready()

    quota_alert = ""
    if not is_active_sub:
        quota_alert = _notice_box(
            "Tu cuenta está en Modo Exploración (0 respuestas IA). Elige un plan mensual o contrata la Configuración Inicial Llave en Mano para conectar WhatsApp, Instagram, Messenger y activar tu asistente de IA.",
            "err",
        )
    elif quota["exceeded"]:
        if quota["overage_mode"] == "pay_as_you_go":
            quota_alert = _notice_box(
                f"Superaste tu cuota mensual en {quota['overage_msgs']} respuestas ({quota['overage_blocks_1k']} bloque(s) de 1,000 a {quota['overage_price_label']}). Tu IA sigue operando sin cortes.",
                "ok",
            )
        else:
            quota_alert = _notice_box(
                "Alcanzaste el 100% de tu cuota mensual de IA (modo pausa). Las conversaciones nuevas entran directo a tu equipo humano hasta renovar o cambiar a Excedente automático.",
                "err",
            )
    elif quota["warn_80"]:
        quota_alert = _notice_box(
            f"Llevas el {quota['pct']}% de tus respuestas IA incluidas este mes ({quota['used']} / {quota['limit']}).",
            "err",
        )

    assisted_card = ""
    if assisted == "1" or not stripe_ready:
        req_labels = {
            "starter": f"Plan Starter ({cat['plans']['starter']['monthly_price']}/mes)",
            "growth": f"Plan Growth ({cat['plans']['growth']['monthly_price']}/mes)",
            "agency": f"Plan Agency / Scale ({cat['plans']['agency']['monthly_price']}/mes)",
            "vip_chico": f"Configuración Inicial Nivel 1 — Chico ({VIP_SETUP_TIERS['chico']['price_usd_label']} / {VIP_SETUP_TIERS['chico']['price_mxn_label']})",
            "vip_mediano": f"Configuración Inicial Nivel 2 — Mediano ({VIP_SETUP_TIERS['mediano']['price_usd_label']} / {VIP_SETUP_TIERS['mediano']['price_mxn_label']})",
            "vip_enterprise": f"Configuración Inicial Nivel 3 — Enterprise ({VIP_SETUP_TIERS['enterprise']['price_mxn_label']} / {VIP_SETUP_TIERS['enterprise']['price_usd_label']})",
        }
        norm_req = "vip_chico" if req_plan == "vip_setup" else req_plan
        default_req = norm_req if norm_req in req_labels else "growth"
        wa_assisted_url = build_sales_whatsapp_url(
            tenant, req_labels.get(default_req, "Activación de plan")
        )
        wa_assisted_lbl = f"Activar por WhatsApp ({SALES_WHATSAPP_DISPLAY})"
        assisted_opts = "".join(
            f'<option value="{k}"{" selected" if default_req == k else ""}>{html.escape(v)}</option>'
            for k, v in req_labels.items()
        )
        assisted_card = f"""
        <div class="card" style="border-color:var(--brand-border);background:linear-gradient(135deg,var(--card),var(--brand-soft));">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;flex-wrap:wrap;gap:12px;">
            <div>
              <span class="badge" style="background:var(--brand-soft);color:var(--brand);margin-bottom:6px;">Activación inmediata / Transferencia o Pago Asistido</span>
              <h3 style="margin:0 0 4px;">Activa tu cuenta hoy con un especialista</h3>
              <p style="margin:0;font-size:13px;color:var(--muted);">
                {'El pago automático con tarjeta para esta selección está en activación. ' if assisted == '1' or not stripe_ready else ''}
                Solicita tu enlace de pago o activación por transferencia/SPEI y habilitamos tu suscripción en minutos.
              </p>
            </div>
            <a href="{html.escape(wa_assisted_url, quote=True)}" target="_blank" rel="noopener" class="btn btn-primary">{html.escape(wa_assisted_lbl)}</a>
          </div>
          <form method="post" action="/billing/request-activation" style="display:flex;gap:8px;flex-wrap:wrap;margin-top:14px;">
            <select name="requested_item" class="select" style="flex:1;min-width:220px;">{assisted_opts}</select>
            <input type="hidden" name="currency" value="{bill_curr}">
            <input class="input" name="notes" placeholder="Opcional: horario de contacto o método de pago preferido (tarjeta / SPEI)" maxlength="300" style="flex:2;min-width:220px;">
            <button type="submit" class="btn btn-ghost">Enviar solicitud por correo</button>
          </form>
        </div>
        """

    vip_setup_html = render_vip_setup_card(tenant, default_currency="USD" if bill_curr == "USD" else bill_curr)

    cards_html = ""
    if overview["cards"]:
        for c in overview["cards"]:
            def_badge = (
                '<span class="badge" style="background:rgba(16,185,129,0.16);color:#10b981;">Principal</span>'
                if c["is_default"]
                else ""
            )
            cards_html += (
                f"<div style='display:flex;justify-content:space-between;align-items:center;"
                f"padding:12px 14px;background:var(--card-2);border:1px solid var(--border);border-radius:10px;margin-bottom:8px;'>"
                f"<div><strong>{html.escape(c['brand'])} •••• {html.escape(c['last4'])}</strong> "
                f"<span style='color:var(--muted);font-size:12px;margin-left:8px;' class='tabular'>Vence {html.escape(c['exp_month'])}/{html.escape(c['exp_year'])}</span></div>"
                f"{def_badge}</div>"
            )
    else:
        cards_html = (
            "<p style='color:var(--muted);font-size:13px;margin:0;'>"
            "No hay tarjetas guardadas todavía. Al activar un plan desde esta pantalla podrás ver tus tarjetas y descargar facturas PDF."
            "</p>"
        )

    inv_rows = "".join(
        f"<tr><td><strong>{html.escape(inv['number'])}</strong></td><td>{html.escape(inv['date'])}</td>"
        f"<td>{html.escape(inv['amount'])}</td><td><span class='badge' style='background:rgba(99,102,241,0.16);color:#a5b4fc;'>{html.escape(inv['status'])}</span></td>"
        f"<td>{('<a href=\"' + html.escape(inv['pdf_url'], quote=True) + '\" target=\"_blank\" rel=\"noopener\" class=\"btn btn-ghost\" style=\"padding:4px 10px;font-size:11.5px;\">Descargar PDF</a>') if inv['pdf_url'] else '—'}</td></tr>"
        for inv in overview["invoices"]
    )
    invoices_block = (
        f'<div class="table-wrap"><table class="clean"><thead><tr><th>Factura</th><th>Fecha</th><th>Importe</th><th>Estado</th><th>Recibo</th></tr></thead><tbody>{inv_rows}</tbody></table></div>'
        if inv_rows
        else "<p style='color:var(--muted);font-size:13px;margin:0;'>Aún no hay facturas emitidas.</p>"
    )

    renew_note = ""
    if overview["next_billing_date"]:
        prefix = "Finaliza el" if overview["cancel_at_period_end"] else "Próxima renovación:"
        renew_note = f" · {prefix} <strong>{html.escape(overview['next_billing_date'])}</strong>"

    plan_cards_html = ""
    for p_key, p_title in (("starter", "STARTER"), ("growth", "GROWTH"), ("agency", "AGENCY / SCALE")):
        spec = cat["plans"][p_key]
        is_curr = plan_key == p_key
        curr_badge = '<span class="badge" style="background:rgba(16,185,129,0.16);color:#10b981;">Plan actual</span>' if is_curr else ""
        plan_cards_html += f"""
        <div class="plan-box{' current' if is_curr else ''}">
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <strong style="font-size:12px;color:var(--cyan);letter-spacing:0.06em;">{p_title}</strong>{curr_badge}
          </div>
          <div style="font-size:26px;font-weight:800;">{html.escape(spec['monthly_price'])}<span style="font-size:13px;font-weight:500;color:var(--muted);">/mes</span></div>
          <div style="font-size:12px;color:var(--muted);flex:1;">{html.escape(spec.get('desc', ''))}</div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:6px;">
            <form method="post" action="/billing/checkout" style="margin:0;flex:1;">
              <input type="hidden" name="plan" value="{p_key}">
              <input type="hidden" name="billing" value="monthly">
              <input type="hidden" name="currency" value="{bill_curr}">
              <button type="submit" class="btn btn-primary" style="width:100%;font-size:12px;">Mensual</button>
            </form>
            <form method="post" action="/billing/checkout" style="margin:0;flex:1;">
              <input type="hidden" name="plan" value="{p_key}">
              <input type="hidden" name="billing" value="annual">
              <input type="hidden" name="currency" value="{bill_curr}">
              <button type="submit" class="btn btn-ghost" style="width:100%;font-size:12px;">Anual ({html.escape(spec['annual_price'])})</button>
            </form>
          </div>
        </div>
        """

    def _sel(cur: str, val: str) -> str:
        return " selected" if cur == val else ""

    tz_options = "".join(
        f'<option value="{t}"{_sel(tz_val, t)}>{lbl}</option>'
        for t, lbl in (
            ("America/Mexico_City", "México Centro (America/Mexico_City)"),
            ("America/Monterrey", "México Norte (America/Monterrey)"),
            ("America/Tijuana", "México Pacífico (America/Tijuana)"),
            ("Europe/Madrid", "España Península (Europe/Madrid)"),
            ("Atlantic/Canary", "España Canarias (Atlantic/Canary)"),
            ("America/Bogota", "Colombia (America/Bogota)"),
            ("America/New_York", "EE. UU. Este (America/New_York)"),
        )
    )

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:10px;">
      <div>
        <h1 style="margin:0;font-size:24px;">Pagos, suscripción y cuotas</h1>
        <p style="color:var(--muted);font-size:13.5px;margin:4px 0 0;">Sección exclusiva para el <strong>Dueño</strong>. Configura tu moneda (MXN, EUR o USD) y reglas de consumo mensual.</p>
      </div>
      <form method="post" action="/billing/portal" style="margin:0;">
        <button type="submit" class="btn btn-ghost">{UI_ICONS["billing"]}<span>Portal de facturación</span></button>
      </form>
    </div>
    {_notice_box(saved, "ok")}{_notice_box(error, "err")}{_notice_box(overview.get("error", ""), "err")}{quota_alert}{assisted_card}

    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;">
        <div>
          <div style="font-size:11.5px;color:var(--muted);font-weight:700;text-transform:uppercase;">Suscripción actual ({html.escape(bill_curr)})</div>
          <div style="font-size:20px;font-weight:700;margin-top:4px;font-family:var(--font-display);">{html.escape(plan_info['label'])}</div>
          <div style="font-size:12.5px;color:var(--muted);margin-top:4px;">Estado: <span class="badge" style="background:{'var(--brand-soft)' if is_active_sub else 'var(--warning-soft)'};color:{'var(--brand)' if is_active_sub else 'var(--warning)'};">{html.escape(sub_status)}</span>{renew_note}</div>
          <div style="font-size:12px;color:var(--muted);margin-top:6px;">
            Límites incluidos: <strong>{plan_info.get('max_agents', 0)}</strong> canales · <strong>{plan_info.get('max_seats', 1)}</strong> usuarios · <strong>{plan_info.get('max_funnels', 0)}</strong> embudos · <strong>{quota['limit']}</strong> resp. IA/mes
          </div>
        </div>
        <div style="text-align:right;min-width:210px;">
          <div style="font-size:12px;color:var(--muted);margin-bottom:5px;" class="tabular">Uso mensual automatizado: <strong>{quota['used']} / {quota['limit']} ({quota['pct']}%)</strong></div>
          <div style="height:8px;border-radius:999px;background:var(--card-2);border:1px solid var(--border);overflow:hidden;">
            <div style="height:100%;width:{pct_bar}%;background:{'var(--danger)' if quota['exceeded'] else 'var(--brand)'};"></div>
          </div>
          <div style="font-size:11px;color:var(--muted);margin-top:4px;">Excedente extra: {html.escape(quota['overage_price_label'])} por cada 1,000 respuestas</div>
        </div>
      </div>
    </div>

    {vip_setup_html}

    <div class="card">
      <h3 style="margin-top:0;">Planes de suscripción en {html.escape(bill_curr)}</h3>
      <div class="plan-grid">{plan_cards_html}</div>
      <div style="margin-top:12px;font-size:12.5px;color:var(--muted);">
        ¿Tu empresa supera las 25,000 conversaciones al mes? Contáctanos para activar el <strong>Plan Enterprise</strong> con cuota dedicada.
      </div>
    </div>

    <div class="card">
      <h3 style="margin-top:0;">Moneda, zona horaria, cuota y dominios del widget</h3>
      <form method="post" action="/billing/preferences" style="display:flex;flex-direction:column;gap:12px;">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <div style="flex:1;min-width:170px;">
            <label style="font-size:12px;color:var(--muted);">Moneda operativa (catálogo y ventas)</label>
            <select name="default_currency" class="select" style="margin-top:4px;">
              <option value="MXN"{_sel(op_curr, "MXN")}>Peso Mexicano (MXN)</option>
              <option value="EUR"{_sel(op_curr, "EUR")}>Euro (EUR)</option>
              <option value="USD"{_sel(op_curr, "USD")}>Dólar (USD)</option>
            </select>
          </div>
          <div style="flex:1;min-width:170px;">
            <label style="font-size:12px;color:var(--muted);">Moneda de planes y suscripción</label>
            <select name="billing_currency" class="select" style="margin-top:4px;">
              <option value="MXN"{_sel(bill_curr, "MXN")}>MXN ($1,290 / $2,990 / $5,990)</option>
              <option value="EUR"{_sel(bill_curr, "EUR")}>EUR (69 EUR / 149 EUR / 329 EUR)</option>
              <option value="USD"{_sel(bill_curr, "USD")}>USD ($69 / $149 / $329)</option>
            </select>
          </div>
          <div style="flex:1;min-width:210px;">
            <label style="font-size:12px;color:var(--muted);">Zona horaria de operación</label>
            <select name="timezone" class="select" style="margin-top:4px;">{tz_options}</select>
          </div>
        </div>

        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <div style="flex:1;min-width:240px;">
            <label style="font-size:12px;color:var(--muted);">Al superar el 100% de respuestas incluidas:</label>
            <select name="overage_mode" class="select" style="margin-top:4px;">
              <option value="pay_as_you_go"{_sel(overage_mode, "pay_as_you_go")}>Excedente automático ({html.escape(quota['overage_price_label'])} / 1,000 respuestas · Sin interrupciones)</option>
              <option value="pause_ai"{_sel(overage_mode, "pause_ai")}>Pausar respuestas automáticas al límite y derivar al equipo</option>
            </select>
          </div>
          <div style="flex:1;min-width:240px;">
            <label style="font-size:12px;color:var(--muted);">Dominios autorizados para el Widget Web (opcional, separados por coma)</label>
            <input class="input" name="allowed_widget_origins" value="{html.escape(allowed_origins)}" placeholder="https://mitienda.mx, https://www.mitienda.mx" style="margin-top:4px;">
          </div>
        </div>

        <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Guardar preferencias</button>
      </form>
    </div>

    <div class="card">
      <h3 style="margin-top:0;">Tarjetas guardadas</h3>
      {cards_html}
    </div>

    <div class="card">
      <h3 style="margin-top:0;">Historial de facturas</h3>
      {invoices_block}
    </div>
    """
    return _shell(tenant, "billing", "Pagos y Suscripción", body)


@app.post("/billing/preferences")
async def billing_save_preferences(
    request: Request,
    default_currency: str = Form("MXN"),
    billing_currency: str = Form("MXN"),
    timezone: str = Form("America/Mexico_City"),
    overage_mode: str = Form("pay_as_you_go"),
    allowed_widget_origins: str = Form(""),
    tenant: dict = Depends(require_permission("billing.manage")),
):
    verify_same_origin(request)
    clean_def = normalize_currency(default_currency)
    clean_bill = normalize_currency(billing_currency)
    clean_mode = normalize_overage_mode(overage_mode)
    await update_tenant_billing_and_region(
        tenant["tenant_id"],
        clean_def,
        clean_bill,
        timezone,
        clean_mode,
        allowed_widget_origins,
    )
    await log_audit_event(
        tenant["tenant_id"], "billing.preferences_updated", "user", str(tenant["user_id"]),
        tenant["user_email"], "tenant", tenant["tenant_id"], _get_client_ip(request),
        after_data={
            "default_currency": clean_def,
            "billing_currency": clean_bill,
            "timezone": timezone,
            "overage_mode": clean_mode,
        },
    )
    return RedirectResponse(url="/billing?saved=Moneda,+zona+horaria+y+reglas+de+cuota+actualizadas", status_code=303)


@app.post("/billing/checkout")
async def billing_checkout(
    request: Request,
    plan: str = Form("growth"),
    billing: str = Form("monthly"),
    currency: str = Form(""),
    tenant: dict = Depends(require_permission("billing.manage")),
):
    verify_same_origin(request)
    return create_checkout_redirect(tenant, plan, billing, currency or tenant.get("billing_currency"))


@app.post("/billing/portal")
async def billing_portal(
    request: Request, tenant: dict = Depends(require_permission("billing.manage"))
):
    verify_same_origin(request)
    return create_customer_portal_redirect(tenant)


# --- Webhooks: Meta, Shopify, Google Ads & Web Forms ---
@app.get("/webhook")
async def verify_meta_webhook(
    request: Request,
    hub_mode: str | None = Query(None, alias="hub.mode"),
    hub_challenge: str | None = Query(None, alias="hub.challenge"),
    hub_verify_token: str | None = Query(None, alias="hub.verify_token"),
):
    client_ip = _get_client_ip(request)
    ok_rl, _ = await check_rate_limit(f"wh:meta_verify:{client_ip}", max_requests=30, window_seconds=60)
    if not ok_rl:
        raise HTTPException(status_code=429, detail="Rate limit exceeded")
    if (
        hub_mode == "subscribe"
        and VERIFY_TOKEN
        and hub_verify_token
        and secrets.compare_digest(hub_verify_token, VERIFY_TOKEN)
    ):
        return int(hub_challenge) if hub_challenge and hub_challenge.isdigit() else hub_challenge
    raise HTTPException(status_code=403, detail="Invalid verification token")


async def _dispatch_meta_webhook_events(
    events: list[dict],
    background_tasks: BackgroundTasks,
    expected_tenant_id: str | None = None,
    client_ip: str = "",
) -> int:
    processed = 0
    for ev in events:
        if expected_tenant_id:
            ch_lookup = (
                "messenger"
                if ev.get("event_type") == "meta_lead_ad"
                else ("whatsapp" if ev.get("event_type") == "whatsapp_echo" else ev.get("channel", "whatsapp"))
            )
            acct_id = str(ev.get("channel_account_id") or "").strip()
            matched = await resolve_agent_for_webhook(
                ch_lookup, acct_id, expected_tenant_id=expected_tenant_id
            )
            if not matched:
                await log_security_event(
                    "webhook.cross_tenant_account_ignored",
                    tenant_id=expected_tenant_id,
                    actor_type="webhook",
                    entity_type="meta_webhook",
                    ip_address=client_ip,
                    details={"channel": ch_lookup, "channel_account_id": acct_id[:60]},
                )
                continue

        if await is_duplicate_message(ev["message_id"]):
            continue
        processed += 1

        if ev.get("event_type") == "meta_lead_ad":
            lead_job = {
                "event_type": "meta_lead_ad",
                "leadgen_id": ev["leadgen_id"],
                "channel_account_id": ev["channel_account_id"],
            }
            if expected_tenant_id:
                lead_job["expected_tenant_id"] = expected_tenant_id
            await enqueue_job(lead_job)
        elif ev.get("event_type") == "whatsapp_echo":
            echo_job = {
                "event_type": "whatsapp_echo",
                "channel": "whatsapp",
                "channel_account_id": ev["channel_account_id"],
                "user_phone": ev["user_phone"],
                "text": ev["text"][:MAX_MESSAGE_CHARS],
            }
            if expected_tenant_id:
                echo_job["expected_tenant_id"] = expected_tenant_id
            if not await enqueue_job(echo_job):
                background_tasks.add_task(
                    process_whatsapp_echo,
                    ev["user_phone"],
                    ev["text"][:MAX_MESSAGE_CHARS],
                    ev["channel_account_id"],
                    expected_tenant_id,
                )
        else:
            job = {
                "event_type": "chat_message",
                "channel": ev["channel"],
                "channel_account_id": ev["channel_account_id"],
                "sender_id": ev["sender_id"],
                "sender_name": ev["sender_name"],
                "text": ev["text"][:MAX_MESSAGE_CHARS],
                "media_type": ev.get("media_type", ""),
            }
            if expected_tenant_id:
                job["expected_tenant_id"] = expected_tenant_id
            if not await enqueue_job(job):
                background_tasks.add_task(
                    process_incoming_message,
                    ev["sender_id"],
                    ev["sender_name"],
                    ev["text"][:MAX_MESSAGE_CHARS],
                    ev["channel"],
                    ev["channel_account_id"],
                    None,
                    None,
                    None,
                    ev.get("media_type", ""),
                    expected_tenant_id,
                )
    return processed


@app.post("/webhook")
async def unified_meta_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_hub_signature_256: str | None = Header(None),
):
    client_ip = _get_client_ip(request)
    ok_rl, _ = await check_rate_limit(f"wh:meta:{client_ip}", max_requests=120, window_seconds=60)
    if not ok_rl:
        raise HTTPException(status_code=429, detail="Webhook rate limit exceeded")
    raw_body = await request.body()
    if len(raw_body) > 250_000:
        raise HTTPException(status_code=413, detail="Payload too large")
    if not verify_meta_signature(raw_body, x_hub_signature_256):
        await log_security_event(
            "webhook.invalid_signature",
            actor_type="webhook",
            entity_type="meta_webhook",
            ip_address=client_ip,
            details={"path": "/webhook", "has_signature_header": bool(x_hub_signature_256)},
        )
        raise HTTPException(status_code=401, detail="Invalid HMAC signature")

    payload = await request.json()
    events = parse_meta_webhook(payload)
    await _dispatch_meta_webhook_events(events, background_tasks, expected_tenant_id=None, client_ip=client_ip)
    return {"status": "accepted", "events_processed": len(events)}


@app.get("/webhook/{tenant_id}")
async def verify_tenant_meta_webhook(
    tenant_id: str,
    request: Request,
    hub_mode: str | None = Query(None, alias="hub.mode"),
    hub_challenge: str | None = Query(None, alias="hub.challenge"),
    hub_verify_token: str | None = Query(None, alias="hub.verify_token"),
):
    client_ip = _get_client_ip(request)
    ok_rl, _ = await check_rate_limit(
        f"wh:meta_verify:{tenant_id}:{client_ip}", max_requests=30, window_seconds=60
    )
    if not ok_rl:
        raise HTTPException(status_code=429, detail="Rate limit exceeded")
    tenant = await get_tenant_by_id(tenant_id.strip())
    expected_tok = (tenant.get("webhook_verify_token") or "").strip() if tenant else ""
    if (
        hub_mode == "subscribe"
        and expected_tok
        and hub_verify_token
        and secrets.compare_digest(hub_verify_token, expected_tok)
    ):
        return int(hub_challenge) if hub_challenge and hub_challenge.isdigit() else hub_challenge
    raise HTTPException(status_code=403, detail="Invalid verification token")


@app.post("/webhook/{tenant_id}")
async def tenant_meta_webhook(
    tenant_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    x_hub_signature_256: str | None = Header(None),
):
    clean_tid = tenant_id.strip()
    client_ip = _get_client_ip(request)
    ok_rl, _ = await check_rate_limit(
        f"wh:meta:{clean_tid}:{client_ip}", max_requests=120, window_seconds=60
    )
    if not ok_rl:
        raise HTTPException(status_code=429, detail="Webhook rate limit exceeded")
    raw_body = await request.body()
    if len(raw_body) > 250_000:
        raise HTTPException(status_code=413, detail="Payload too large")

    tenant = await get_tenant_by_id(clean_tid)
    tenant_secret = (tenant.get("meta_app_secret") or "").strip() if tenant else ""
    if not verify_meta_signature(raw_body, x_hub_signature_256, secret_override=tenant_secret):
        await log_security_event(
            "webhook.invalid_signature",
            tenant_id=clean_tid if tenant else "",
            actor_type="webhook",
            entity_type="meta_webhook_tenant",
            ip_address=client_ip,
            details={
                "path": f"/webhook/{clean_tid}",
                "tenant_found": bool(tenant),
                "has_signature_header": bool(x_hub_signature_256),
            },
        )
        raise HTTPException(status_code=401, detail="Invalid HMAC signature")

    payload = await request.json()
    events = parse_meta_webhook(payload)
    processed = await _dispatch_meta_webhook_events(
        events, background_tasks, expected_tenant_id=clean_tid, client_ip=client_ip
    )
    return {"status": "accepted", "tenant_id": clean_tid, "events_processed": processed}


@app.post("/webhooks/shopify/{tenant_id}")
async def shopify_store_webhook(
    tenant_id: str,
    request: Request,
    x_shopify_hmac_sha256: str | None = Header(None),
    x_shopify_topic: str = Header(""),
):
    client_ip = _get_client_ip(request)
    ok_rl, _ = await check_rate_limit(
        f"wh:shopify:{tenant_id}:{client_ip}", max_requests=60, window_seconds=60
    )
    if not ok_rl:
        raise HTTPException(status_code=429, detail="Webhook rate limit exceeded")
    raw_body = await request.body()
    if len(raw_body) > 250_000:
        raise HTTPException(status_code=413, detail="Payload too large")
    tenant = await get_tenant_by_id(tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    if not verify_shopify_hmac(raw_body, x_shopify_hmac_sha256, tenant.get("shopify_webhook_secret", "")):
        raise HTTPException(status_code=401, detail="Invalid Shopify HMAC signature")
    is_sub_ok = has_active_subscription(tenant) or await tenant_has_superadmin_owner(tenant_id)
    if not is_sub_ok:
        raise HTTPException(status_code=402, detail="Active subscription required")

    data = await request.json()
    customer = data.get("customer") or {}
    name = f"{customer.get('first_name', '')} {customer.get('last_name', '')}".strip() or "Cliente Shopify"
    email = (data.get("email") or customer.get("email") or "").strip()
    phone = (data.get("phone") or customer.get("phone") or (data.get("shipping_address") or {}).get("phone") or "").strip()
    products_txt = ", ".join(li.get("title", "") for li in data.get("line_items", []) if li.get("title")[:4]) or "Productos"

    if "checkouts" in x_shopify_topic:
        summary = f"Carrito abandonado en Shopify ({products_txt}) - Total: {data.get('total_price', '')} {data.get('currency', '')}"
        await save_lead(tenant_id, "shopify", phone or email or "shopify_checkout", name, "Carrito Abandonado", summary)
        await enqueue_funnel_runs_for_trigger(tenant_id, "shopify_abandoned_cart", name, phone, email, summary)
    elif "orders" in x_shopify_topic:
        summary = f"Nuevo pedido Shopify {data.get('name', '#Pedido')} ({products_txt})"
        await enqueue_funnel_runs_for_trigger(tenant_id, "shopify_new_order", name, phone, email, summary)
    return {"status": "received", "topic": x_shopify_topic}


async def _ingest_google_ads_lead(tenant: dict, data: dict, query_key: str = "") -> dict:
    expected_key = (tenant.get("webhook_lead_key") or "").strip()
    if not expected_key:
        raise HTTPException(status_code=403, detail="Lead webhook key not initialized")
    if not (has_active_subscription(tenant) or await tenant_has_superadmin_owner(tenant.get("tenant_id", ""))):
        raise HTTPException(status_code=402, detail="Active subscription required")

    provided_key = str(data.get("google_key") or query_key or "")
    if not provided_key or not secrets.compare_digest(provided_key, expected_key):
        await log_security_event(
            "webhook.invalid_google_key",
            tenant_id=tenant.get("tenant_id", ""),
            actor_type="webhook",
            entity_type="google_ads_webhook",
            details={"key_provided": bool(provided_key)},
        )
        raise HTTPException(status_code=401, detail="Invalid Google Ads webhook key")

    fields: dict[str, str] = {}
    for col in data.get("user_column_data", []) or []:
        cid = str(col.get("column_id") or col.get("column_name") or "").strip().upper()
        val = str(col.get("string_value") or "").strip()
        if cid and val:
            fields[cid] = val

    first_n = fields.get("FIRST_NAME", "")
    last_n = fields.get("LAST_NAME", "")
    combined_name = f"{first_n} {last_n}".strip()
    name = (fields.get("FULL_NAME") or combined_name or "Lead Google Ads")[:80]
    phone = (fields.get("PHONE_NUMBER") or fields.get("USER_PHONE") or "")[:30]
    email = (fields.get("EMAIL") or fields.get("WORK_EMAIL") or "")[:120]

    lead_ext_id = str(data.get("lead_id") or "").strip()[:120]
    campaign_id = str(data.get("campaign_id") or "").strip()[:120]
    campaign_name = str(data.get("campaign_name") or "").strip()[:120]
    campaign_label = campaign_name or (f"Campaña {campaign_id}" if campaign_id else "Google Ads")
    gcl_id = str(data.get("gcl_id") or data.get("gclid") or "").strip()[:160]
    form_id = str(data.get("form_id") or "").strip()[:80]

    contact_id = phone or email or lead_ext_id or "google_ads_lead"
    details_txt = ", ".join(f"{k}: {v}" for k, v in fields.items() if v)
    meta_parts = [f"Google Ads · {campaign_label}"]
    if lead_ext_id:
        meta_parts.append(f"lead_id: {lead_ext_id}")
    if gcl_id:
        meta_parts.append(f"gclid: {gcl_id}")
    if form_id:
        meta_parts.append(f"form: {form_id}")
    summary = " | ".join(meta_parts) + (f" | {details_txt}" if details_txt else "")

    tid = tenant["tenant_id"]
    service_lbl = f"Google Ads · {campaign_label}"[:120]
    lead_id = await save_lead(
        tenant_id=tid,
        channel="google_ads",
        user_phone=contact_id,
        client_name=name,
        service_needed=service_lbl,
        project_goal=summary[:500],
        utm_source="google_ads",
        utm_medium="cpc",
        utm_campaign=campaign_label,
        gclid=gcl_id,
        external_lead_id=lead_ext_id,
    )
    # Create/update contact thread so it also appears immediately in /inbox
    inbox_text = f"Nuevo lead de Google Ads ({campaign_label}). {details_txt or 'Formulario completado.'}"
    await save_message(
        tid, "google_ads", contact_id, name, f"Cliente: {name}", inbox_text[:1500], "sales_inquiry"
    )
    runs = await enqueue_funnel_runs_for_trigger(
        tid, "google_lead_ad", name, phone, email, summary[:900]
    )
    await inbox_hub.publish(
        tid,
        "inbox.message",
        {
            "channel": "google_ads",
            "user_phone": contact_id,
            "customer_name": name,
            "sender": f"Cliente: {name}",
            "content": inbox_text[:1500],
        },
    )
    await inbox_hub.publish(
        tid,
        "inbox.lead_updated",
        {"lead_id": lead_id, "channel": "google_ads", "user_phone": contact_id},
    )
    return {
        "status": "received",
        "source": "google_ads",
        "lead_id": lead_id,
        "campaign": campaign_label,
        "gclid": gcl_id,
        "funnels_triggered": len(runs),
    }


@app.post("/webhooks/google-ads/{tenant_slug}")
async def google_ads_lead_form_webhook(
    tenant_slug: str, request: Request, key: str = Query("")
):
    client_ip = _get_client_ip(request)
    ok_rl, _ = await check_rate_limit(
        f"wh:gads:{tenant_slug}:{client_ip}", max_requests=60, window_seconds=60
    )
    if not ok_rl:
        raise HTTPException(status_code=429, detail="Webhook rate limit exceeded")
    raw_body = await request.body()
    if len(raw_body) > 100_000:
        raise HTTPException(status_code=413, detail="Payload too large")
    tenant = await get_tenant_by_id(tenant_slug)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    data = await request.json()
    return await _ingest_google_ads_lead(tenant, data, query_key=key)


@app.post("/webhooks/leads/{tenant_id}")
async def google_ads_and_web_form_webhook(
    tenant_id: str, request: Request, key: str = Query("")
):
    client_ip = _get_client_ip(request)
    ok_rl, _ = await check_rate_limit(
        f"wh:leads:{tenant_id}:{client_ip}", max_requests=60, window_seconds=60
    )
    if not ok_rl:
        raise HTTPException(status_code=429, detail="Webhook rate limit exceeded")
    raw_body = await request.body()
    if len(raw_body) > 100_000:
        raise HTTPException(status_code=413, detail="Payload too large")
    tenant = await get_tenant_by_id(tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    expected_key = (tenant.get("webhook_lead_key") or "").strip()
    if not expected_key:
        raise HTTPException(status_code=403, detail="Lead webhook key not initialized")
    if not (has_active_subscription(tenant) or await tenant_has_superadmin_owner(tenant.get("tenant_id", ""))):
        raise HTTPException(status_code=402, detail="Active subscription required")

    data = await request.json()
    if "user_column_data" in data:
        return await _ingest_google_ads_lead(tenant, data, query_key=key)

    provided_key = str(key or data.get("api_key") or request.headers.get("x-lead-key") or "")
    if not secrets.compare_digest(provided_key, expected_key):
        raise HTTPException(status_code=401, detail="Invalid form webhook key")
    if not (has_active_subscription(tenant) or await tenant_has_superadmin_owner(tenant_id)):
        raise HTTPException(status_code=402, detail="Active subscription required")
    name = str(data.get("name") or data.get("nombre") or "Lead Formulario Web")[:80]
    phone = str(data.get("phone") or data.get("telefono") or data.get("whatsapp") or "")[:30]
    email = str(data.get("email") or data.get("correo") or "")[:120]
    message = str(data.get("message") or data.get("mensaje") or data.get("service") or "Consulta web")[:400]
    utm_source = str(data.get("utm_source") or "")[:120]
    utm_medium = str(data.get("utm_medium") or "")[:120]
    utm_campaign = str(data.get("utm_campaign") or "")[:160]
    gclid = str(data.get("gclid") or data.get("gcl_id") or "")[:160]
    source, trigger, summary = "web_form", "web_form_lead", f"Formulario Web: {message}"

    await save_lead(
        tenant_id,
        source,
        phone or email or "lead",
        name,
        source,
        summary[:500],
        utm_source=utm_source,
        utm_medium=utm_medium,
        utm_campaign=utm_campaign,
        gclid=gclid,
    )
    runs = await enqueue_funnel_runs_for_trigger(tenant_id, trigger, name, phone, email, summary[:900])
    return {"status": "received", "source": source, "funnels_triggered": len(runs)}


# --- Omnichannel Inbox (Todos los roles; simulador solo Dueño/Admin) ---
@app.get("/inbox", response_class=HTMLResponse)
async def omnichannel_inbox(
    saved: str = "",
    error: str = "",
    tenant: dict = Depends(require_permission("inbox.operate")),
):
    tenant_id = tenant["tenant_id"]
    can_sim = has_permission(tenant["user_role"], "inbox.simulate")
    agents = await list_tenant_agents(tenant_id)
    conversations, leads = await fetch_dashboard_data(tenant_id)

    escalated_count = sum(1 for c in conversations if c["ai_paused"])
    agent_options = "".join(
        f'<option value="{a["id"]}">{html.escape(a["agent_name"])} ({html.escape(a["channel"])})</option>'
        for a in agents if a["is_active"]
    ) or '<option value="">Crea un agente primero</option>'

    leads_by_phone: dict[str, list[dict]] = {}
    for l in leads:
        leads_by_phone.setdefault(l["user_phone"], []).append(l)

    def _clean_sender_py(raw: str) -> str:
        s = str(raw or "")
        for pfx in ("👤 ", "🤖 ", "🎧 ", "⚙️ ", "🚀 ", "📲 ", "🔴 ", "🟢 ", "🚨 "):
            if s.startswith(pfx):
                s = s[len(pfx):]
        return s.strip()

    def _is_inbound_py(raw: str) -> bool:
        s = str(raw or "")
        return s.startswith("👤") or s.startswith("Cliente:")

    def _lead_card_html(l: dict, is_global: bool = False) -> str:
        mode = l.get("handler_mode") or "ai"
        pill_cls = (
            "lead-pill-human"
            if mode == "human"
            else ("lead-pill-escalated" if mode == "escalated" else "lead-pill-ai")
        )
        h_badge = _clean_sender_py(l.get("handler_badge") or "Atendido por IA")
        h_name = l.get("handler_name") or ""
        h_txt = f"{h_badge} · {h_name}" if h_name else h_badge
        st = l.get("status") or "Nuevo"
        ch_for_conv = l.get("conv_channel") or l.get("channel") or "whatsapp"
        target_key = html.escape(f"{ch_for_conv}::{l['user_phone']}", quote=True)
        top_line = (
            f"<strong>{html.escape(l['client_name'])}</strong>"
            f"<span class='lead-pill lead-pill-status'>{html.escape(st)}</span>"
            if is_global
            else f"<span style='color:var(--brand);font-weight:700;'>{html.escape(l['service_needed'])}</span>"
            f"<span class='lead-pill lead-pill-status'>{html.escape(st)}</span>"
        )
        sub_line = (
            f"<div style='color:var(--brand);font-size:11.5px;font-weight:600;'>{html.escape(l['service_needed'])}</div>"
            f"<div style='color:var(--muted);font-size:11px;'>{html.escape(l['channel'])} · {html.escape(l['user_phone'])}</div>"
            if is_global
            else f"<div style='color:var(--muted);font-size:11.5px;margin-top:2px;'>{html.escape(str(l.get('project_goal', ''))[:90])}</div>"
        )
        attr_chips = ""
        if l.get("utm_campaign") or l.get("utm_source") or l.get("gclid"):
            chips = []
            if l.get("utm_source"):
                chips.append(f"<span class='attr-chip'>{html.escape(l['utm_source'])}</span>")
            if l.get("utm_campaign"):
                chips.append(f"<span class='attr-chip'>{html.escape(l['utm_campaign'][:26])}</span>")
            if l.get("gclid"):
                chips.append(f"<span class='attr-chip'>gclid</span>")
            attr_chips = f"<div style='display:flex;flex-wrap:wrap;gap:4px;margin-top:5px;'>{''.join(chips)}</div>"
        return (
            f'<button type="button" class="lead-card" data-lead-id="{l["id"]}" '
            f'data-conv-key="{target_key}" data-is-global="{"1" if is_global else "0"}">'
            f'<div class="lead-card-top">{top_line}</div>'
            f"{sub_line}{attr_chips}"
            f'<div class="lead-meta-row"><span class="lead-pill {pill_cls}">{html.escape(h_txt)}</span></div>'
            f"</button>"
        )

    recent_leads_global = "".join(
        _lead_card_html(l, is_global=True) for l in leads[:8]
    ) or "<div style='color:var(--muted);font-size:12px;'>Sin leads recientes aún.</div>"

    list_html = threads_html = ctxs_html = ""
    for idx, conv in enumerate(conversations):
        phone, ch = conv["user_phone"], conv["channel"]
        cname, paused = conv.get("customer_name") or phone, conv["ai_paused"]
        active_cls = " active" if idx == 0 else ""
        ch_label, ch_bg, ch_fg = CHANNEL_BADGES.get(ch, (ch, "var(--card-2)", "var(--text)"))
        initial = html.escape((cname[:1] or phone[:1] or "U").upper())
        msgs = conv["messages"]
        last_msg = msgs[-1] if msgs else {"content": "Sin mensajes todavía", "time": ""}
        search_blob = html.escape(f"{cname} {phone} {ch} {last_msg.get('content', '')}", quote=True)

        conv_key = html.escape(f"{ch}::{phone}", quote=True)
        list_html += f"""
        <button type="button" class="conv-row{active_cls}" data-idx="{idx}" data-key="{conv_key}" data-channel="{html.escape(ch)}" data-search="{search_blob}">
          <div class="avatar">{initial}</div>
          <div class="conv-meta">
            <div class="conv-top">
              <strong style="display:flex;align-items:center;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;"><span class="status-dot {'paused' if paused else 'ok'}"></span>{html.escape(cname)}</strong>
              <span style="font-size:11px;color:var(--muted);" class="tabular">{html.escape(str(last_msg.get('time', '')))}</span>
            </div>
            <div style="margin-top:3px;"><span class="badge" style="background:{ch_bg};color:{ch_fg};padding:2px 7px;font-size:10px;">{html.escape(ch_label)}</span></div>
            <div class="conv-preview">{html.escape(str(last_msg.get('content', ''))[:65])}</div>
          </div>
        </button>
        """

        bubbles = "".join(
            f'<div class="bubble-wrap {"in" if _is_inbound_py(m.get("sender", "")) else "out"}">'
            f'<div class="bubble-meta">{html.escape(_clean_sender_py(m.get("sender", "")))} · {html.escape(str(m.get("time", "")))}</div>'
            f'<div class="bubble">{html.escape(str(m.get("content", "")))}</div></div>'
            for m in msgs
        )
        status_badge = (
            '<span class="badge" style="background:var(--danger-soft);color:var(--danger);">Control humano</span>'
            if paused
            else '<span class="badge" style="background:var(--brand-soft);color:var(--brand);">Asistente activo</span>'
        )
        header_ctrl_btn = (
            f'<button type="button" data-ai-toggle="resume" data-channel="{html.escape(ch, quote=True)}" '
            f'data-phone="{html.escape(phone, quote=True)}" class="btn btn-primary" '
            f'style="padding:5px 11px;min-height:32px;font-size:12px;">Devolver control a IA</button>'
            if paused
            else f'<button type="button" data-ai-toggle="takeover" data-channel="{html.escape(ch, quote=True)}" '
            f'data-phone="{html.escape(phone, quote=True)}" class="btn btn-ghost" '
            f'style="padding:5px 11px;min-height:32px;font-size:12px;">Tomar control humano</button>'
        )

        threads_html += f"""
        <div class="thread-pane{active_cls}" data-idx="{idx}" data-key="{conv_key}">
          <div class="thread-head">
            <div class="thread-head-left">
              <button type="button" class="mobile-thread-btn" data-mobile-back="1" aria-label="Volver">{UI_ICONS["arrow_left"]}</button>
              <div class="avatar">{initial}</div>
              <div style="min-width:0;flex:1;">
                <div class="thread-cname" style="font-weight:700;font-size:14px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">{html.escape(cname)}</div>
                <div style="font-size:11.5px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">{html.escape(phone)} · {html.escape(ch_label)}</div>
              </div>
              <button type="button" class="mobile-thread-btn" data-mobile-ctx="1">{UI_ICONS["info"]}<span>Info / CRM</span></button>
            </div>
            <div class="thread-head-actions">
              <div class="thread-status-wrap" data-paused="{'true' if paused else 'false'}" style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">{status_badge}{header_ctrl_btn}</div>
            </div>
          </div>
          <div class="thread-msgs" data-msg-count="{len(msgs)}">{bubbles or "<div style='color:var(--muted);font-size:13px;'>Sin mensajes todavía.</div>"}</div>
          <form method="post" action="/inbox/reply" class="composer">
            <input type="hidden" name="channel" value="{html.escape(ch)}"><input type="hidden" name="user_phone" value="{html.escape(phone)}">
            <input class="input" name="reply_text" maxlength="1500" placeholder="Responder como {html.escape(tenant['user_name'])}..." required>
            <button type="submit" class="btn btn-primary">Enviar</button>
          </form>
        </div>
        """

        lead_items = "".join(
            _lead_card_html(l, is_global=False)
            for l in leads_by_phone.get(phone, [])
        ) or "<div style='color:var(--muted);'>Sin ficha calificada aún.</div>"

        ctx_ctrl_html = (
            f'<div style="margin-bottom:6px;"><span class="badge" style="background:var(--danger-soft);color:var(--danger);">Control humano activo</span></div>'
            f'<button type="button" data-ai-toggle="resume" data-channel="{html.escape(ch, quote=True)}" '
            f'data-phone="{html.escape(phone, quote=True)}" class="btn btn-primary" style="width:100%;font-size:12px;">Devolver control a IA</button>'
            if paused
            else f'<button type="button" data-ai-toggle="takeover" data-channel="{html.escape(ch, quote=True)}" '
            f'data-phone="{html.escape(phone, quote=True)}" class="btn btn-ghost" style="width:100%;font-size:12px;">Tomar control humano</button>'
        )

        ctxs_html += f"""
        <div class="ctx-pane{active_cls}" data-idx="{idx}" data-key="{conv_key}">
          <div class="ctx-box">
            <div class="ctx-title">Perfil de contacto</div>
            <div style="font-weight:700;font-size:14px;">{html.escape(cname)}</div>
            <div style="color:var(--muted);margin-top:2px;">{html.escape(phone)}</div>
            <div style="margin-top:8px;"><span class="badge" style="background:{ch_bg};color:{ch_fg};">{html.escape(ch_label)}</span></div>
            <div class="ctx-control-wrap" data-paused="{'true' if paused else 'false'}" style="margin-top:10px;">{ctx_ctrl_html}</div>
          </div>
          <div class="ctx-box"><div class="ctx-title">CRM · Leads de este contacto</div><div class="ctx-contact-leads">{lead_items}</div></div>
          <div class="ctx-box"><div class="ctx-title">Últimos leads globales</div><div class="ctx-global-leads">{recent_leads_global}</div></div>
        </div>
        """

    is_active_sub = has_active_subscription(tenant)
    configured_channels_count = sum(1 for a in agents if is_channel_configured(a, tenant))
    empty_inbox_cta = (
        '<div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;margin-top:16px;">'
        '<a href="/billing" class="btn btn-primary">Activar plan y encender IA</a>'
        '<a href="/billing#vip-setup" class="btn btn-ghost">Configuración Llave en Mano ($1,000 USD)</a>'
        '</div>'
        if not is_active_sub
        else (
            '<div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;margin-top:16px;">'
            '<a href="/agents" class="btn btn-primary">Conectar WhatsApp, Instagram o Messenger</a>'
            '</div>'
        )
    )
    inbox_body = (
        f"""
        <div id="ibxCtxBackdrop" class="ctx-backdrop" aria-hidden="true"></div>
        <div id="inboxShell" class="inbox-shell" data-mobile-view="list">
          <div class="ibx-col ibx-list-col">
            <div class="ibx-list-head">
              <input class="input" id="ibxSearch" placeholder="Buscar nombre, teléfono o texto..." style="padding:8px 11px;font-size:13px;">
              <div class="filter-pills">
                <button type="button" class="fpill active" data-filter="all">Todos</button>
                <button type="button" class="fpill" data-filter="whatsapp">WA</button>
                <button type="button" class="fpill" data-filter="instagram">IG</button>
                <button type="button" class="fpill" data-filter="messenger">FB</button>
                <button type="button" class="fpill" data-filter="google_ads">Google Ads</button>
                <button type="button" class="fpill" data-filter="sms">SMS</button>
                <button type="button" class="fpill" data-filter="web_widget">Web</button>
              </div>
            </div>
            <div class="conv-scroll">{list_html}</div>
          </div>
          <div class="ibx-col" id="ibxThreadsCol" data-agent-name="{html.escape(tenant['user_name'], quote=True)}">{threads_html}</div>
          <aside class="ibx-col ibx-ctx-col" id="ibxCtxCol">
            <div class="ctx-mobile-head">
              <strong style="font-size:14px;">Info y CRM del contacto</strong>
              <button type="button" id="ibxCtxCloseBtn" class="btn btn-ghost" style="min-height:36px;padding:4px 10px;">{UI_ICONS["x"]}</button>
            </div>
            {ctxs_html}
          </aside>
        </div>
        """
        if conversations
        else f'<div class="card" style="text-align:center;padding:48px 24px;"><h3 style="margin:0 0 8px;">Tu bandeja omnicanal está lista</h3><p style="color:var(--muted);font-size:14px;margin:0;">Cuando conectes tus canales y lleguen conversaciones de clientes aparecerán aquí en tiempo real.</p>{empty_inbox_cta}</div>'
    )

    sim_btn = (
        (
            f'<button type="button" id="toggleSimBtn" class="btn btn-primary">{UI_ICONS["sliders"]}<span>Simulador</span></button>'
            if is_active_sub
            else f'<button type="button" class="btn btn-primary" data-paywall-lock="el Simulador con IA">{UI_ICONS["lock"]}<span>Simulador</span></button>'
        )
        if can_sim
        else ""
    )
    sim_box = (
        f"""
        <div id="simPanel" class="card sim-panel">
          <div style="font-size:13px;font-weight:700;margin-bottom:10px;">Simulador multicanal</div>
          <form method="post" action="/inbox/simulate" style="display:flex;gap:10px;flex-wrap:wrap;">
            <select name="agent_id" class="select" style="flex:1;min-width:200px;" required>{agent_options}</select>
            <input class="input" name="user_phone" value="+524421112233" maxlength="40" style="width:160px;">
            <input class="input" name="text" maxlength="1500" placeholder="Ej: Hola, quiero cotizar..." required style="flex:2;min-width:200px;">
            <button type="submit" class="btn btn-primary">Enviar prueba</button>
          </form>
        </div>
        """
        if (can_sim and is_active_sub)
        else ""
    )

    lead_drawer_html = f"""
    <div id="crmLeadBackdrop" class="crm-drawer-backdrop" role="dialog" aria-modal="true" aria-labelledby="crmLeadTitle">
      <div id="crmLeadDrawer" class="crm-drawer">
        <div class="crm-drawer-head">
          <div>
            <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.06em;color:var(--brand);">Ficha CRM</div>
            <h3 id="crmLeadTitle" style="margin:3px 0 2px;font-size:18px;">Detalle de lead</h3>
            <div id="crmLeadSub" style="font-size:12px;color:var(--muted);"></div>
          </div>
          <button type="button" id="crmLeadClose" class="btn btn-ghost" style="padding:5px 10px;min-height:36px;" aria-label="Cerrar">{UI_ICONS["x"]}</button>
        </div>
        <div id="crmLeadBody" class="crm-drawer-body"></div>
      </div>
    </div>
    """

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px;flex-wrap:wrap;gap:10px;">
      <div>
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
          <h1 style="margin:0;font-size:23px;">Inbox Omnicanal & CRM</h1>
          <span id="wsStatusBadge" class="badge" style="background:var(--warning-soft);color:var(--warning);">Conectando...</span>
        </div>
        <div style="font-size:12.5px;color:var(--muted);">Atención híbrida automatizada y equipo comercial con control en un toque.</div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">{sim_btn}<a href="/inbox" class="btn btn-ghost">{UI_ICONS["refresh"]}<span>Actualizar</span></a></div>
    </div>
    {_notice_box(saved, "ok")}{_notice_box(error, "err")}
    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-lbl">Conversaciones</div><div class="kpi-val" id="kpiConvs">{len(conversations)}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">En control humano</div><div class="kpi-val" id="kpiEscalated" style="color:{'var(--danger)' if escalated_count else 'var(--brand)'};">{escalated_count}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Leads en CRM</div><div class="kpi-val" id="kpiLeads" style="color:var(--info);">{len(leads)}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Canales activos</div><div class="kpi-val" id="kpiAgents" style="color:var(--brand);">{configured_channels_count}</div></div>
    </div>
    {sim_box}{inbox_body}{lead_drawer_html}{INBOX_JS}
    """
    return HTMLResponse(
        content=_shell(tenant, "inbox", "Inbox Omnicanal", body),
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/inbox/simulate")
async def inbox_simulate(
    request: Request,
    agent_id: int = Form(...),
    user_phone: str = Form(...),
    text: str = Form(...),
    tenant: dict = Depends(require_permission("inbox.simulate")),
):
    verify_same_origin(request)
    if not has_active_subscription(tenant):
        raise SubscriptionRequiredError(tenant, "el Simulador con IA")
    clean_phone, clean_text = user_phone.strip()[:40], text.strip()[:MAX_MESSAGE_CHARS]
    bucket = int(time.time() // 15)
    auto_id = "sim." + hashlib.sha256(
        f"{tenant['tenant_id']}:{agent_id}:{clean_phone}:{clean_text}:{bucket}".encode()
    ).hexdigest()[:16]
    if not await is_duplicate_message(auto_id):
        await process_incoming_message(
            clean_phone, "Prospecto Demo", clean_text,
            tenant_id_override=tenant["tenant_id"], agent_id_override=agent_id,
        )
    return RedirectResponse(url="/inbox", status_code=303)


@app.post("/inbox/reply")
async def human_reply(
    request: Request,
    channel: str = Form("whatsapp"),
    user_phone: str = Form(...),
    reply_text: str = Form(...),
    tenant: dict = Depends(require_permission("inbox.operate")),
):
    verify_same_origin(request)
    if not has_active_subscription(tenant):
        raise SubscriptionRequiredError(tenant, "enviar respuestas en vivo desde el Inbox")
    tenant_id = tenant["tenant_id"]
    clean_reply = reply_text.strip()[:MAX_MESSAGE_CHARS]
    sender_label = f"Asesor: {tenant['user_name']}"
    await save_message(
        tenant_id, channel, user_phone, "Usuario", sender_label, clean_reply, "human_reply"
    )
    await set_ai_paused(tenant_id, channel, user_phone, True)
    delivery = await send_outbound_message(tenant_id, channel, user_phone, clean_reply)
    await inbox_hub.publish(
        tenant_id,
        "inbox.message",
        {
            "channel": channel,
            "user_phone": user_phone,
            "sender": sender_label,
            "content": clean_reply,
            "ai_paused": True,
        },
    )
    if isinstance(delivery, dict) and not delivery.get("ok"):
        raw_detail = str(delivery.get("detail") or "Error desconocido de Meta Graph API").strip()[:220]
        ch_lbl = {"whatsapp": "WhatsApp", "instagram": "Instagram", "messenger": "Messenger"}.get(
            channel, channel
        )
        err_msg = f"No se pudo entregar en {ch_lbl} (Meta rechazó el envío): {raw_detail}"
        return RedirectResponse(url=f"/inbox?error={quote(err_msg, safe='')}", status_code=303)
    return RedirectResponse(url="/inbox", status_code=303)


@app.post("/inbox/resume")
async def resume_ai(
    request: Request,
    channel: str = Form("whatsapp"),
    user_phone: str = Form(...),
    tenant: dict = Depends(require_permission("inbox.operate")),
):
    verify_same_origin(request)
    if not has_active_subscription(tenant):
        raise SubscriptionRequiredError(tenant, "reactivar las respuestas automáticas con IA")
    tenant_id = tenant["tenant_id"]
    await set_ai_paused(tenant_id, channel, user_phone, False)
    sys_msg = f"Control devuelto al asistente por {tenant['user_name']}."
    await save_message(
        tenant_id, channel, user_phone, "Usuario", "Sistema",
        sys_msg, "system",
    )
    await inbox_hub.publish(
        tenant_id,
        "inbox.ai_status",
        {"channel": channel, "user_phone": user_phone, "ai_paused": False, "content": sys_msg},
    )
    return RedirectResponse(url="/inbox", status_code=303)


# --- Dedicated CRM & Pipeline (/crm) ---
CRM_PIPELINE_JS = """
<script>
  (function() {
    var STATUSES = ["Nuevo", "Calificado", "En Seguimiento", "Propuesta Enviada", "Ganado", "Perdido"];
    var STATUS_META = {
      "Nuevo": ["#2563eb", "rgba(37, 99, 235, 0.12)"],
      "Calificado": ["#087354", "rgba(8, 115, 84, 0.13)"],
      "En Seguimiento": ["#b45309", "rgba(180, 83, 9, 0.13)"],
      "Propuesta Enviada": ["#6d28d9", "rgba(109, 40, 217, 0.12)"],
      "Ganado": ["#087354", "rgba(8, 115, 84, 0.16)"],
      "Perdido": ["#dc2626", "rgba(220, 38, 38, 0.12)"]
    };
    var CHANNEL_BADGES_JS = {
      whatsapp: ["WA", "rgba(8, 115, 84, 0.14)", "#087354"],
      messenger: ["FB", "rgba(37, 99, 235, 0.14)", "#2563eb"],
      instagram: ["IG", "rgba(190, 24, 93, 0.13)", "#be185d"],
      web_widget: ["Web", "rgba(15, 118, 110, 0.14)", "#0f766e"],
      email_agent: ["Email", "rgba(71, 85, 105, 0.15)", "#475569"],
      sms: ["SMS", "rgba(109, 40, 217, 0.13)", "#6d28d9"],
      meta_lead_ads: ["Meta Ads", "rgba(190, 24, 93, 0.13)", "#be185d"],
      google_ads: ["Google Ads", "rgba(37, 99, 235, 0.14)", "#1d4ed8"],
      web_form: ["Form", "rgba(14, 116, 144, 0.14)", "#0e7490"],
      shopify: ["Shopify", "rgba(21, 128, 61, 0.14)", "#15803d"]
    };

    function esc(s) {
      return String(s == null ? "" : s)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
    }

    function renderAttrChips(l) {
      var parts = [];
      if (l.utm_source) parts.push('<span class="attr-chip">' + esc(l.utm_source) + '</span>');
      if (l.utm_campaign) parts.push('<span class="attr-chip">' + esc(String(l.utm_campaign).slice(0, 24)) + '</span>');
      if (l.gclid) parts.push('<span class="attr-chip">gclid: ' + esc(String(l.gclid).slice(0, 14)) + '</span>');
      return parts.length ? ('<div style="display:flex;flex-wrap:wrap;gap:4px;margin-top:5px;">' + parts.join("") + '</div>') : "";
    }

    var state = {
      view: "kanban",
      mobileStage: "all",
      items: [],
      team: [],
      draggingId: null,
      currentLeadId: null
    };
    try {
      var savedView = localStorage.getItem("crm_pipeline_view");
      if (savedView === "table" || savedView === "kanban") state.view = savedView;
    } catch (e) {}

    var qInp = document.getElementById("crmSearch");
    var chSel = document.getElementById("crmFilterChannel");
    var stSel = document.getElementById("crmFilterStatus");
    var hmSel = document.getElementById("crmFilterHandler");
    var asgSel = document.getElementById("crmFilterAssignee");
    var clearBtn = document.getElementById("crmClearFilters");
    var kanbanWrap = document.getElementById("crmKanbanWrap");
    var kanbanBoard = document.querySelector(".kanban-board");
    var stagePills = Array.prototype.slice.call(document.querySelectorAll(".stage-pill"));
    var tableWrap = document.getElementById("crmTableWrap");
    var tableBody = document.getElementById("crmTableBody");
    var btnKanban = document.getElementById("btnViewKanban");
    var btnTable = document.getElementById("btnViewTable");
    var exportLink = document.getElementById("crmExportCsvBtn");
    var wsBadge = document.getElementById("crmWsBadge");

    var drawerBackdrop = document.getElementById("crmLeadBackdrop");
    var drawerBody = document.getElementById("crmLeadBody");
    var drawerTitle = document.getElementById("crmLeadTitle");
    var drawerSub = document.getElementById("crmLeadSub");
    var drawerClose = document.getElementById("crmLeadClose");

    var modalBackdrop = document.getElementById("crmNewModalBackdrop");
    var openNewBtn = document.getElementById("crmNewLeadBtn");
    var closeNewBtn = document.getElementById("crmNewModalClose");
    var newForm = document.getElementById("crmNewLeadForm");
    var newFeedback = document.getElementById("crmNewLeadFeedback");

    function applyMobileStage(stage) {
      state.mobileStage = stage || "all";
      stagePills.forEach(function(p) {
        p.classList.toggle("active", p.getAttribute("data-stage-pill") === state.mobileStage);
      });
      if (!kanbanBoard) return;
      var single = state.mobileStage !== "all";
      kanbanBoard.classList.toggle("single-stage", single);
      kanbanBoard.querySelectorAll(".kanban-col").forEach(function(col) {
        col.classList.toggle("stage-selected", col.getAttribute("data-status") === state.mobileStage);
      });
    }
    stagePills.forEach(function(p) {
      p.addEventListener("click", function() {
        applyMobileStage(p.getAttribute("data-stage-pill") || "all");
      });
    });

    function setView(v) {
      state.view = v;
      try { localStorage.setItem("crm_pipeline_view", v); } catch (e) {}
      if (btnKanban) btnKanban.classList.toggle("active", v === "kanban");
      if (btnTable) btnTable.classList.toggle("active", v === "table");
      if (kanbanWrap) kanbanWrap.style.display = v === "kanban" ? "block" : "none";
      if (tableWrap) tableWrap.style.display = v === "table" ? "block" : "none";
    }
    if (btnKanban) btnKanban.addEventListener("click", function() { setView("kanban"); });
    if (btnTable) btnTable.addEventListener("click", function() { setView("table"); });
    setView(state.view);

    function currentFilterParams() {
      var p = new URLSearchParams();
      if (qInp && qInp.value.trim()) p.set("q", qInp.value.trim());
      if (chSel && chSel.value && chSel.value !== "all") p.set("channel", chSel.value);
      if (stSel && stSel.value && stSel.value !== "all") p.set("status", stSel.value);
      if (hmSel && hmSel.value && hmSel.value !== "all") p.set("handler_mode", hmSel.value);
      if (asgSel && asgSel.value && asgSel.value !== "all") p.set("assigned", asgSel.value);
      return p;
    }

    function updateExportHref() {
      if (!exportLink) return;
      var qs = currentFilterParams().toString();
      exportLink.setAttribute("href", "/api/v1/leads/export.csv" + (qs ? ("?" + qs) : ""));
    }

    function handlerMeta(l) {
      var m = l.handler_mode || "ai";
      if (m === "human") return ["lead-pill-human", "Humano", l.handler_name || ""];
      if (m === "escalated") return ["lead-pill-escalated", "Escalado", l.handler_name || ""];
      return ["lead-pill-ai", "Asistente", l.handler_name || ""];
    }

    function renderKpis(stats) {
      if (!stats) return;
      var map = {
        kpiCrmTotal: stats.total || 0,
        kpiCrmCalificado: stats.calificado || 0,
        kpiCrmSeguimiento: stats.en_seguimiento || 0,
        kpiCrmPropuesta: stats.propuesta_enviada || 0,
        kpiCrmGanado: stats.ganado || 0,
        kpiCrmConvRate: (stats.conversion_rate != null ? stats.conversion_rate : 0) + "%"
      };
      Object.keys(map).forEach(function(id) {
        var el = document.getElementById(id);
        if (el) el.textContent = String(map[id]);
      });
    }

    function moveLeadStage(leadId, newStatus) {
      var target = state.items.find(function(x) { return Number(x.id) === Number(leadId); });
      if (target && target.status === newStatus) return;
      fetch("/api/v1/leads/" + encodeURIComponent(leadId), {
        method: "PATCH",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: newStatus })
      })
        .then(function(r) { return r.ok ? r.json() : Promise.reject(); })
        .then(function() {
          fetchLeads();
          if (state.currentLeadId && Number(state.currentLeadId) === Number(leadId)) {
            loadLeadDetail(leadId, false);
          }
        })
        .catch(function() {});
    }

    function renderKanban(items) {
      var byStatus = {};
      STATUSES.forEach(function(st) { byStatus[st] = []; });
      items.forEach(function(l) {
        var st = STATUSES.indexOf(l.status) !== -1 ? l.status : "Nuevo";
        byStatus[st].push(l);
      });

      STATUSES.forEach(function(st) {
        var col = document.querySelector('.kanban-col[data-status="' + CSS.escape(st) + '"]');
        if (!col) return;
        var cnt = col.querySelector(".kanban-count");
        var body = col.querySelector(".kanban-col-body");
        var list = byStatus[st] || [];
        if (cnt) cnt.textContent = String(list.length);
        if (!body) return;

        if (!list.length) {
          body.innerHTML = "<div style='color:var(--muted);font-size:12px;text-align:center;padding:18px 8px;opacity:0.75;'>Sin oportunidades en esta etapa</div>";
          return;
        }

        body.innerHTML = list.map(function(l) {
          var chInfo = CHANNEL_BADGES_JS[l.channel] || [l.channel || "canal", "var(--card-2)", "var(--text)"];
          var hm = handlerMeta(l);
          var funnelChip = l.funnel
            ? '<span class="lead-pill" style="background:var(--info-soft);color:var(--info);">Embudo P' + esc(l.funnel.current_step) + '</span>'
            : "";
          var asgChip = l.assigned_user_name
            ? '<span style="font-size:11px;color:var(--muted);">Asesor: ' + esc(l.assigned_user_name) + '</span>'
            : "";
          var opts = STATUSES.map(function(s) {
            return '<option value="' + esc(s) + '"' + (s === st ? " selected" : "") + '>Etapa: ' + esc(s) + '</option>';
          }).join("");

          return '<div class="kanban-card" draggable="true" data-lead-id="' + esc(l.id) + '" data-status="' + esc(st) + '">' +
            '<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:6px;">' +
              '<strong style="font-size:13px;line-height:1.25;">' + esc(l.client_name) + '</strong>' +
              '<span class="badge" style="background:' + chInfo[1] + ';color:' + chInfo[2] + ';padding:2px 6px;font-size:10px;flex-shrink:0;">' + esc(chInfo[0]) + '</span>' +
            '</div>' +
            '<div style="font-size:11.5px;color:var(--muted);margin-top:2px;" class="tabular">' + esc(l.user_phone) + '</div>' +
            '<div style="font-size:12px;color:var(--brand);font-weight:600;margin-top:6px;">' + esc(l.service_needed) + '</div>' +
            renderAttrChips(l) +
            '<div class="lead-meta-row">' +
              '<span class="lead-pill ' + hm[0] + '">' + esc(hm[1]) + (hm[2] ? (' · ' + esc(hm[2].slice(0, 18))) : '') + '</span>' +
              funnelChip +
            '</div>' +
            (asgChip ? ('<div style="margin-top:5px;">' + asgChip + '</div>') : '') +
            '<select class="kanban-quick-sel" data-quick-move="' + esc(l.id) + '" aria-label="Mover etapa">' + opts + '</select>' +
          '</div>';
        }).join("");
      });
    }

    function renderTable(items) {
      if (!tableBody) return;
      if (!items.length) {
        tableBody.innerHTML = '<tr><td colspan="9" style="text-align:center;color:var(--muted);padding:28px;">No se encontraron leads con estos filtros.</td></tr>';
        return;
      }
      tableBody.innerHTML = items.map(function(l) {
        var chInfo = CHANNEL_BADGES_JS[l.channel] || [l.channel || "canal", "var(--card-2)", "var(--text)"];
        var hm = handlerMeta(l);
        var st = l.status || "Nuevo";
        var sm = STATUS_META[st] || ["var(--brand)", "var(--brand-soft)"];
        var funnelTxt = l.funnel
          ? (esc(l.funnel.funnel_name) + ' <span style="color:var(--muted);font-size:11px;">(Paso ' + esc(l.funnel.current_step) + ')</span>')
          : '<span style="color:var(--muted);">—</span>';
        return '<tr class="crm-table-row" data-lead-id="' + esc(l.id) + '">' +
          '<td><strong>' + esc(l.client_name) + '</strong>' + renderAttrChips(l) + '</td>' +
          '<td style="font-size:12px;color:var(--muted);">' + esc(l.user_phone) + '</td>' +
          '<td><span class="badge" style="background:' + chInfo[1] + ';color:' + chInfo[2] + ';font-size:10.5px;">' + esc(chInfo[0]) + '</span></td>' +
          '<td style="color:var(--brand);font-weight:600;font-size:12.5px;">' + esc(l.service_needed) + '</td>' +
          '<td><span class="badge" style="background:' + sm[1] + ';color:' + sm[0] + ';">' + esc(st) + '</span></td>' +
          '<td><span class="lead-pill ' + hm[0] + '">' + esc(hm[1]) + (hm[2] ? (' · ' + esc(hm[2])) : '') + '</span></td>' +
          '<td style="font-size:12px;">' + esc(l.assigned_user_name || "Sin asignar") + '</td>' +
          '<td style="font-size:12px;">' + funnelTxt + '</td>' +
          '<td style="font-size:11.5px;color:var(--muted);white-space:nowrap;">' + esc(l.created_at || "") + '</td>' +
        '</tr>';
      }).join("");
    }

    var fetchTimer = null;
    function fetchLeads() {
      updateExportHref();
      var qs = currentFilterParams().toString();
      fetch("/api/v1/leads" + (qs ? ("?" + qs) : ""), { cache: "no-store", credentials: "same-origin" })
        .then(function(r) { return r.ok ? r.json() : null; })
        .then(function(data) {
          if (!data) return;
          state.items = data.items || [];
          state.team = data.team || [];
          renderKpis(data.stats);
          renderKanban(state.items);
          renderTable(state.items);
        })
        .catch(function() {});
    }

    function scheduleFetch(ms) {
      if (fetchTimer) clearTimeout(fetchTimer);
      fetchTimer = setTimeout(fetchLeads, ms || 120);
    }

    if (qInp) qInp.addEventListener("input", function() { scheduleFetch(180); });
    [chSel, stSel, hmSel, asgSel].forEach(function(el) {
      if (el) el.addEventListener("change", function() { scheduleFetch(50); });
    });
    if (clearBtn) {
      clearBtn.addEventListener("click", function() {
        if (qInp) qInp.value = "";
        if (chSel) chSel.value = "all";
        if (stSel) stSel.value = "all";
        if (hmSel) hmSel.value = "all";
        if (asgSel) asgSel.value = "all";
        applyMobileStage("all");
        fetchLeads();
      });
    }

    document.addEventListener("dragstart", function(ev) {
      var card = ev.target && ev.target.closest ? ev.target.closest(".kanban-card") : null;
      if (!card) return;
      state.draggingId = card.getAttribute("data-lead-id");
      card.classList.add("dragging");
      try { ev.dataTransfer.setData("text/plain", state.draggingId || ""); } catch (e) {}
    });
    document.addEventListener("dragend", function(ev) {
      var card = ev.target && ev.target.closest ? ev.target.closest(".kanban-card") : null;
      if (card) card.classList.remove("dragging");
      document.querySelectorAll(".kanban-col.drag-over").forEach(function(c) { c.classList.remove("drag-over"); });
      state.draggingId = null;
    });
    document.querySelectorAll(".kanban-col").forEach(function(col) {
      col.addEventListener("dragover", function(ev) {
        ev.preventDefault();
        col.classList.add("drag-over");
      });
      col.addEventListener("dragleave", function(ev) {
        if (!col.contains(ev.relatedTarget)) col.classList.remove("drag-over");
      });
      col.addEventListener("drop", function(ev) {
        ev.preventDefault();
        col.classList.remove("drag-over");
        var lid = state.draggingId || (ev.dataTransfer ? ev.dataTransfer.getData("text/plain") : "");
        var targetStatus = col.getAttribute("data-status");
        if (lid && targetStatus) moveLeadStage(lid, targetStatus);
      });
    });

    document.addEventListener("change", function(ev) {
      var sel = ev.target;
      if (sel && sel.hasAttribute && sel.hasAttribute("data-quick-move")) {
        ev.stopPropagation();
        moveLeadStage(sel.getAttribute("data-quick-move"), sel.value);
      }
    });
    document.addEventListener("click", function(ev) {
      if (ev.target && ev.target.hasAttribute && ev.target.hasAttribute("data-quick-move")) {
        ev.stopPropagation();
        return;
      }
      var card = ev.target && ev.target.closest ? ev.target.closest(".kanban-card, .crm-table-row") : null;
      if (!card) return;
      var lid = card.getAttribute("data-lead-id");
      if (lid) loadLeadDetail(lid, true);
    });

    function closeDrawer() {
      if (drawerBackdrop) drawerBackdrop.classList.remove("open");
      state.currentLeadId = null;
    }
    if (drawerClose) drawerClose.addEventListener("click", closeDrawer);
    if (drawerBackdrop) {
      drawerBackdrop.addEventListener("click", function(ev) {
        if (ev.target === drawerBackdrop) closeDrawer();
      });
    }

    function renderDrawer(payload) {
      var l = payload.lead || {};
      var team = payload.team || [];
      var statuses = payload.statuses || STATUSES;
      var chInfo = CHANNEL_BADGES_JS[l.channel] || [l.channel || "canal", "var(--card-2)", "var(--text)"];
      var hMode = l.handler_mode || "ai";
      var hClass = hMode === "human" ? "lead-pill-human" : (hMode === "escalated" ? "lead-pill-escalated" : "lead-pill-ai");
      var convCh = l.conv_channel || l.channel || "whatsapp";
      var convPhone = l.conv_user_phone || l.user_phone || "";
      var inboxHref = "/inbox?chat=" + encodeURIComponent(convCh + "::" + convPhone);

      if (drawerTitle) drawerTitle.textContent = l.client_name || "Detalle de lead";
      if (drawerSub) drawerSub.textContent = (l.user_phone || "") + " · Creado: " + (l.created_at || "—");

      var funnelHtml = "<div style='font-size:12.5px;color:var(--muted);'>No inscrito en ningún embudo comercial.</div>";
      if (l.funnel) {
        var f = l.funnel;
        funnelHtml =
          '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">' +
            '<strong style="font-size:13px;">' + esc(f.funnel_name) + '</strong>' +
            '<span class="badge" style="background:var(--brand-soft);color:var(--brand);">' + esc(f.status) + ' · Paso ' + esc(f.current_step) + '</span>' +
          '</div>' +
          '<div style="font-size:12px;color:var(--muted);margin-top:6px;">' + esc(f.last_log || "En cola de ejecución") + '</div>';
      }

      var statusOpts = statuses.map(function(s) {
        return '<option value="' + esc(s) + '"' + (s === l.status ? " selected" : "") + '>' + esc(s) + '</option>';
      }).join("");
      var teamOpts = '<option value="">— Sin asignar —</option>' + team.map(function(m) {
        var sel = (l.assigned_user_id && Number(l.assigned_user_id) === Number(m.id)) ? " selected" : "";
        return '<option value="' + esc(m.id) + '"' + sel + '>' + esc(m.full_name) + ' (' + esc(m.role) + ')</option>';
      }).join("");

      var toggleBtnLabel = l.ai_paused ? "Devolver control" : "Tomar control humano";
      var toggleBtnCls = l.ai_paused ? "btn btn-primary" : "btn btn-ghost";
      var toggleAction = l.ai_paused ? "resume" : "takeover";
      var attrHtml = renderAttrChips(l);

      drawerBody.innerHTML =
        '<div class="crm-sec">' +
          '<div class="crm-sec-lbl">Atención en tiempo real</div>' +
          '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">' +
            '<span class="lead-pill ' + hClass + '" style="font-size:12px;padding:4px 10px;">' + esc(l.handler_badge || "Atendido por IA") + '</span>' +
            '<span class="badge" style="background:' + chInfo[1] + ';color:' + chInfo[2] + ';">' + esc(chInfo[0]) + '</span>' +
          '</div>' +
          '<div style="font-size:13px;margin-top:8px;">Responsable actual: <strong>' + esc(l.handler_name || "Sin asignar") + '</strong></div>' +
          '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;">' +
            '<a href="' + inboxHref + '" class="btn btn-primary" style="flex:1;font-size:12px;">Abrir conversación</a>' +
            '<button type="button" id="crmDrawerToggleAi" data-action="' + toggleAction + '" class="' + toggleBtnCls + '" style="flex:1;font-size:12px;">' + toggleBtnLabel + '</button>' +
          '</div>' +
        '</div>' +
        '<div class="crm-sec">' +
          '<div class="crm-sec-lbl">Detalle comercial del lead</div>' +
          '<div style="font-size:12.5px;display:grid;gap:6px;">' +
            '<div><span style="color:var(--muted);">Interés:</span> <strong style="color:var(--brand);">' + esc(l.service_needed || "—") + '</strong></div>' +
            '<div><span style="color:var(--muted);">Resumen:</span><div style="margin-top:3px;">' + esc(l.project_goal || "Sin resumen.") + '</div></div>' +
            '<div><span style="color:var(--muted);">Contacto:</span> ' + esc(l.user_phone || "—") + ' · <span style="color:var(--muted);">Fecha:</span> ' + esc(l.created_at || "—") + '</div>' +
            (attrHtml ? ('<div style="margin-top:4px;"><span style="color:var(--muted);font-size:11px;">Atribución de campaña:</span>' + attrHtml + '</div>') : '') +
          '</div>' +
        '</div>' +
        '<div class="crm-sec"><div class="crm-sec-lbl">Embudo comercial</div>' + funnelHtml + '</div>' +
        '<form id="crmDrawerForm" class="crm-sec" style="display:flex;flex-direction:column;gap:10px;">' +
          '<div class="crm-sec-lbl">Gestión CRM</div>' +
          '<div><label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Estado del lead</label>' +
            '<select id="crmDStatus" class="select">' + statusOpts + '</select></div>' +
          '<div><label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Asesor asignado</label>' +
            '<select id="crmDAssignee" class="select">' + teamOpts + '</select></div>' +
          '<div><label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Notas internas</label>' +
            '<textarea id="crmDNotes" class="textarea" rows="3" maxlength="2000">' + esc(l.notes || "") + '</textarea></div>' +
          '<div id="crmDFb" style="font-size:12px;min-height:18px;"></div>' +
          '<button type="submit" class="btn btn-primary" style="width:100%;">Guardar ficha CRM</button>' +
        '</form>';

      var togBtn = document.getElementById("crmDrawerToggleAi");
      if (togBtn) {
        togBtn.addEventListener("click", function() {
          var act = togBtn.getAttribute("data-action");
          var ep = act === "resume" ? "/api/v1/inbox/resume" : "/api/v1/inbox/takeover";
          togBtn.disabled = true;
          fetch(ep, {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ channel: convCh, user_phone: convPhone })
          })
            .then(function(r) { return r.ok ? r.json() : Promise.reject(); })
            .then(function() { loadLeadDetail(l.id, false); scheduleFetch(100); })
            .catch(function() { togBtn.disabled = false; });
        });
      }

      var dForm = document.getElementById("crmDrawerForm");
      if (dForm) {
        dForm.addEventListener("submit", function(ev) {
          ev.preventDefault();
          var fb = document.getElementById("crmDFb");
          var rawUid = document.getElementById("crmDAssignee").value;
          if (fb) { fb.style.color = "var(--muted)"; fb.textContent = "Guardando..."; }
          fetch("/api/v1/leads/" + encodeURIComponent(l.id), {
            method: "PATCH",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              status: document.getElementById("crmDStatus").value,
              notes: document.getElementById("crmDNotes").value,
              assigned_user_id: rawUid ? Number(rawUid) : null
            })
          })
            .then(function(r) { return r.ok ? r.json() : Promise.reject(); })
            .then(function() {
              if (fb) { fb.style.color = "var(--brand)"; fb.textContent = "Ficha CRM actualizada."; }
              scheduleFetch(80);
            })
            .catch(function() {
              if (fb) { fb.style.color = "var(--danger)"; fb.textContent = "Error al guardar."; }
            });
        });
      }
    }

    function loadLeadDetail(leadId, openNow) {
      state.currentLeadId = leadId;
      if (openNow && drawerBackdrop) {
        drawerBackdrop.classList.add("open");
        if (drawerBody) drawerBody.innerHTML = "<div style='color:var(--muted);font-size:13px;padding:12px;'>Cargando ficha del lead...</div>";
      }
      fetch("/api/v1/leads/" + encodeURIComponent(leadId), { cache: "no-store", credentials: "same-origin" })
        .then(function(r) { return r.ok ? r.json() : Promise.reject(); })
        .then(renderDrawer)
        .catch(function() {
          if (drawerBody) drawerBody.innerHTML = "<div style='color:var(--danger);font-size:13px;'>No se pudo cargar este lead.</div>";
        });
    }

    function closeNewModal() {
      if (modalBackdrop) modalBackdrop.classList.remove("open");
    }
    if (openNewBtn) {
      openNewBtn.addEventListener("click", function() {
        if (newFeedback) newFeedback.textContent = "";
        if (modalBackdrop) modalBackdrop.classList.add("open");
      });
    }
    if (closeNewBtn) closeNewBtn.addEventListener("click", closeNewModal);
    if (modalBackdrop) {
      modalBackdrop.addEventListener("click", function(ev) {
        if (ev.target === modalBackdrop) closeNewModal();
      });
    }
    document.addEventListener("keydown", function(ev) {
      if (ev.key === "Escape") { closeDrawer(); closeNewModal(); }
    });

    if (newForm) {
      newForm.addEventListener("submit", function(ev) {
        ev.preventDefault();
        var rawUid = document.getElementById("newLeadAssignee").value;
        var payload = {
          client_name: document.getElementById("newLeadName").value.trim(),
          user_phone: document.getElementById("newLeadPhone").value.trim(),
          channel: document.getElementById("newLeadChannel").value,
          service_needed: document.getElementById("newLeadService").value.trim(),
          project_goal: document.getElementById("newLeadGoal").value.trim(),
          status: document.getElementById("newLeadStatus").value,
          notes: document.getElementById("newLeadNotes").value.trim(),
          assigned_user_id: rawUid ? Number(rawUid) : null
        };
        if (newFeedback) { newFeedback.style.color = "var(--muted)"; newFeedback.textContent = "Creando lead..."; }
        fetch("/api/v1/leads", {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload)
        })
          .then(function(r) { return r.ok ? r.json() : Promise.reject(); })
          .then(function() {
            newForm.reset();
            closeNewModal();
            fetchLeads();
          })
          .catch(function() {
            if (newFeedback) { newFeedback.style.color = "var(--danger)"; newFeedback.textContent = "Verifica los campos obligatorios."; }
          });
      });
    }

    var ws = null;
    var pingTimer = null;
    var wsReconnectTimer = null;
    var crmAuthStopped = false;
    var reconnectDelay = 1500;

    function stopRealtimeCrm() {
      crmAuthStopped = true;
      if (fetchTimer) { clearTimeout(fetchTimer); fetchTimer = null; }
      if (wsReconnectTimer) { clearTimeout(wsReconnectTimer); wsReconnectTimer = null; }
      if (pingTimer) { clearInterval(pingTimer); pingTimer = null; }
      if (ws) { try { ws.close(1000, "logout"); } catch (e) {} }
    }
    if (window.__algAuth) window.__algAuth.onLogout(stopRealtimeCrm);

    function setWsBadge(ok) {
      if (!wsBadge) return;
      if (ok) {
        wsBadge.textContent = "En vivo";
        wsBadge.style.background = "var(--brand-soft)";
        wsBadge.style.color = "var(--brand)";
      } else {
        wsBadge.textContent = "Sincronizando...";
        wsBadge.style.background = "var(--warning-soft)";
        wsBadge.style.color = "var(--warning)";
      }
    }

    function connectWs() {
      if (crmAuthStopped || (window.__algAuth && window.__algAuth.isLoggingOut)) return;
      if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
      var proto = window.location.protocol === "https:" ? "wss://" : "ws://";
      try { ws = new WebSocket(proto + window.location.host + "/ws/inbox"); } catch (e) { setWsBadge(false); return; }
      if (window.__algAuth) window.__algAuth.registerWs(ws);
      ws.onopen = function() {
        reconnectDelay = 1500;
        setWsBadge(true);
        if (pingTimer) clearInterval(pingTimer);
        pingTimer = setInterval(function() {
          if (ws && ws.readyState === WebSocket.OPEN) { try { ws.send("ping"); } catch (e) {} }
        }, 25000);
        if (window.__algAuth) window.__algAuth.registerTimer(pingTimer);
      };
      ws.onmessage = function(ev) {
        try {
          var msg = JSON.parse(ev.data || "{}");
          if (msg.type === "ping") {
            if (ws && ws.readyState === WebSocket.OPEN) ws.send("ping");
            return;
          }
          if (msg.type === "inbox.lead_updated" || msg.type === "inbox.ai_status" || msg.type === "inbox.message") {
            scheduleFetch(120);
            if (state.currentLeadId && drawerBackdrop && drawerBackdrop.classList.contains("open")) {
              loadLeadDetail(state.currentLeadId, false);
            }
          }
        } catch (e) {}
      };
      ws.onclose = function(ev) {
        setWsBadge(false);
        if (window.__algAuth && ws) window.__algAuth.unregisterWs(ws);
        if (pingTimer) { clearInterval(pingTimer); pingTimer = null; }
        var closeCode = ev ? ev.code : 0;
        if (
          crmAuthStopped ||
          (window.__algAuth && window.__algAuth.isLoggingOut) ||
          closeCode === 4401 ||
          closeCode === 4403 ||
          closeCode === 1008
        ) {
          stopRealtimeCrm();
          if (closeCode === 4401 && window.__algAuth) {
            window.__algAuth.redirectToLogin("/login");
          }
          return;
        }
        var wait = reconnectDelay;
        reconnectDelay = Math.min(reconnectDelay * 1.7, 15000);
        wsReconnectTimer = setTimeout(connectWs, wait);
      };
      ws.onerror = function() { try { ws.close(); } catch (e) {} };
    }

    fetchLeads();
    connectWs();
  })();
</script>
"""


@app.get("/crm", response_class=HTMLResponse)
async def crm_pipeline_page(tenant: dict = Depends(require_permission("inbox.operate"))):
    tid = tenant["tenant_id"]
    leads = await list_crm_leads(tid)
    team = [m for m in await list_tenant_users(tid) if m.get("is_active", True)]
    can_export = has_permission(tenant["user_role"], "reports.export_csv")

    counts = {st: 0 for st in LEAD_STATUSES}
    for l in leads:
        st = l.get("status") or "Nuevo"
        counts[st if st in counts else "Nuevo"] += 1
    total = len(leads)
    won = counts["Ganado"]
    conv_rate = round((won / total) * 100.0, 1) if total > 0 else 0.0

    col_colors = {
        "Nuevo": ("#2563eb", "rgba(37, 99, 235, 0.12)"),
        "Calificado": ("#087354", "rgba(8, 115, 84, 0.13)"),
        "En Seguimiento": ("#b45309", "rgba(180, 83, 9, 0.13)"),
        "Propuesta Enviada": ("#6d28d9", "rgba(109, 40, 217, 0.12)"),
        "Ganado": ("#087354", "rgba(8, 115, 84, 0.16)"),
        "Perdido": ("#dc2626", "rgba(220, 38, 38, 0.12)"),
    }
    kanban_cols_html = "".join(
        f"""
        <div class="kanban-col" data-status="{html.escape(st, quote=True)}">
          <div class="kanban-col-head">
            <strong style="font-size:12.5px;color:{col_colors[st][0]};">{html.escape(st)}</strong>
            <span class="badge kanban-count" style="background:{col_colors[st][1]};color:{col_colors[st][0]};">{counts[st]}</span>
          </div>
          <div class="kanban-col-body"></div>
        </div>
        """
        for st in LEAD_STATUSES
    )
    mobile_stage_pills = (
        '<button type="button" class="stage-pill active" data-stage-pill="all">Todos</button>'
        + "".join(
            f'<button type="button" class="stage-pill" data-stage-pill="{html.escape(st, quote=True)}">{html.escape(st)}</button>'
            for st in LEAD_STATUSES
        )
    )

    team_filter_opts = "".join(
        f'<option value="{m["id"]}">{html.escape(m.get("full_name") or m["email"].split("@")[0].title())}</option>'
        for m in team
    )
    status_opts = "".join(f'<option value="{html.escape(st)}">{html.escape(st)}</option>' for st in LEAD_STATUSES)
    export_btn = (
        f'<a id="crmExportCsvBtn" href="/api/v1/leads/export.csv" class="btn btn-ghost">{UI_ICONS["download"]}<span>Exportar CSV</span></a>'
        if can_export
        else ""
    )

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px;flex-wrap:wrap;gap:12px;">
      <div>
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
          <h1 style="margin:0;font-size:24px;">CRM & Pipeline</h1>
          <span id="crmWsBadge" class="badge" style="background:var(--warning-soft);color:var(--warning);">Conectando...</span>
        </div>
        <div style="font-size:12.5px;color:var(--muted);">Gestiona tu embudo comercial en Kanban o Tabla con trazabilidad de campañas y responsables.</div>
      </div>
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
        <div class="view-switch" role="tablist" aria-label="Modo de vista">
          <button type="button" id="btnViewKanban" class="view-btn active">{UI_ICONS["columns"]}<span>Kanban</span></button>
          <button type="button" id="btnViewTable" class="view-btn">{UI_ICONS["table"]}<span>Tabla</span></button>
        </div>
        <button type="button" id="crmNewLeadBtn" class="btn btn-primary">{UI_ICONS["plus"]}<span>Nuevo lead</span></button>
        {export_btn}
      </div>
    </div>

    <div class="kpi-grid-6">
      <div class="kpi-card"><div class="kpi-lbl">Total de leads</div><div class="kpi-val" id="kpiCrmTotal">{total}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Calificados</div><div class="kpi-val" id="kpiCrmCalificado" style="color:var(--brand);">{counts['Calificado']}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">En Seguimiento</div><div class="kpi-val" id="kpiCrmSeguimiento" style="color:var(--warning);">{counts['En Seguimiento']}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Propuesta Enviada</div><div class="kpi-val" id="kpiCrmPropuesta" style="color:#6d28d9;">{counts['Propuesta Enviada']}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Ganados</div><div class="kpi-val" id="kpiCrmGanado" style="color:var(--brand);">{won}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Tasa conversión</div><div class="kpi-val" id="kpiCrmConvRate" style="color:var(--info);">{conv_rate}%</div></div>
    </div>

    <div class="card" style="padding:14px 16px;margin-bottom:14px;">
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
        <input class="input" id="crmSearch" placeholder="Buscar por nombre, teléfono, campaña, gclid o notas..." style="flex:2;min-width:210px;padding:8px 11px;font-size:13px;">
        <select id="crmFilterChannel" class="select" style="flex:1;min-width:140px;padding:8px 10px;font-size:12.5px;">
          <option value="all">Canal: Todos</option>
          <option value="whatsapp">WhatsApp</option>
          <option value="instagram">Instagram</option>
          <option value="messenger">Messenger</option>
          <option value="sms">SMS</option>
          <option value="web_widget">Web Chat</option>
          <option value="shopify">Shopify</option>
          <option value="meta_lead_ads">Meta Ads</option>
          <option value="google_ads">Google Ads</option>
          <option value="web_form">Form Web</option>
        </select>
        <select id="crmFilterStatus" class="select" style="flex:1;min-width:155px;padding:8px 10px;font-size:12.5px;">
          <option value="all">Estado: Todos</option>
          {status_opts}
        </select>
        <select id="crmFilterHandler" class="select" style="flex:1;min-width:155px;padding:8px 10px;font-size:12.5px;">
          <option value="all">Atención: Todas</option>
          <option value="ai">Atendido por asistente</option>
          <option value="escalated">Escalado</option>
          <option value="human">Atendido por humano</option>
        </select>
        <select id="crmFilterAssignee" class="select" style="flex:1;min-width:155px;padding:8px 10px;font-size:12.5px;">
          <option value="all">Asesor: Todos</option>
          <option value="unassigned">Sin asignar</option>
          {team_filter_opts}
        </select>
        <button type="button" id="crmClearFilters" class="btn btn-ghost" style="padding:8px 12px;font-size:12px;">Limpiar</button>
      </div>
    </div>

    <div id="crmKanbanWrap">
      <div class="crm-mobile-stages" role="tablist" aria-label="Filtrar etapa en móvil">{mobile_stage_pills}</div>
      <div class="kanban-board">{kanban_cols_html}</div>
    </div>

    <div id="crmTableWrap" class="card" style="display:none;padding:0;overflow:hidden;">
      <div class="table-wrap" style="border:none;">
        <table class="clean">
          <thead>
            <tr>
              <th>Nombre</th><th>Teléfono</th><th>Canal</th><th>Interés</th>
              <th>Estado</th><th>Atención</th><th>Asesor</th><th>Embudo activo</th><th>Fecha</th>
            </tr>
          </thead>
          <tbody id="crmTableBody"></tbody>
        </table>
      </div>
    </div>

    <div id="crmLeadBackdrop" class="crm-drawer-backdrop" role="dialog" aria-modal="true" aria-labelledby="crmLeadTitle">
      <div id="crmLeadDrawer" class="crm-drawer">
        <div class="crm-drawer-head">
          <div>
            <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.06em;color:var(--brand);">Ficha CRM</div>
            <h3 id="crmLeadTitle" style="margin:3px 0 2px;font-size:18px;">Detalle de lead</h3>
            <div id="crmLeadSub" style="font-size:12px;color:var(--muted);"></div>
          </div>
          <button type="button" id="crmLeadClose" class="btn btn-ghost" style="padding:5px 10px;min-height:36px;" aria-label="Cerrar">{UI_ICONS["x"]}</button>
        </div>
        <div id="crmLeadBody" class="crm-drawer-body"></div>
      </div>
    </div>

    <div id="crmNewModalBackdrop" class="crm-modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="crmNewModalTitle">
      <div class="crm-modal">
        <div class="crm-modal-head">
          <strong id="crmNewModalTitle" style="font-size:15px;">Nuevo lead manual</strong>
          <button type="button" id="crmNewModalClose" class="btn btn-ghost" style="padding:4px 9px;min-height:36px;">{UI_ICONS["x"]}</button>
        </div>
        <form id="crmNewLeadForm" class="crm-modal-body">
          <div style="display:flex;gap:10px;flex-wrap:wrap;">
            <input class="input" id="newLeadName" placeholder="Nombre del cliente *" required maxlength="80" style="flex:1;min-width:190px;">
            <input class="input" id="newLeadPhone" placeholder="Teléfono / WhatsApp *" required maxlength="40" style="flex:1;min-width:170px;">
          </div>
          <div style="display:flex;gap:10px;flex-wrap:wrap;">
            <select id="newLeadChannel" class="select" style="flex:1;min-width:150px;">
              <option value="whatsapp">WhatsApp</option>
              <option value="instagram">Instagram</option>
              <option value="messenger">Messenger</option>
              <option value="google_ads">Google Ads</option>
              <option value="sms">SMS</option>
              <option value="web_widget">Web Chat</option>
              <option value="web_form">Formulario Web</option>
            </select>
            <select id="newLeadStatus" class="select" style="flex:1;min-width:150px;">{status_opts}</select>
          </div>
          <input class="input" id="newLeadService" placeholder="Servicio de interés (ej. Tienda Shopify + Google Ads) *" required maxlength="120">
          <input class="input" id="newLeadGoal" placeholder="Resumen / objetivo comercial" maxlength="500">
          <select id="newLeadAssignee" class="select">
            <option value="">Asignar asesor (opcional)</option>
            {team_filter_opts}
          </select>
          <textarea class="textarea" id="newLeadNotes" rows="2" maxlength="2000" placeholder="Notas internas iniciales..."></textarea>
          <div id="crmNewLeadFeedback" style="font-size:12px;min-height:16px;"></div>
          <button type="submit" class="btn btn-primary" style="width:100%;">Crear lead en pipeline</button>
        </form>
      </div>
    </div>
    {CRM_PIPELINE_JS}
    """
    return HTMLResponse(
        content=_shell(tenant, "crm", "CRM & Pipeline", body),
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# --- Automated Sales Funnels (Dueño y Admin Empleado) ---
@app.get("/funnels", response_class=HTMLResponse)
async def funnels_page(
    saved: str = Query(""),
    error: str = Query(""),
    tenant: dict = Depends(require_permission("funnels.manage")),
):
    tenant_id = tenant["tenant_id"]
    funnels = await list_funnels(tenant_id)
    runs = await list_recent_funnel_runs(tenant_id)

    funnels_html = ""
    for f in funnels:
        state_pill = (
            '<span class="badge" style="background:var(--brand-soft);color:var(--brand);">Activo</span>'
            if f["is_active"]
            else '<span class="badge" style="background:var(--card-2);color:var(--muted);">Pausado</span>'
        )
        sms_line = f"<div><strong>SMS de respaldo:</strong> {html.escape(f.get('step3_sms_prompt') or 'Activado')}</div>" if f.get("step3_send_sms") else ""
        funnels_html += f"""
        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
            <div style="display:flex;align-items:center;flex-wrap:wrap;gap:8px;">
              <strong style="font-size:15.5px;">{html.escape(f['funnel_name'])}</strong>
              <span class="badge" style="background:var(--info-soft);color:var(--info);">Disparador: {html.escape(f['trigger_event'])}</span>
              {state_pill}
            </div>
            <form method="post" action="/funnels/toggle" style="margin:0;">
              <input type="hidden" name="funnel_id" value="{f['id']}">
              <button type="submit" class="btn btn-ghost" style="padding:6px 12px;font-size:12px;">Activar / Pausar</button>
            </form>
          </div>
          <div style="font-size:13px;color:var(--muted);display:grid;gap:6px;">
            <div><strong>Paso 1 (WhatsApp):</strong> {html.escape(f['step1_wa_prompt'])}</div>
            <div><strong>Paso 2 (+{f['step2_delay_mins']} min · Email):</strong> "{html.escape(f['step2_email_subject'])}" — {html.escape(f['step2_email_prompt'])}</div>
            <div><strong>Paso 3 (+{f['step3_delay_mins']} min · WA + Retargeting):</strong> {html.escape(f['step3_wa_prompt'])}</div>
            {sms_line}
          </div>
        </div>
        """

    runs_html = "".join(
        f"<div style='padding:10px 14px;background:var(--card-2);border:1px solid var(--border);border-radius:10px;margin-bottom:8px;font-size:13px;'>"
        f"<strong>{html.escape(r['prospect_name'])}</strong> ({html.escape(r['prospect_phone'] or r['prospect_email'])}) · "
        f"<span style='color:var(--brand);font-weight:600;'>{html.escape(r['funnel_name'])}</span> · Estado: <strong>{html.escape(r['status'])}</strong> (Paso {r['current_step']}) — "
        f"<span style='color:var(--muted);'>{html.escape(r['last_log'] or 'En cola...')}</span></div>"
        for r in runs
    ) or "<p style='color:var(--muted);font-size:13px;'>Aún no se ha disparado ningún embudo.</p>"

    is_active_sub = has_active_subscription(tenant)
    lock_funnel_attr = ' data-paywall-lock="los Embudos Automatizados"' if not is_active_sub else ""
    body = f"""
    <h1 style="margin:0 0 6px;font-size:24px;">Embudos comerciales automatizados</h1>
    <p style="color:var(--muted);font-size:13.5px;margin-top:0;margin-bottom:20px;">Meta Lead Ads, Google Ads, formularios web y Shopify con seguimiento en WhatsApp, correo corporativo y SMS.</p>
    {_notice_box(saved, "ok")}{_notice_box(error, "err")}

    <div class="card">
      <h3 style="margin-top:0;font-size:16px;display:flex;align-items:center;gap:8px;">{UI_ICONS["play"]}<span>Simular entrada de prospecto</span></h3>
      <form method="post" action="/funnels/test-trigger" style="display:flex;gap:10px;flex-wrap:wrap;">
        <select name="trigger_event" class="select" style="flex:1;min-width:200px;">
          <option value="meta_lead_ad">Meta Lead Ads</option>
          <option value="google_lead_ad">Google Ads Lead Form</option>
          <option value="web_form_lead">Formulario Web</option>
          <option value="shopify_abandoned_cart">Carrito Abandonado Shopify</option>
          <option value="shopify_new_order">Nuevo Pedido Shopify</option>
        </select>
        <input class="input" name="prospect_name" value="Andrea Gómez" required style="flex:1;min-width:140px;">
        <input class="input" name="prospect_phone" value="+524421112233" style="flex:1;min-width:140px;">
        <input class="input" name="prospect_email" value="andrea@ejemplo.com" style="flex:1;min-width:160px;">
        <input class="input" name="context_data" value="Interesada en campaña Ads + Tienda Online" style="flex:2;min-width:190px;">
        <button type="submit" class="btn btn-primary"{lock_funnel_attr}>Disparar embudo</button>
      </form>
    </div>

    <div class="card">
      <h3 style="margin-top:0;font-size:16px;display:flex;align-items:center;gap:8px;">{UI_ICONS["plus"]}<span>Crear nuevo embudo</span></h3>
      <form method="post" action="/funnels/create" style="display:flex;flex-direction:column;gap:10px;">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="funnel_name" placeholder="Nombre del embudo" required style="flex:1;min-width:220px;">
          <select name="trigger_event" class="select" style="flex:1;min-width:220px;">
            <option value="meta_lead_ad">Meta Lead Ads (FB/IG)</option>
            <option value="google_lead_ad">Google Ads Lead Form</option>
            <option value="web_form_lead">Formulario Web / Landing</option>
            <option value="shopify_abandoned_cart">Carrito Abandonado Shopify</option>
            <option value="shopify_new_order">Compra Confirmada Shopify</option>
          </select>
        </div>
        <textarea class="textarea" name="step1_wa_prompt" rows="2" placeholder="Paso 1 (WhatsApp inmediato)..." required></textarea>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" type="number" name="step2_delay_mins" value="60" min="1" style="width:140px;">
          <input class="input" name="step2_email_subject" placeholder="Asunto del correo (Paso 2)" style="flex:1;min-width:220px;">
        </div>
        <textarea class="textarea" name="step2_email_prompt" rows="2" placeholder="Paso 2 (Instrucciones del correo corporativo)..."></textarea>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" type="number" name="step3_delay_mins" value="1440" min="1" style="width:140px;">
          <input class="input" name="step3_wa_prompt" placeholder="Paso 3 (Seguimiento final por WhatsApp)..." style="flex:1;min-width:220px;">
        </div>
        <label style="font-size:13px;display:flex;align-items:center;gap:8px;"><input type="checkbox" name="step3_send_sms" value="1"> Activar SMS de respaldo (Twilio) en Paso 3</label>
        <input class="input" name="step3_sms_prompt" maxlength="260" placeholder="Texto breve del SMS de respaldo">
        <label style="font-size:13px;color:var(--muted);display:flex;align-items:center;gap:8px;"><input type="checkbox" name="sync_meta_retargeting" value="1" checked> Sincronizar con Público Personalizado Meta Ads</label>
        <button type="submit" class="btn btn-primary" style="align-self:flex-start;"{lock_funnel_attr}>Guardar embudo</button>
      </form>
    </div>

    <h3 style="font-size:16px;margin-bottom:12px;">Tus embudos</h3>
    {funnels_html or "<div class='card' style='color:var(--muted);font-size:13.5px;'>Aún no tienes embudos creados. Activa un plan y crea tu primer embudo automático para dar seguimiento por WhatsApp y correo.</div>"}
    <div class="card"><h3 style="margin-top:0;font-size:16px;">Ejecuciones recientes</h3>{runs_html}</div>
    """
    return _shell(tenant, "funnels", "Embudos de Venta", body)


@app.post("/funnels/create")
async def funnels_create(
    request: Request,
    funnel_name: str = Form(...),
    trigger_event: str = Form(...),
    step1_wa_prompt: str = Form(...),
    step2_delay_mins: int = Form(60),
    step2_email_subject: str = Form(""),
    step2_email_prompt: str = Form(""),
    step3_delay_mins: int = Form(1440),
    step3_wa_prompt: str = Form(""),
    step3_send_sms: str = Form(""),
    step3_sms_prompt: str = Form(""),
    sync_meta_retargeting: str = Form(""),
    tenant: dict = Depends(require_permission("funnels.manage")),
):
    verify_same_origin(request)
    if not has_active_subscription(tenant):
        raise SubscriptionRequiredError(tenant, "los Embudos Automatizados")
    plan_spec = get_effective_plan_spec(tenant)
    max_funnels = int(plan_spec.get("max_funnels", 2))
    existing_funnels = await list_funnels(tenant["tenant_id"])
    if not is_superadmin_tenant(tenant) and len(existing_funnels) >= max_funnels:
        return RedirectResponse(
            url=f"/funnels?saved={quote(f'Alcanzaste el límite de {max_funnels} embudos de tu plan. Actualiza en /billing')}",
            status_code=303,
        )
    await create_funnel(
        tenant["tenant_id"], funnel_name, trigger_event, step1_wa_prompt, step2_delay_mins,
        step2_email_subject, step2_email_prompt, step3_delay_mins, step3_wa_prompt,
        bool(step3_send_sms), step3_sms_prompt, bool(sync_meta_retargeting),
    )
    return RedirectResponse(url="/funnels?saved=Embudo+creado", status_code=303)


@app.post("/funnels/toggle")
async def funnels_toggle(
    request: Request, funnel_id: int = Form(...), tenant: dict = Depends(require_permission("funnels.manage"))
):
    verify_same_origin(request)
    if not has_active_subscription(tenant):
        raise SubscriptionRequiredError(tenant, "los Embudos Automatizados")
    await toggle_funnel(tenant["tenant_id"], funnel_id)
    return RedirectResponse(url="/funnels", status_code=303)


@app.post("/funnels/test-trigger")
async def funnels_test_trigger(
    request: Request,
    trigger_event: str = Form(...),
    prospect_name: str = Form(...),
    prospect_phone: str = Form(""),
    prospect_email: str = Form(""),
    context_data: str = Form(""),
    tenant: dict = Depends(require_permission("funnels.manage")),
):
    verify_same_origin(request)
    if not has_active_subscription(tenant):
        raise SubscriptionRequiredError(tenant, "disparar Embudos Automatizados")
    run_ids = await enqueue_funnel_runs_for_trigger(
        tenant["tenant_id"],
        trigger_event,
        prospect_name,
        prospect_phone,
        prospect_email,
        context_data,
    )
    if not run_ids:
        return RedirectResponse(
            url=f"/funnels?error={quote('No hay ningún embudo activo configurado para esta fuente. Crea uno primero.')}",
            status_code=303,
        )
    await save_lead(
        tenant["tenant_id"],
        trigger_event,
        prospect_phone or prospect_email or "demo",
        prospect_name,
        trigger_event,
        context_data,
    )
    return RedirectResponse(url="/funnels?saved=Embudo+disparado", status_code=303)


# --- Agents Management (Dueño y Admin Empleado) ---
@app.get("/agents", response_class=HTMLResponse)
async def agents_page(
    request: Request,
    saved: str = Query(""),
    error: str = Query(""),
    tenant: dict = Depends(require_permission("agents.manage")),
):
    agents = await list_tenant_agents(tenant["tenant_id"])
    is_active_sub = has_active_subscription(tenant)
    plan_info = get_effective_plan_spec(tenant)
    configured_count = sum(1 for a in agents if is_channel_configured(a, tenant))

    acct_labels = {
        "whatsapp": "Identificador de línea WhatsApp Business",
        "instagram": "Identificador de cuenta Instagram",
        "messenger": "Identificador de página Facebook",
        "web_widget": "Dominio o nombre de sitio (opcional)",
        "email_agent": "Correo corporativo (opcional)",
        "meta_ads_copilot": "Cuenta publicitaria (opcional)",
    }

    cards = ""
    for a in agents:
        ch_label, ch_bg, ch_fg = CHANNEL_BADGES.get(a["channel"], (a["channel"], "var(--card-2)", "var(--text)"))
        has_token = bool(a.get("access_token"))
        tok_badge = (
            '<span class="badge" style="background:var(--brand-soft);color:var(--brand);">Token AES-256 guardado</span>'
            if has_token
            else '<span class="badge" style="background:var(--card-2);color:var(--muted);">Sin token propio</span>'
        )
        tok_placeholder = (
            "Token guardado (déjalo vacío para conservar el actual)"
            if has_token
            else "Token permanente de Meta / Página / IG (cifrado AES-256)"
        )
        id_lbl = acct_labels.get(a["channel"], "Phone Number ID / Page ID / IG Business ID")
        is_cfg = is_channel_configured(a, tenant)
        status_txt = (
            "Conectado y activo"
            if is_cfg
            else ("Pendiente de conexión" if a["is_active"] else "Pausado")
        )
        waba_val = str(a.get("waba_id") or "").strip()
        waba_meta_txt = (
            f" · WABA ID: {html.escape(waba_val or 'Sin configurar')}"
            if a["channel"] == "whatsapp"
            else ""
        )
        waba_edit_field = (
            f"""
                <div style="flex:1;min-width:220px;">
                  <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">WhatsApp Business Account ID (WABA ID)</label>
                  <input class="input" name="waba_id" value="{html.escape(waba_val, quote=True)}" placeholder="Ej. 109876543210987 (requerido para Plantillas)" maxlength="60" inputmode="numeric">
                </div>
            """
            if a["channel"] == "whatsapp"
            else ""
        )
        cards += f"""
        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
            <div style="display:flex;align-items:center;flex-wrap:wrap;gap:8px;">
              <span class="badge" style="background:{ch_bg};color:{ch_fg};">{html.escape(ch_label)}</span>
              <strong style="font-size:15.5px;">{html.escape(a['agent_name'])}</strong>
              <span style="font-size:12px;color:var(--muted);">({status_txt} · ID: {html.escape(a['channel_account_id'] or 'Sin configurar')}{waba_meta_txt})</span>
              {tok_badge}
            </div>
            <div style="display:flex;gap:6px;flex-wrap:wrap;">
              <button type="button" class="btn btn-primary" data-edit-agent="{a['id']}" style="padding:6px 12px;font-size:12px;">{UI_ICONS["edit"]}<span>Editar</span></button>
              <form method="post" action="/agents/toggle" style="margin:0;"><input type="hidden" name="agent_id" value="{a['id']}"><button type="submit" class="btn btn-ghost" style="padding:6px 12px;font-size:12px;">Activar / Pausar</button></form>
              <form method="post" action="/agents/delete" style="margin:0;"><input type="hidden" name="agent_id" value="{a['id']}"><button type="submit" class="btn btn-danger">Eliminar</button></form>
            </div>
          </div>
          <p style="margin:10px 0 0;font-size:13px;color:var(--muted);">{html.escape(a['system_instructions'])}</p>
          <div id="editAgentBox-{a['id']}" style="display:none;margin-top:14px;padding-top:14px;border-top:1px solid var(--border);">
            <form method="post" action="/agents/update" style="display:flex;flex-direction:column;gap:10px;">
              <input type="hidden" name="agent_id" value="{a['id']}">
              <div style="display:flex;gap:10px;flex-wrap:wrap;">
                <div style="flex:1;min-width:220px;">
                  <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Nombre del asistente</label>
                  <input class="input" name="agent_name" value="{html.escape(a['agent_name'], quote=True)}" required maxlength="80">
                </div>
                <div style="flex:1;min-width:220px;">
                  <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">{html.escape(id_lbl)}</label>
                  <input class="input" name="channel_account_id" value="{html.escape(a.get('channel_account_id') or '', quote=True)}" placeholder="{html.escape(id_lbl, quote=True)}" maxlength="60">
                </div>
                {waba_edit_field}
              </div>
              <div>
                <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Token permanente de Meta / Página / IG (AES-256)</label>
                <input class="input" type="password" name="access_token" autocomplete="new-password" placeholder="{html.escape(tok_placeholder, quote=True)}">
              </div>
              <div>
                <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Instrucciones comerciales</label>
                <textarea class="textarea" name="system_instructions" rows="3" required maxlength="2000">{html.escape(a['system_instructions'])}</textarea>
              </div>
              <div style="display:flex;gap:8px;flex-wrap:wrap;">
                <button type="submit" class="btn btn-primary">Guardar cambios</button>
                <button type="button" class="btn btn-ghost" data-cancel-agent="{a['id']}">Cancelar</button>
              </div>
            </form>
          </div>
        </div>
        """

    agents_js = """
    <script>
      (function() {
        var chSel = document.getElementById("createAgentChannel");
        var acctInp = document.getElementById("createAgentAcctId");
        var tokInp = document.getElementById("createAgentToken");
        var placeholders = {
          whatsapp: ["Phone Number ID de WhatsApp Cloud API", "Token permanente de WhatsApp Cloud API (AES-256)"],
          instagram: ["IG Business Account ID (Instagram DM)", "Token de Página / Instagram Messaging (AES-256)"],
          messenger: ["Facebook Page ID (Messenger)", "Token permanente de Página de Facebook (AES-256)"],
          web_widget: ["Identificador de sitio web (opcional)", "No requiere token de Meta"],
          email_agent: ["Alias de correo (opcional)", "Usa SMTP configurado en Ajustes"],
          meta_ads_copilot: ["Ad Account ID act_... (opcional)", "Usa Marketing API Token en Ajustes"]
        };
        function syncHints() {
          if (!chSel || !acctInp || !tokInp) return;
          var p = placeholders[chSel.value] || ["Phone Number ID / Page ID / IG Business ID", "Token permanente (cifrado AES-256)"];
          acctInp.placeholder = p[0];
          tokInp.placeholder = p[1];
        }
        if (chSel) { chSel.addEventListener("change", syncHints); syncHints(); }

        document.querySelectorAll("[data-edit-agent]").forEach(function(btn) {
          btn.addEventListener("click", function() {
            var id = btn.getAttribute("data-edit-agent");
            var box = document.getElementById("editAgentBox-" + id);
            if (!box) return;
            var open = box.style.display === "block";
            box.style.display = open ? "none" : "block";
            if (!open) {
              var inp = box.querySelector("input[name='agent_name']");
              if (inp) inp.focus();
            }
          });
        });
        document.querySelectorAll("[data-cancel-agent]").forEach(function(btn) {
          btn.addEventListener("click", function() {
            var id = btn.getAttribute("data-cancel-agent");
            var box = document.getElementById("editAgentBox-" + id);
            if (box) box.style.display = "none";
          });
        });
      })();
    </script>
    """

    wa_agents = [a for a in agents if a["channel"] == "whatsapp" and is_channel_configured(a, tenant)]
    wa_connected = len(wa_agents) > 0
    wa_status_badge = (
        '<span class="badge" style="background:var(--brand-soft);color:var(--brand);">Conectado y operando</span>'
        if wa_connected
        else '<span class="badge" style="background:var(--warning-soft);color:var(--warning);">Sin conectar</span>'
    )
    wa_help_url = build_sales_whatsapp_url(
        tenant,
        "Conexión guiada de WhatsApp Business",
        wa_number=SPECIALIST_WHATSAPP_NUMBER,
    )
    wa_connect_btn = (
        f'<button type="button" id="toggleWaConnectBtn" class="btn btn-primary" style="min-height:42px;padding:0 18px;">{UI_ICONS["plus"]}<span>Conectar WhatsApp</span></button>'
        if is_active_sub
        else f'<button type="button" class="btn btn-primary" data-paywall-lock="conectar tu WhatsApp oficial" style="min-height:42px;padding:0 18px;">{UI_ICONS["lock"]}<span>Conectar WhatsApp</span></button>'
    )

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;flex-wrap:wrap;gap:8px;">
      <div>
        <h1 style="margin:0;font-size:24px;">Canales y asistentes</h1>
        <div style="font-size:13px;color:var(--muted);">Conecta tu WhatsApp Business oficial y administra el asistente comercial de tu empresa.</div>
      </div>
      <span class="badge" style="background:var(--brand-soft);color:var(--brand);">{configured_count} activos / {plan_info['max_agents']} permitidos</span>
    </div>
    {_notice_box(saved, "ok")}{_notice_box(error, "err")}

    <div class="card" style="border-color:var(--brand-border);">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:14px;">
        <div style="max-width:600px;">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px;">
            <strong style="font-size:17px;">WhatsApp Business Oficial</strong>
            {wa_status_badge}
          </div>
          <p style="margin:0;font-size:13.5px;color:var(--muted);line-height:1.55;">
            {'Tu canal oficial de WhatsApp está conectado y atendiendo conversaciones en tiempo real.' if wa_connected else 'Conecta tu número de WhatsApp Business para que tu asistente IA atienda, califique leads y transfiera a tu equipo humano automáticamente.'}
          </p>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
          {wa_connect_btn}
          <a href="{html.escape(wa_help_url, quote=True)}" target="_blank" rel="noopener" class="btn btn-ghost" style="min-height:42px;">Conectar con especialista ({html.escape(SPECIALIST_WHATSAPP_DISPLAY)})</a>
        </div>
      </div>

      <div id="waConnectPanel" style="display:none;margin-top:18px;padding-top:16px;border-top:1px solid var(--border);">
        <form method="post" action="/agents/create" style="display:flex;flex-direction:column;gap:10px;">
          <input type="hidden" name="channel" value="whatsapp">
          <div style="display:flex;gap:10px;flex-wrap:wrap;">
            <div style="flex:1;min-width:220px;">
              <label style="font-size:12px;color:var(--muted);display:block;margin-bottom:4px;">Nombre del asistente de WhatsApp *</label>
              <input class="input" name="agent_name" placeholder="Ej. Asistente de Ventas WhatsApp" required maxlength="80">
            </div>
            <div style="flex:1;min-width:220px;">
              <label style="font-size:12px;color:var(--muted);display:block;margin-bottom:4px;">Identificador de línea WhatsApp Business (Phone Number ID) *</label>
              <input class="input" name="channel_account_id" placeholder="Identificador numérico de tu línea oficial" required maxlength="60">
            </div>
            <div style="flex:1;min-width:220px;">
              <label style="font-size:12px;color:var(--muted);display:block;margin-bottom:4px;">WhatsApp Business Account ID (WABA ID)</label>
              <input class="input" name="waba_id" placeholder="ID numérico de tu cuenta WABA (para Plantillas)" maxlength="60" inputmode="numeric">
            </div>
          </div>
          <div>
            <label style="font-size:12px;color:var(--muted);display:block;margin-bottom:4px;">Clave de acceso oficial de WhatsApp (cifrada AES-256) *</label>
            <input class="input" type="password" name="access_token" placeholder="Pega aquí tu clave permanente oficial" required>
          </div>
          <div>
            <label style="font-size:12px;color:var(--muted);display:block;margin-bottom:4px;">Instrucciones comerciales y tono de atención *</label>
            <textarea class="textarea" name="system_instructions" rows="3" required maxlength="2000" placeholder="Ej. Saluda con amabilidad, resuelve dudas con nuestra base de conocimiento, califica presupuesto y agenda una llamada."></textarea>
          </div>
          <div style="display:flex;gap:8px;">
            <button type="submit" class="btn btn-primary">Guardar y activar WhatsApp</button>
            <button type="button" id="cancelWaConnectBtn" class="btn btn-ghost">Cancelar</button>
          </div>
        </form>
      </div>
    </div>

    <details class="card" style="padding:14px 18px;">
      <summary style="cursor:pointer;font-weight:700;font-size:13.5px;color:var(--muted);">Conectar canal adicional (Instagram, Messenger, Correo o Chat Web)</summary>
      <form method="post" action="/agents/create" style="display:flex;flex-direction:column;gap:10px;margin-top:14px;">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="agent_name" placeholder="Nombre del asistente o canal" required maxlength="80" style="flex:1;min-width:220px;">
          <select name="channel" id="createAgentChannel" class="select" style="flex:1;min-width:220px;" required>
            <option value="whatsapp">WhatsApp Business</option>
            <option value="instagram">Instagram DM</option>
            <option value="messenger">Facebook Messenger</option>
            <option value="web_widget">Chat Web</option>
            <option value="email_agent">Agente de Correo</option>
            <option value="meta_ads_copilot">Analista Meta Ads</option>
          </select>
        </div>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" id="createAgentAcctId" name="channel_account_id" placeholder="ID de cuenta o página" maxlength="60" style="flex:1;min-width:220px;">
          <input class="input" id="createAgentWabaId" name="waba_id" placeholder="WABA ID (solo WhatsApp, opcional)" maxlength="60" inputmode="numeric" style="flex:1;min-width:200px;">
          <input class="input" id="createAgentToken" type="password" name="access_token" placeholder="Token de acceso (cifrado AES-256)" style="flex:1;min-width:220px;">
        </div>
        <textarea class="textarea" name="system_instructions" rows="3" required maxlength="2000" placeholder="Instrucciones comerciales, tono y reglas de atención..."></textarea>
        <button type="submit" class="btn btn-primary" style="align-self:flex-start;" {'data-paywall-lock="conectar canales oficiales en vivo"' if not is_active_sub else ''}>Guardar canal</button>
      </form>
    </details>

    <details class="card" style="padding:14px 18px;">
      <summary style="cursor:pointer;font-weight:700;font-size:13.5px;color:var(--muted);">Avanzado: Webhook propio de Meta (solo si usas tu propia Meta App independiente)</summary>
      <div style="margin-top:12px;font-size:13px;color:var(--muted);line-height:1.55;">
        <p style="margin:0 0 10px;">
          Si conectas tu WhatsApp bajo nuestra app oficial de Algorithm Soluciones, no necesitas configurar nada aquí.
          Si administras tu <strong>propia Meta App</strong> en Meta for Developers, usa esta URL de Callback dedicada y guarda tu <strong>App Secret</strong> (cifrado) y <strong>Verify Token</strong>:
        </p>
        <div style="padding:10px 12px;background:var(--card-2);border:1px solid var(--border);border-radius:8px;margin-bottom:12px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px;color:var(--text);word-break:break-all;">
          {(APP_BASE_URL or "https://panel.algorithmsoluciones.com").rstrip("/")}/webhook/{html.escape(tenant["tenant_id"])}
        </div>
        <form method="post" action="/agents/meta-webhook" style="display:flex;flex-direction:column;gap:10px;">
          <div style="display:flex;gap:10px;flex-wrap:wrap;">
            <div style="flex:1;min-width:240px;">
              <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Meta App Secret propio (cifrado)</label>
              <input class="input" type="password" name="meta_app_secret" autocomplete="new-password" placeholder="{'Guardado y cifrado (dejar vacío para conservar)' if tenant.get('meta_app_secret') else 'Pega aquí el App Secret de tu Meta App'}">
            </div>
            <div style="flex:1;min-width:240px;">
              <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Webhook Verify Token</label>
              <input class="input" name="webhook_verify_token" value="{html.escape(tenant.get('webhook_verify_token') or '', quote=True)}" placeholder="Se genera automáticamente si lo dejas vacío" maxlength="120">
            </div>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
            <button type="submit" class="btn btn-primary" {'data-paywall-lock="configurar webhook propio de Meta"' if not is_active_sub else ''}>Guardar Webhook Meta</button>
            <button type="submit" name="rotate_verify_token" value="1" class="btn btn-ghost" {'data-paywall-lock="rotar Verify Token de Meta"' if not is_active_sub else ''}>Generar / Rotar Verify Token</button>
            <span class="badge" style="background:{'var(--brand-soft)' if tenant.get('meta_app_secret') else 'var(--surface-2)'};color:{'var(--brand)' if tenant.get('meta_app_secret') else 'var(--muted)'};">
              {'App Secret cifrado activo' if tenant.get('meta_app_secret') else 'Sin App Secret propio (usando webhook global)'}
            </span>
          </div>
        </form>
      </div>
    </details>

    {cards or "<div class='card' style='text-align:center;padding:30px 20px;color:var(--muted);font-size:13.5px;'>Aún no tienes canales conectados. Haz clic en <strong>Conectar WhatsApp</strong> arriba o solicita nuestra Configuración Inicial Llave en Mano.</div>"}
    <script>
      (function() {{
        var tog = document.getElementById("toggleWaConnectBtn");
        var pan = document.getElementById("waConnectPanel");
        var can = document.getElementById("cancelWaConnectBtn");
        if (tog && pan) tog.addEventListener("click", function() {{ pan.style.display = pan.style.display === "block" ? "none" : "block"; }});
        if (can && pan) can.addEventListener("click", function() {{ pan.style.display = "none"; }});
      }})();
    </script>
    {agents_js}
    """
    return _shell(tenant, "agents", "Canales y Asistentes", body)


@app.post("/agents/meta-webhook")
async def agents_meta_webhook_update(
    request: Request,
    meta_app_secret: str = Form(""),
    webhook_verify_token: str = Form(""),
    rotate_verify_token: str = Form(""),
    tenant: dict = Depends(require_permission("agents.manage")),
):
    verify_same_origin(request)
    if not has_active_subscription(tenant):
        raise SubscriptionRequiredError(tenant, "configurar un webhook propio de Meta")
    res = await update_tenant_meta_webhook_creds(
        tenant_id=tenant["tenant_id"],
        meta_app_secret=meta_app_secret,
        webhook_verify_token=webhook_verify_token,
        rotate_verify_token=bool(rotate_verify_token),
    )
    await log_audit_event(
        tenant["tenant_id"],
        "agents.meta_webhook_updated",
        "user",
        str(tenant["user_id"]),
        tenant["user_email"],
        "tenant",
        tenant["tenant_id"],
        _get_client_ip(request),
        after_data={
            "has_meta_app_secret": bool(res.get("has_meta_app_secret")),
            "verify_token_rotated": bool(rotate_verify_token),
            "verify_token_configured": bool(res.get("webhook_verify_token")),
        },
    )
    msg = (
        "Verify+Token+rotado+correctamente"
        if rotate_verify_token
        else "Credenciales+de+Webhook+Meta+guardadas"
    )
    return RedirectResponse(url=f"/agents?saved={msg}", status_code=303)


@app.post("/agents/create")
async def agents_create(
    request: Request,
    agent_name: str = Form(...),
    channel: str = Form(...),
    channel_account_id: str = Form(""),
    waba_id: str = Form(""),
    access_token: str = Form(""),
    system_instructions: str = Form(...),
    tenant: dict = Depends(require_permission("agents.manage")),
):
    verify_same_origin(request)
    if not has_active_subscription(tenant):
        raise SubscriptionRequiredError(tenant, "conectar canales oficiales en vivo")
    clean_waba = waba_id.strip()
    if clean_waba and not sanitize_waba_id(clean_waba):
        return RedirectResponse(
            url="/agents?error=El+WABA+ID+debe+ser+numérico+(5+a+32+dígitos)",
            status_code=303,
        )
    existing = await list_tenant_agents(tenant["tenant_id"])
    plan_info = get_effective_plan_spec(tenant)
    if not is_superadmin_tenant(tenant) and len(existing) >= int(plan_info["max_agents"]):
        return RedirectResponse(url="/agents?error=Límite+de+canales+alcanzado+para+tu+plan", status_code=303)
    try:
        if clean_waba:
            await create_agent(
                tenant["tenant_id"],
                agent_name,
                channel,
                channel_account_id,
                access_token,
                system_instructions,
                waba_id=clean_waba,
            )
        else:
            await create_agent(
                tenant["tenant_id"],
                agent_name,
                channel,
                channel_account_id,
                access_token,
                system_instructions,
            )
    except asyncpg.UniqueViolationError:
        return RedirectResponse(
            url="/agents?error=Ese+Phone+Number+ID+o+cuenta+ya+está+asignado+a+otro+agente",
            status_code=303,
        )
    await log_audit_event(
        tenant["tenant_id"],
        "agents.created",
        "user",
        str(tenant["user_id"]),
        tenant["user_email"],
        "agent",
        channel,
        _get_client_ip(request),
        after_data={
            "agent_name": agent_name.strip()[:80],
            "channel": channel.strip()[:40],
            "channel_account_id": channel_account_id.strip()[:60],
            "waba_id": clean_waba[:60],
            "token_configured": bool(access_token.strip()),
        },
    )
    return RedirectResponse(url="/agents?saved=Agente+creado", status_code=303)


@app.post("/agents/update")
async def agents_update(
    request: Request,
    agent_id: int = Form(...),
    agent_name: str = Form(...),
    channel_account_id: str = Form(""),
    waba_id: str | None = Form(None),
    access_token: str = Form(""),
    system_instructions: str = Form(...),
    tenant: dict = Depends(require_permission("agents.manage")),
):
    verify_same_origin(request)
    if not has_active_subscription(tenant):
        raise SubscriptionRequiredError(tenant, "editar o conectar canales en vivo")
    if not agent_name.strip() or not system_instructions.strip():
        return RedirectResponse(
            url="/agents?error=El+nombre+y+las+instrucciones+comerciales+son+obligatorios",
            status_code=303,
        )
    clean_waba: str | None = None
    if waba_id is not None:
        stripped = waba_id.strip()
        if stripped and not sanitize_waba_id(stripped):
            return RedirectResponse(
                url="/agents?error=El+WABA+ID+debe+ser+numérico+(5+a+32+dígitos)",
                status_code=303,
            )
        clean_waba = stripped
    try:
        if clean_waba is not None:
            updated = await update_agent(
                tenant["tenant_id"],
                agent_id,
                agent_name,
                channel_account_id,
                system_instructions,
                access_token,
                waba_id=clean_waba,
            )
        else:
            updated = await update_agent(
                tenant["tenant_id"],
                agent_id,
                agent_name,
                channel_account_id,
                system_instructions,
                access_token,
            )
    except asyncpg.UniqueViolationError:
        return RedirectResponse(
            url="/agents?error=Ese+Phone+Number+ID+o+cuenta+ya+está+asignado+a+otro+agente",
            status_code=303,
        )
    if not updated:
        return RedirectResponse(url="/agents?error=Agente+no+encontrado", status_code=303)
    await log_audit_event(
        tenant["tenant_id"],
        "agents.updated",
        "user",
        str(tenant["user_id"]),
        tenant["user_email"],
        "agent",
        str(agent_id),
        _get_client_ip(request),
        after_data={
            "agent_name": agent_name.strip()[:80],
            "channel_account_id": channel_account_id.strip()[:60],
            "waba_id": clean_waba[:60] if clean_waba is not None else None,
            "token_updated": bool(access_token.strip()),
        },
    )
    return RedirectResponse(url="/agents?saved=Agente+actualizado+correctamente", status_code=303)


@app.post("/agents/toggle")
async def agents_toggle(
    request: Request, agent_id: int = Form(...), tenant: dict = Depends(require_permission("agents.manage"))
):
    verify_same_origin(request)
    if not has_active_subscription(tenant):
        raise SubscriptionRequiredError(tenant, "activar o pausar canales en vivo")
    await toggle_agent_status(tenant["tenant_id"], agent_id)
    await log_audit_event(
        tenant["tenant_id"],
        "agents.toggled",
        "user",
        str(tenant["user_id"]),
        tenant["user_email"],
        "agent",
        str(agent_id),
        _get_client_ip(request),
    )
    return RedirectResponse(url="/agents", status_code=303)


@app.post("/agents/delete")
async def agents_delete(
    request: Request, agent_id: int = Form(...), tenant: dict = Depends(require_permission("agents.manage"))
):
    verify_same_origin(request)
    await delete_agent(tenant["tenant_id"], agent_id)
    await log_audit_event(
        tenant["tenant_id"],
        "agents.deleted",
        "user",
        str(tenant["user_id"]),
        tenant["user_email"],
        "agent",
        str(agent_id),
        _get_client_ip(request),
    )
    return RedirectResponse(url="/agents", status_code=303)


def _select_whatsapp_agent(agents: list[dict], requested_agent_id: int = 0) -> tuple[list[dict], dict | None]:
    wa_agents = [a for a in agents if a.get("channel") == "whatsapp"]
    if not wa_agents:
        return [], None
    if requested_agent_id > 0:
        for a in wa_agents:
            if int(a.get("id") or 0) == requested_agent_id:
                return wa_agents, a
    for a in wa_agents:
        if sanitize_waba_id(a.get("waba_id") or "") and str(a.get("access_token") or "").strip():
            return wa_agents, a
    return wa_agents, wa_agents[0]


@app.get("/templates", response_class=HTMLResponse)
async def templates_page(
    agent_id: int = Query(0),
    saved: str = "",
    error: str = "",
    tenant: dict = Depends(require_permission("agents.manage")),
):
    agents = await list_tenant_agents(tenant["tenant_id"])
    wa_agents, selected = _select_whatsapp_agent(agents, agent_id)
    is_active_sub = has_active_subscription(tenant)

    selector_html = ""
    if len(wa_agents) > 1 and selected:
        opts = "".join(
            f'<option value="{a["id"]}" {"selected" if a["id"] == selected["id"] else ""}>'
            f'{html.escape(a["agent_name"])} (WABA: {html.escape(a.get("waba_id") or "Sin configurar")})</option>'
            for a in wa_agents
        )
        selector_html = f"""
        <form method="get" action="/templates" style="display:flex;gap:8px;align-items:center;margin:0;">
          <select name="agent_id" class="select" onchange="this.form.submit()" style="min-width:240px;">{opts}</select>
        </form>
        """

    selected_id = int(selected["id"]) if selected else 0
    refresh_href = f"/templates?agent_id={selected_id}" if selected_id else "/templates"

    waba_id = sanitize_waba_id((selected or {}).get("waba_id") or "")
    token = str((selected or {}).get("access_token") or "").strip()

    api_error = ""
    templates_items: list[dict] = []
    if selected and waba_id and token:
        res = await list_whatsapp_templates(waba_id, token)
        if res.get("ok"):
            templates_items = res.get("items") or []
        else:
            api_error = str(res.get("detail") or "No se pudieron consultar las plantillas en Meta.")

    status_styles = {
        "APPROVED": ("var(--brand-soft)", "var(--brand)", "Aprobada"),
        "PENDING": ("var(--warning-soft)", "var(--warning)", "En revisión"),
        "REJECTED": ("var(--danger-soft)", "var(--danger)", "Rechazada"),
        "PAUSED": ("var(--surface-2)", "var(--muted)", "Pausada"),
        "DISABLED": ("var(--surface-2)", "var(--muted)", "Deshabilitada"),
    }

    if not selected:
        content_html = """
        <div class="card" style="text-align:center;padding:32px 20px;">
          <strong style="font-size:16px;display:block;margin-bottom:6px;">Aún no tienes un canal de WhatsApp conectado</strong>
          <p style="margin:0 auto 16px;max-width:520px;font-size:13.5px;color:var(--muted);">
            Conecta tu canal oficial de WhatsApp Business en <strong>Canales y Asistentes</strong> e ingresa tu <strong>WABA ID</strong> y token de acceso para administrar tus plantillas de mensajes desde aquí.
          </p>
          <a href="/agents" class="btn btn-primary">Ir a Canales y Asistentes</a>
        </div>
        """
    elif not waba_id or not token:
        missing_parts = []
        if not waba_id:
            missing_parts.append("WABA ID (WhatsApp Business Account ID)")
        if not token:
            missing_parts.append("Token permanente de WhatsApp Cloud API")
        missing_txt = " y ".join(missing_parts)
        content_html = f"""
        <div class="card" style="border-color:var(--warning-border, var(--border));">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;">
            <div style="max-width:640px;">
              <strong style="font-size:16px;display:block;margin-bottom:6px;">Falta configurar {html.escape(missing_txt)}</strong>
              <p style="margin:0;font-size:13.5px;color:var(--muted);line-height:1.55;">
                Para consultar y crear plantillas en Meta Graph API para el canal <strong>{html.escape(selected["agent_name"])}</strong>, edita este canal en <strong>Canales y Asistentes</strong> y guarda su <strong>WABA ID</strong> numérico y su token de acceso.
              </p>
            </div>
            <a href="/agents" class="btn btn-primary">Configurar en Canales</a>
          </div>
        </div>
        """
    else:
        cat_options = "".join(
            f'<option value="{c}">{c}</option>' for c in WHATSAPP_TEMPLATE_CATEGORIES
        )
        lang_options = "".join(
            f'<option value="{code}">{html.escape(lbl)} ({code})</option>'
            for code, lbl in WHATSAPP_TEMPLATE_LANGUAGES
        )
        submit_attr = (
            'data-paywall-lock="crear plantillas de WhatsApp en Meta"'
            if not is_active_sub
            else ""
        )
        rows_html = ""
        for item in templates_items:
            st = str(item.get("status") or "UNKNOWN").upper()
            st_bg, st_fg, st_lbl = status_styles.get(st, ("var(--surface-2)", "var(--muted)", st))
            body_preview = html.escape(item.get("body") or "Sin cuerpo de texto")
            rows_html += f"""
            <div class="card" style="padding:14px 16px;margin-bottom:10px;">
              <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
                <div style="display:flex;align-items:center;flex-wrap:wrap;gap:8px;">
                  <strong style="font-size:14.5px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;">{html.escape(item.get("name") or "")}</strong>
                  <span class="badge" style="background:var(--surface-2);color:var(--text);">{html.escape(item.get("category") or "N/A")}</span>
                  <span class="badge" style="background:var(--surface-2);color:var(--muted);">{html.escape(item.get("language") or "")}</span>
                </div>
                <span class="badge" style="background:{st_bg};color:{st_fg};">{html.escape(st_lbl)}</span>
              </div>
              <p style="margin:10px 0 0;font-size:13px;color:var(--muted);white-space:pre-wrap;line-height:1.5;">{body_preview}</p>
            </div>
            """

        empty_list_html = (
            '<div class="card" style="text-align:center;padding:28px 18px;color:var(--muted);font-size:13.5px;">'
            "No se encontraron plantillas en esta cuenta WABA todavía. Crea tu primera plantilla arriba para enviarla a aprobación de Meta."
            "</div>"
        )

        content_html = f"""
        {_notice_box(api_error, "err")}
        <div class="card" style="border-color:var(--brand-border);">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:12px;">
            <div>
              <strong style="font-size:16px;">Crear nueva plantilla de mensaje</strong>
              <div style="font-size:12.5px;color:var(--muted);">Se envía directamente a Meta Cloud API (WABA ID: <code>{html.escape(waba_id)}</code>) para revisión y aprobación.</div>
            </div>
            <span class="badge" style="background:var(--brand-soft);color:var(--brand);">{html.escape(selected["agent_name"])}</span>
          </div>
          <form method="post" action="/templates/create" style="display:flex;flex-direction:column;gap:12px;">
            <input type="hidden" name="agent_id" value="{selected_id}">
            <div style="display:flex;gap:10px;flex-wrap:wrap;">
              <div style="flex:1.4;min-width:220px;">
                <label style="font-size:12px;color:var(--muted);display:block;margin-bottom:4px;">Nombre de la plantilla *</label>
                <input class="input" name="name" placeholder="ej. confirmacion_cita" required maxlength="120" pattern="[a-z0-9_]+" title="Solo letras minúsculas, números y guiones bajos">
              </div>
              <div style="flex:1;min-width:180px;">
                <label style="font-size:12px;color:var(--muted);display:block;margin-bottom:4px;">Categoría *</label>
                <select name="category" class="select" required>{cat_options}</select>
              </div>
              <div style="flex:1;min-width:180px;">
                <label style="font-size:12px;color:var(--muted);display:block;margin-bottom:4px;">Idioma *</label>
                <select name="language" class="select" required>{lang_options}</select>
              </div>
            </div>
            <div>
              <label style="font-size:12px;color:var(--muted);display:block;margin-bottom:4px;">Cuerpo del mensaje (BODY) *</label>
              <textarea class="textarea" name="body_text" rows="3" required maxlength="1024" placeholder="Hola {{{{1}}}}, confirmamos tu cita con nuestro equipo el {{{{2}}}}. Responde si necesitas reprogramar."></textarea>
            </div>
            <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
              <button type="submit" class="btn btn-primary" {submit_attr}>{UI_ICONS["plus"]}<span>Crear plantilla en Meta</span></button>
              <span style="font-size:12px;color:var(--muted);">Usa minúsculas y guiones bajos en el nombre (ej. <code>seguimiento_cotizacion</code>).</span>
            </div>
          </form>
        </div>

        <div style="display:flex;justify-content:space-between;align-items:center;margin:18px 0 10px;flex-wrap:wrap;gap:8px;">
          <strong style="font-size:15.5px;">Plantillas registradas en Meta ({len(templates_items)})</strong>
          <a href="{html.escape(refresh_href, quote=True)}" class="btn btn-ghost" style="padding:6px 12px;font-size:12.5px;">{UI_ICONS["refresh"]}<span>Refrescar plantillas</span></a>
        </div>
        {rows_html or empty_list_html}
        """

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;flex-wrap:wrap;gap:10px;">
      <div>
        <h1 style="margin:0;font-size:24px;">Plantillas WhatsApp</h1>
        <div style="font-size:13px;color:var(--muted);">Consulta y crea plantillas oficiales de WhatsApp Business (Message Templates) conectadas con Meta Graph API.</div>
      </div>
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
        {selector_html}
        <a href="{html.escape(refresh_href, quote=True)}" class="btn btn-ghost">{UI_ICONS["refresh"]}<span>Refrescar</span></a>
        <a href="/agents" class="btn btn-ghost">Configurar WABA ID</a>
      </div>
    </div>
    {_notice_box(saved, "ok")}{_notice_box(error, "err")}
    {content_html}
    """
    return _shell(tenant, "templates", "Plantillas WhatsApp", body)


@app.post("/templates/create")
async def templates_create(
    request: Request,
    agent_id: int = Form(0),
    name: str = Form(...),
    category: str = Form("UTILITY"),
    language: str = Form("es_MX"),
    body_text: str = Form(...),
    tenant: dict = Depends(require_permission("agents.manage")),
):
    verify_same_origin(request)
    if not has_active_subscription(tenant):
        raise SubscriptionRequiredError(tenant, "crear plantillas de WhatsApp en Meta")

    agents = await list_tenant_agents(tenant["tenant_id"])
    _, selected = _select_whatsapp_agent(agents, agent_id)
    if not selected:
        return RedirectResponse(
            url="/templates?error=No+tienes+un+canal+de+WhatsApp+configurado",
            status_code=303,
        )
    waba_id = sanitize_waba_id(selected.get("waba_id") or "")
    token = str(selected.get("access_token") or "").strip()
    if not waba_id or not token:
        return RedirectResponse(
            url=f"/templates?agent_id={selected['id']}&error=Configura+el+WABA+ID+y+el+token+en+Canales+primero",
            status_code=303,
        )

    res = await create_whatsapp_template(
        waba_id=waba_id,
        access_token=token,
        name=name,
        category=category,
        language=language,
        body_text=body_text,
    )
    if not res.get("ok"):
        err_msg = quote(str(res.get("detail") or "Error al crear plantilla en Meta"), safe="")
        return RedirectResponse(
            url=f"/templates?agent_id={selected['id']}&error={err_msg}",
            status_code=303,
        )

    await log_audit_event(
        tenant["tenant_id"],
        "whatsapp.template_created",
        "user",
        str(tenant["user_id"]),
        tenant["user_email"],
        "whatsapp_template",
        str(res.get("id") or res.get("name") or ""),
        _get_client_ip(request),
        after_data={
            "agent_id": selected["id"],
            "waba_id": waba_id,
            "name": res.get("name"),
            "category": res.get("category"),
            "language": res.get("language"),
            "status": res.get("status"),
        },
    )
    ok_msg = quote(
        f"Plantilla '{res.get('name')}' enviada a Meta (estado: {res.get('status')}).",
        safe="",
    )
    return RedirectResponse(
        url=f"/templates?agent_id={selected['id']}&saved={ok_msg}",
        status_code=303,
    )


# --- Knowledge Base (Lectura todos; edición Dueño/Admin) ---
@app.get("/knowledge", response_class=HTMLResponse)
async def knowledge_page(
    saved: str = Query(""),
    error: str = Query(""),
    tenant: dict = Depends(require_current_tenant),
):
    can_edit = has_permission(tenant["user_role"], "knowledge.edit")
    docs = await get_knowledge_docs(tenant["tenant_id"])

    add_card = (
        f"""
        <div class="card">
          <h3 style="margin-top:0;font-size:16px;display:flex;align-items:center;gap:8px;">{UI_ICONS["plus"]}<span>Añadir documento o política</span></h3>
          <form method="post" action="/knowledge/add" style="display:flex;flex-direction:column;gap:10px;">
            <input class="input" name="title" placeholder="Título (ej. Precios, Envíos, Garantías)" required maxlength="120">
            <textarea class="textarea" name="content" rows="4" placeholder="Escribe los detalles exactos..." required maxlength="4000"></textarea>
            <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Guardar en memoria</button>
          </form>
        </div>
        """
        if can_edit
        else "<div class='badge' style='background:var(--info-soft);color:var(--info);margin-bottom:16px;'>Modo consulta — solo Dueño/Admin pueden editar</div>"
    )

    docs_html = ""
    for d in docs:
        doc_id = d["id"]
        actions_html = (
            f"""
            <div style="display:flex;gap:6px;flex-wrap:wrap;flex-shrink:0;">
              <button type="button" class="btn btn-primary" data-edit-doc="{doc_id}" style="padding:6px 12px;font-size:12px;">{UI_ICONS["edit"]}<span>Editar</span></button>
              <form method="post" action="/knowledge/delete" style="margin:0;"><input type="hidden" name="doc_id" value="{doc_id}"><button type="submit" class="btn btn-danger">Borrar</button></form>
            </div>
            """
            if can_edit
            else ""
        )
        edit_box_html = (
            f"""
            <div id="editDocBox-{doc_id}" style="display:none;margin-top:14px;padding-top:14px;border-top:1px solid var(--border);">
              <form method="post" action="/knowledge/update" class="kb-edit-form" data-doc-id="{doc_id}" style="display:flex;flex-direction:column;gap:10px;">
                <input type="hidden" name="doc_id" value="{doc_id}">
                <div>
                  <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Título del documento</label>
                  <input class="input" name="title" value="{html.escape(d['title'], quote=True)}" required maxlength="120">
                </div>
                <div>
                  <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Contenido consultado por la IA</label>
                  <textarea class="textarea" name="content" rows="4" required maxlength="4000">{html.escape(d['content'])}</textarea>
                </div>
                <div class="kb-edit-fb" style="font-size:12px;min-height:16px;"></div>
                <div style="display:flex;gap:8px;flex-wrap:wrap;">
                  <button type="submit" class="btn btn-primary">Guardar cambios</button>
                  <button type="button" class="btn btn-ghost" data-cancel-doc="{doc_id}">Cancelar</button>
                </div>
              </form>
            </div>
            """
            if can_edit
            else ""
        )
        docs_html += f"""
        <div class="card" id="kbCard-{doc_id}">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;">
            <div style="flex:1;min-width:220px;">
              <strong class="kb-doc-title" style="color:var(--brand);font-size:15px;">{html.escape(d['title'])}</strong>
              <p class="kb-doc-content" style="margin:6px 0 0;font-size:13px;color:var(--muted);white-space:pre-wrap;">{html.escape(d['content'])}</p>
            </div>
            {actions_html}
          </div>
          {edit_box_html}
        </div>
        """

    knowledge_js = (
        """
        <script>
          (function() {
            document.querySelectorAll("[data-edit-doc]").forEach(function(btn) {
              btn.addEventListener("click", function() {
                var id = btn.getAttribute("data-edit-doc");
                var box = document.getElementById("editDocBox-" + id);
                if (!box) return;
                var isOpen = box.style.display === "block";
                box.style.display = isOpen ? "none" : "block";
                if (!isOpen) {
                  var inp = box.querySelector("input[name='title']");
                  if (inp) inp.focus();
                }
              });
            });

            document.querySelectorAll("[data-cancel-doc]").forEach(function(btn) {
              btn.addEventListener("click", function() {
                var id = btn.getAttribute("data-cancel-doc");
                var box = document.getElementById("editDocBox-" + id);
                var card = document.getElementById("kbCard-" + id);
                if (box && card) {
                  var curTitle = (card.querySelector(".kb-doc-title") || {}).textContent || "";
                  var curContent = (card.querySelector(".kb-doc-content") || {}).textContent || "";
                  var tInp = box.querySelector("input[name='title']");
                  var cInp = box.querySelector("textarea[name='content']");
                  var fb = box.querySelector(".kb-edit-fb");
                  if (tInp) tInp.value = curTitle;
                  if (cInp) cInp.value = curContent;
                  if (fb) fb.textContent = "";
                  box.style.display = "none";
                }
              });
            });

            document.querySelectorAll(".kb-edit-form").forEach(function(form) {
              form.addEventListener("submit", function(ev) {
                ev.preventDefault();
                var id = form.getAttribute("data-doc-id");
                var tInp = form.querySelector("input[name='title']");
                var cInp = form.querySelector("textarea[name='content']");
                var fb = form.querySelector(".kb-edit-fb");
                var submitBtn = form.querySelector("button[type='submit']");
                var titleVal = (tInp ? tInp.value : "").trim();
                var contentVal = (cInp ? cInp.value : "").trim();
                if (!titleVal || !contentVal) {
                  if (fb) { fb.style.color = "var(--danger)"; fb.textContent = "Título y contenido son obligatorios."; }
                  return;
                }
                if (submitBtn) { submitBtn.disabled = true; submitBtn.textContent = "Guardando..."; }
                if (fb) { fb.style.color = "var(--muted)"; fb.textContent = "Actualizando memoria de IA..."; }
                fetch("/api/v1/knowledge/" + encodeURIComponent(id), {
                  method: "PATCH",
                  credentials: "same-origin",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ title: titleVal, content: contentVal })
                })
                  .then(function(r) {
                    return r.json().then(function(d) { return { ok: r.ok, data: d }; });
                  })
                  .then(function(res) {
                    if (!res.ok) {
                      throw new Error((res.data && res.data.detail) || "No se pudo actualizar el documento.");
                    }
                    var item = res.data.item || { title: titleVal, content: contentVal };
                    var card = document.getElementById("kbCard-" + id);
                    if (card) {
                      var tEl = card.querySelector(".kb-doc-title");
                      var cEl = card.querySelector(".kb-doc-content");
                      if (tEl) tEl.textContent = item.title;
                      if (cEl) cEl.textContent = item.content;
                    }
                    var box = document.getElementById("editDocBox-" + id);
                    if (fb) { fb.style.color = "var(--brand)"; fb.textContent = "Documento actualizado en memoria."; }
                    if (box) box.style.display = "none";
                    var banner = document.getElementById("kbLiveNotice");
                    if (banner) {
                      banner.style.display = "flex";
                      var sp = banner.querySelector("span");
                      if (sp) sp.textContent = "Cambios guardados y sincronizados con la memoria de tu asistente IA.";
                    }
                  })
                  .catch(function(err) {
                    if (fb) { fb.style.color = "var(--danger)"; fb.textContent = (err && err.message) || "Error al guardar."; }
                  })
                  .finally(function() {
                    if (submitBtn) { submitBtn.disabled = false; submitBtn.textContent = "Guardar cambios"; }
                  });
              });
            });
          })();
        </script>
        """
        if can_edit
        else ""
    )

    body = f"""
    <h1 style="margin:0 0 6px;font-size:24px;">Base de conocimiento</h1>
    <p style="color:var(--muted);font-size:13.5px;margin-top:0;margin-bottom:20px;">Precios, horarios, políticas y guías comerciales consultadas en tiempo real.</p>
    {_notice_box(saved, "ok")}{_notice_box(error, "err")}
    <div id="kbLiveNotice" style="display:none;align-items:center;gap:8px;background:var(--brand-soft);border:1px solid var(--brand-border);color:var(--brand);padding:11px 14px;border-radius:10px;margin-bottom:16px;font-size:13px;font-weight:500;">{UI_ICONS["check"]}<span></span></div>
    {add_card}{docs_html or "<p style='color:var(--muted);font-size:13px;'>Aún no hay documentos.</p>"}
    {knowledge_js}
    """
    return _shell(tenant, "knowledge", "Base de Conocimiento", body)


@app.post("/knowledge/add")
async def knowledge_add(
    request: Request,
    title: str = Form(...),
    content: str = Form(...),
    tenant: dict = Depends(require_permission("knowledge.edit")),
):
    verify_same_origin(request)
    await add_knowledge_doc(tenant["tenant_id"], title, content)
    return RedirectResponse(url="/knowledge?saved=Documento+guardado+en+memoria", status_code=303)


@app.post("/knowledge/update")
async def knowledge_update_form(
    request: Request,
    doc_id: int = Form(...),
    title: str = Form(...),
    content: str = Form(...),
    tenant: dict = Depends(require_permission("knowledge.edit")),
):
    verify_same_origin(request)
    updated = await update_knowledge_doc(tenant["tenant_id"], doc_id, title, content)
    if not updated:
        return RedirectResponse(url="/knowledge?error=No+se+pudo+actualizar+el+documento", status_code=303)
    await log_audit_event(
        tenant["tenant_id"],
        "knowledge.updated",
        "user",
        str(tenant["user_id"]),
        tenant["user_email"],
        "knowledge_doc",
        str(doc_id),
        _get_client_ip(request),
        after_data={"title": updated["title"], "content_len": len(updated["content"])},
    )
    return RedirectResponse(url="/knowledge?saved=Documento+actualizado+en+memoria", status_code=303)


@app.post("/knowledge/delete")
async def knowledge_delete(
    request: Request, doc_id: int = Form(...), tenant: dict = Depends(require_permission("knowledge.edit"))
):
    verify_same_origin(request)
    await delete_knowledge_doc(tenant["tenant_id"], doc_id)
    return RedirectResponse(url="/knowledge?saved=Documento+eliminado", status_code=303)


# --- Settings: Integrations & Email Branding (SOLO Dueño) ---
@app.get("/settings", response_class=HTMLResponse)
async def settings_page(
    request: Request, saved: str = Query(""), tenant: dict = Depends(require_permission("settings.manage"))
):
    base_url = _base_url(request)
    shopify_webhook_url = f"{base_url}/webhooks/shopify/{tenant['tenant_id']}"
    google_ads_webhook_url = f"{base_url}/webhooks/google-ads/{tenant['tenant_id']}"
    leads_webhook_url = f"{base_url}/webhooks/leads/{tenant['tenant_id']}"
    lead_key = tenant.get("webhook_lead_key", "")

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:8px;">
      <h1 style="margin:0;font-size:24px;">Configuración e integraciones</h1>
      <a href="/billing" class="btn btn-ghost">{UI_ICONS["billing"]}<span>Pagos y suscripción</span></a>
    </div>
    <p style="color:var(--muted);font-size:13.5px;margin-top:0;margin-bottom:20px;">Exclusivo para el <strong>Dueño</strong>. Credenciales almacenadas con cifrado AES-256.</p>
    {_notice_box(saved, "ok")}

    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:14px;">
        <h3 style="margin:0;display:flex;align-items:center;gap:8px;">{UI_ICONS["mail"]}<span>Diseño visual de correo electrónico</span></h3>
        <a href="/settings/email-preview" target="_blank" rel="noopener" class="btn btn-ghost">{UI_ICONS["eye"]}<span>Vista previa HTML</span></a>
      </div>
      <form method="post" action="/settings/email-branding" style="display:flex;flex-direction:column;gap:12px;">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="email_logo_url" value="{html.escape(tenant.get('email_logo_url', ''))}" placeholder="URL HTTPS Logotipo" style="flex:1;min-width:240px;">
          <input type="color" name="email_brand_color" value="{html.escape(tenant.get('email_brand_color', '#087354'))}" style="width:48px;height:40px;border:1px solid var(--border);border-radius:8px;background:transparent;">
        </div>
        <input class="input" name="email_banner_url" value="{html.escape(tenant.get('email_banner_url', ''))}" placeholder="URL HTTPS Banner principal">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="email_cta_text" value="{html.escape(tenant.get('email_cta_text', ''))}" placeholder="Texto del botón CTA" style="flex:1;min-width:200px;">
          <input class="input" name="email_cta_url" value="{html.escape(tenant.get('email_cta_url', ''))}" placeholder="Enlace HTTPS del botón" style="flex:1;min-width:220px;">
        </div>
        <textarea class="textarea" name="email_signature" rows="2" placeholder="Firma comercial">{html.escape(tenant.get('email_signature', ''))}</textarea>
        <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Guardar diseño</button>
      </form>
      <hr style="border:0;border-top:1px solid var(--border);margin:16px 0;">
      <form method="post" action="/settings/test-email" style="display:flex;gap:8px;flex-wrap:wrap;">
        <input class="input" type="email" name="test_email" value="{html.escape(tenant['user_email'])}" required style="max-width:280px;">
        <button type="submit" class="btn btn-ghost">{UI_ICONS["send"]}<span>Enviar correo de prueba</span></button>
      </form>
    </div>

    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
        <h3 style="margin:0;display:flex;align-items:center;gap:8px;">{UI_ICONS["globe"]}<span>Google Ads Lead Form Extensions y Formularios Web</span></h3>
        <form method="post" action="/settings/rotate-lead-key" style="margin:0;"><button type="submit" class="btn btn-ghost" style="font-size:12px;">{UI_ICONS["refresh"]}<span>Rotar google_key</span></button></form>
      </div>
      <div style="font-size:12.5px;display:grid;gap:8px;">
        <div><strong>URL Oficial Google Ads Lead Form:</strong><br><code style="display:block;margin-top:4px;padding:7px 10px;overflow-x:auto;">{html.escape(google_ads_webhook_url)}</code></div>
        <div><strong>URL Formularios Web / Zapier / Make:</strong><br><code style="display:block;margin-top:4px;padding:7px 10px;overflow-x:auto;">{html.escape(leads_webhook_url)}?key={html.escape(lead_key)}</code></div>
        <form method="post" action="/settings/lead-key" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:4px;">
          <input class="input" name="google_key" value="{html.escape(lead_key, quote=True)}" placeholder="Clave google_key para Google Ads" required maxlength="120" style="flex:1;min-width:220px;font-family:monospace;">
          <button type="submit" class="btn btn-primary">Guardar google_key</button>
        </form>
      </div>
    </div>

    <form method="post" action="/settings" class="card" style="display:flex;flex-direction:column;gap:14px;">
      <h3 style="margin:0;">Empresa y reglas de escalado</h3>
      <input class="input" name="company_name" value="{html.escape(tenant['company_name'])}" required>
      <input class="input" name="website" value="{html.escape(tenant.get('website', ''))}" placeholder="Sitio web">
      <input class="input" name="call_slots" value="{html.escape(tenant.get('call_slots', ''))}" placeholder="Opcional: enlace de Google Calendar / Calendly o referencia general de horario">
      <textarea class="textarea" name="escalation_rules" rows="2" required>{html.escape(tenant.get('escalation_rules', ''))}</textarea>
      <input class="input" name="human_agent_phone" value="{html.escape(tenant.get('human_agent_phone', ''))}" placeholder="WhatsApp supervisor">

      <hr style="border:0;border-top:1px solid var(--border);width:100%;">
      <h3 style="margin:0;">Shopify</h3>
      <div style="font-size:12px;color:var(--muted);">URL Webhook: <code>{html.escape(shopify_webhook_url)}</code></div>
      <input class="input" name="shopify_domain" value="{html.escape(tenant.get('shopify_domain', ''))}" placeholder="mitienda.myshopify.com">
      <input class="input" type="password" name="new_shopify_token" placeholder="{'Guardado (vacío para conservar)' if tenant.get('shopify_access_token') else 'Shopify Admin Token'}">
      <input class="input" type="password" name="new_shopify_secret" placeholder="{'Guardado (vacío para conservar)' if tenant.get('shopify_webhook_secret') else 'Shopify Webhook Secret'}">

      <hr style="border:0;border-top:1px solid var(--border);width:100%;">
      <h3 style="margin:0;">Meta Ads</h3>
      <input class="input" name="meta_ad_account_id" value="{html.escape(tenant.get('meta_ad_account_id', ''))}" placeholder="act_123456789">
      <input class="input" name="meta_audience_id" value="{html.escape(tenant.get('meta_audience_id', ''))}" placeholder="Custom Audience ID">
      <input class="input" type="password" name="new_ads_token" placeholder="{'Guardado (vacío para conservar)' if tenant.get('ads_access_token') else 'Meta Marketing Token'}">

      <hr style="border:0;border-top:1px solid var(--border);width:100%;">
      <h3 style="margin:0;">SMS Twilio</h3>
      <div style="display:flex;gap:10px;flex-wrap:wrap;">
        <input class="input" name="twilio_account_sid" value="{html.escape(tenant.get('twilio_account_sid', ''))}" placeholder="Twilio Account SID" style="flex:1;min-width:220px;">
        <input class="input" name="twilio_from_number" value="{html.escape(tenant.get('twilio_from_number', ''))}" placeholder="+52..." style="flex:1;min-width:180px;">
      </div>
      <input class="input" type="password" name="new_twilio_token" placeholder="{'Guardado (vacío para conservar)' if tenant.get('twilio_auth_token') else 'Twilio Auth Token'}">

      <hr style="border:0;border-top:1px solid var(--border);width:100%;">
      <h3 style="margin:0;">SMTP</h3>
      <div style="display:flex;gap:10px;flex-wrap:wrap;">
        <input class="input" name="smtp_host" value="{html.escape(tenant.get('smtp_host', ''))}" placeholder="smtp.gmail.com" style="flex:2;min-width:200px;">
        <input class="input" type="number" name="smtp_port" value="{tenant.get('smtp_port', 587)}" style="width:110px;">
      </div>
      <input class="input" name="smtp_user" value="{html.escape(tenant.get('smtp_user', ''))}" placeholder="Usuario SMTP">
      <input class="input" type="password" name="new_smtp_pass" placeholder="{'Guardado (vacío para conservar)' if tenant.get('smtp_password') else 'Contraseña / App Password SMTP'}">

      <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Guardar integraciones</button>
    </form>
    """
    return _shell(tenant, "settings", "Configuración e Integraciones", body)


@app.get("/settings/email-preview", response_class=HTMLResponse)
async def settings_email_preview(tenant: dict = Depends(require_permission("settings.manage"))):
    return render_branded_email_html(
        f"Hola Andrea,\n\nGracias por contactar con {tenant['company_name']}.",
        company_name=tenant["company_name"],
        tenant_cfg=tenant,
    )


@app.post("/settings/email-branding")
async def settings_save_email_branding(
    request: Request,
    email_logo_url: str = Form(""),
    email_banner_url: str = Form(""),
    email_brand_color: str = Form("#6366f1"),
    email_cta_text: str = Form(""),
    email_cta_url: str = Form(""),
    email_signature: str = Form(""),
    tenant: dict = Depends(require_permission("settings.manage")),
):
    verify_same_origin(request)
    await update_tenant_email_branding(
        tenant["tenant_id"], email_logo_url, email_banner_url, email_brand_color,
        email_cta_text, email_cta_url, email_signature,
    )
    return RedirectResponse(url="/settings?saved=Diseño+de+correo+guardado", status_code=303)


@app.post("/settings/test-email")
async def settings_send_test_email(
    request: Request,
    test_email: str = Form(...),
    tenant: dict = Depends(require_permission("settings.manage")),
):
    verify_same_origin(request)
    ok = await send_commercial_email(
        test_email,
        f"Prueba de diseño — {tenant['company_name']}",
        f"Hola,\n\nCorreo de prueba de {tenant['company_name']}.",
        company_name=tenant["company_name"],
        tenant_cfg=tenant,
    )
    return RedirectResponse(
        url=f"/settings?saved={'Correo+de+prueba+enviado' if ok else 'Error+al+enviar+correo+de+prueba'}",
        status_code=303,
    )


@app.post("/settings/rotate-lead-key")
async def settings_rotate_lead_key(
    request: Request, tenant: dict = Depends(require_permission("settings.manage"))
):
    verify_same_origin(request)
    await regenerate_webhook_lead_key(tenant["tenant_id"])
    await log_audit_event(
        tenant["tenant_id"], "settings.lead_key_rotated", "user", str(tenant["user_id"]),
        tenant["user_email"], "tenant", tenant["tenant_id"], _get_client_ip(request),
    )
    return RedirectResponse(url="/settings?saved=Nueva+llave+secreta+generada", status_code=303)


@app.post("/settings/lead-key")
async def settings_save_lead_key(
    request: Request,
    google_key: str = Form(...),
    tenant: dict = Depends(require_permission("settings.manage")),
):
    verify_same_origin(request)
    await set_webhook_lead_key(tenant["tenant_id"], google_key)
    await log_audit_event(
        tenant["tenant_id"], "settings.lead_key_updated", "user", str(tenant["user_id"]),
        tenant["user_email"], "tenant", tenant["tenant_id"], _get_client_ip(request),
    )
    return RedirectResponse(url="/settings?saved=Clave+google_key+actualizada", status_code=303)


@app.post("/settings")
async def settings_save(
    request: Request,
    company_name: str = Form(...),
    website: str = Form(""),
    call_slots: str = Form(""),
    escalation_rules: str = Form(...),
    human_agent_phone: str = Form(""),
    shopify_domain: str = Form(""),
    new_shopify_token: str = Form(""),
    new_shopify_secret: str = Form(""),
    meta_ad_account_id: str = Form(""),
    meta_audience_id: str = Form(""),
    new_ads_token: str = Form(""),
    twilio_account_sid: str = Form(""),
    new_twilio_token: str = Form(""),
    twilio_from_number: str = Form(""),
    smtp_host: str = Form(""),
    smtp_port: int = Form(587),
    smtp_user: str = Form(""),
    new_smtp_pass: str = Form(""),
    tenant: dict = Depends(require_permission("settings.manage")),
):
    verify_same_origin(request)
    await update_tenant_settings(
        tenant["tenant_id"], company_name, website, call_slots, escalation_rules,
        human_agent_phone, meta_ad_account_id, meta_audience_id, new_ads_token,
        shopify_domain, new_shopify_token, new_shopify_secret, smtp_host, smtp_port,
        smtp_user, new_smtp_pass, twilio_account_sid, new_twilio_token, twilio_from_number,
    )
    await log_audit_event(
        tenant["tenant_id"], "settings.updated", "user", str(tenant["user_id"]),
        tenant["user_email"], "tenant", tenant["tenant_id"], _get_client_ip(request),
    )
    return RedirectResponse(url="/settings?saved=Integraciones+guardadas+y+cifradas", status_code=303)


# --- Embeddable Web Chat Widget (Protegido por Origin Allowlist + Rate Limit) ---
@app.get("/widget.js")
async def embeddable_widget_script(request: Request, tenant: str = Query("algorithm")):
    api_js = json.dumps(f"{_base_url(request)}/api/widget/chat")
    tenant_js = json.dumps(tenant)
    js = f"""
    (function() {{
      const API = {api_js};
      const TENANT = {tenant_js};
      let vid = localStorage.getItem("saas_vid");
      if (!vid) {{ vid = "web_" + Math.random().toString(36).slice(2, 10); localStorage.setItem("saas_vid", vid); }}
      const params = new URLSearchParams(window.location.search || "");
      const attrKeys = ["utm_source", "utm_medium", "utm_campaign", "gclid"];
      const attr = {{}};
      attrKeys.forEach((k) => {{
        const v = (params.get(k) || "").trim();
        if (v) {{
          try {{ sessionStorage.setItem("alg_" + k, v); }} catch (e) {{}}
          attr[k] = v;
        }} else {{
          try {{ attr[k] = sessionStorage.getItem("alg_" + k) || ""; }} catch (e) {{ attr[k] = ""; }}
        }}
      }});
      const btn = document.createElement("button");
      btn.textContent = "Asistencia en línea";
      Object.assign(btn.style, {{position:"fixed",bottom:"20px",right:"20px",zIndex:"99999",background:"#087354",color:"#fff",border:"1px solid #065c43",borderRadius:"999px",padding:"12px 18px",fontWeight:"700",fontSize:"13.5px",cursor:"pointer",fontFamily:"Manrope,system-ui,sans-serif",boxShadow:"0 8px 22px rgba(7,11,22,0.18)"}});
      const box = document.createElement("div");
      Object.assign(box.style, {{display:"none",position:"fixed",bottom:"76px",right:"20px",width:"340px",maxWidth:"calc(100vw - 32px)",height:"430px",zIndex:"99999",background:"#ffffff",color:"#0b1020",borderRadius:"14px",border:"1px solid #dfe5f0",flexDirection:"column",overflow:"hidden",fontFamily:"Manrope,system-ui,sans-serif",boxShadow:"0 14px 36px rgba(7,11,22,0.18)"}});
      box.innerHTML = '<div style="padding:13px 15px;background:#081524;color:#fff;font-weight:700;font-size:13.5px;">Asistente comercial</div><div id="saas-msgs" style="flex:1;padding:12px;overflow-y:auto;font-size:13px;background:#f6f7fb;"></div><form id="saas-form" style="display:flex;border-top:1px solid #dfe5f0;background:#fff;"><input id="saas-inp" placeholder="Escribe tu consulta..." style="flex:1;padding:12px;border:none;background:#fff;color:#0b1020;outline:none;font-size:16px;"><button style="background:#087354;color:#fff;border:none;padding:0 16px;font-weight:700;cursor:pointer;">Enviar</button></form>';
      document.body.appendChild(btn); document.body.appendChild(box);
      const msgs = box.querySelector("#saas-msgs");
      function addMsg(content, isUser) {{
        const row = document.createElement("div");
        row.style.margin = "6px 0"; row.style.textAlign = isUser ? "right" : "left";
        const span = document.createElement("span");
        span.textContent = content;
        span.style.background = isUser ? "#087354" : "#ffffff";
        span.style.color = isUser ? "#ffffff" : "#0b1020";
        span.style.border = isUser ? "none" : "1px solid #dfe5f0";
        span.style.padding = "8px 11px"; span.style.borderRadius = "10px"; span.style.display = "inline-block";
        row.appendChild(span); msgs.appendChild(row); msgs.scrollTop = msgs.scrollHeight;
      }}
      btn.onclick = () => {{ box.style.display = box.style.display === "none" ? "flex" : "none"; }};
      box.querySelector("#saas-form").onsubmit = async (e) => {{
        e.preventDefault();
        const inp = box.querySelector("#saas-inp");
        const txt = inp.value.trim(); if (!txt) return;
        inp.value = ""; addMsg(txt, true);
        const res = await fetch(API, {{method:"POST",headers:{{"Content-Type":"application/json"}},body:JSON.stringify({{tenant_id:TENANT,visitor_id:vid,text:txt,utm_source:attr.utm_source,utm_medium:attr.utm_medium,utm_campaign:attr.utm_campaign,gclid:attr.gclid}})}});
        const data = await res.json();
        addMsg(data.reply_text || data.detail || "...", false);
      }};
    }})();
    """
    return Response(content=js, media_type="application/javascript")


@app.options("/api/widget/chat")
async def widget_chat_options():
    return Response(status_code=204)


@app.post("/api/widget/chat")
async def widget_chat_endpoint(request: Request, req: WidgetChatRequest):
    tid = req.tenant_id.strip()[:50]
    tenant = await get_tenant_by_id(tid)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")

    if not (has_active_subscription(tenant) or await tenant_has_superadmin_owner(tid)):
        raise HTTPException(
            status_code=402,
            detail="El asistente web requiere un plan activo. Contacta al administrador de esta empresa.",
        )

    origin = request.headers.get("origin") or request.headers.get("referer") or ""
    if not is_widget_origin_allowed(origin, tenant.get("allowed_widget_origins", "")):
        raise HTTPException(status_code=403, detail="Origin not allowed for this widget")

    ip = _get_client_ip(request)
    ok_rl, _ = await check_rate_limit(f"widget:{tid}:{ip}", max_requests=15, window_seconds=60)
    ok_ip_rl, _ = await check_rate_limit(f"widget:ip:{ip}", max_requests=30, window_seconds=60)
    if not ok_rl or not ok_ip_rl:
        raise HTTPException(status_code=429, detail="Demasiados mensajes. Intenta en un minuto.")

    attribution = {
        "utm_source": (req.utm_source or "").strip()[:120],
        "utm_medium": (req.utm_medium or "").strip()[:120],
        "utm_campaign": (req.utm_campaign or "").strip()[:160],
        "gclid": (req.gclid or "").strip()[:160],
    }
    decision = await process_incoming_message(
        user_phone=req.visitor_id.strip()[:40],
        customer_name=req.visitor_name.strip()[:60],
        text=req.text.strip()[:MAX_MESSAGE_CHARS],
        channel="web_widget",
        tenant_id_override=tid,
        attribution=attribution,
    )
    return {"reply_text": decision.reply_text, "escalated": decision.escalate_to_human}