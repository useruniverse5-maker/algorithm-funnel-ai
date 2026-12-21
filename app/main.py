import asyncio
from contextlib import asynccontextmanager
import hashlib
import hmac
import html
import json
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
    create_checkout_redirect,
    create_customer_portal_redirect,
    get_billing_overview,
    router as billing_router,
)
from app.channels import parse_meta_webhook
from app.config import (
    ALLOW_INSECURE_WEBHOOK,
    APP_BASE_URL,
    APP_SECRET,
    DEBUG_DOCS,
    FREE_TRIAL_DAYS,
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    IS_PRODUCTION,
    VERIFY_TOKEN,
)
from app.core.audit import log_audit_event
from app.core.deps import (
    COOKIE_NAME,
    PermissionDeniedError,
    get_client_ip as _get_client_ip,
    notice_box as _notice_box,
    require_current_tenant,
    require_permission,
    shell as _shell,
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
    get_plan_spec,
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
    revoke_invite,
    save_lead,
    save_message,
    set_user_active,
    set_user_role,
    toggle_agent_status,
    toggle_funnel,
    update_agent,
    update_company_logo,
    update_tenant_billing_and_region,
    update_tenant_email_branding,
    update_tenant_settings,
    update_user_password,
    update_user_profile,
)
from app.email_service import render_branded_email_html, send_commercial_email
from app.modules.inventory.router import router as inventory_router
from app.api.v1.router import router as api_v1_router
from app.core.realtime import inbox_hub
from app.modules.orders.router import router as orders_router
from app.processor import (
    close_http_client,
    init_http_client,
    process_incoming_message,
    send_outbound_message,
    set_ai_paused,
)
from app.redis_client import (
    clear_failed_logins,
    close_redis,
    consume_oauth_state,
    enqueue_job,
    init_redis,
    is_duplicate_message,
    is_login_blocked,
    record_failed_login,
    store_oauth_state,
)
from app.schemas import WidgetChatRequest
from app.security import (
    create_password_reset_token,
    create_session_token,
    validate_production_secrets,
    verify_password,
    verify_password_reset_token,
)
from app.shopify_service import verify_shopify_hmac
from app.ui import SAAS_CSS, THEME_INIT_SCRIPT, render_landing_page

MAX_MESSAGE_CHARS = 1500
INVITE_OAUTH_COOKIE = "saas_invite_tok"
LAST_INVITE_COOKIE = "saas_last_invite"

CHANNEL_BADGES = {
    "whatsapp": ("🟢 WhatsApp", "#065f46", "#a7f3d0"),
    "messenger": ("🔵 Messenger", "#1e3a8a", "#bfdbfe"),
    "instagram": ("🟣 Instagram", "#701a75", "#f5d0fe"),
    "web_widget": ("🌐 Web Chat", "#0f766e", "#99f6e4"),
    "email_agent": ("✉️ Agente Email", "#3730a3", "#c7d2fe"),
    "sms": ("📲 SMS Twilio", "#4c1d95", "#ddd6fe"),
    "meta_ads_copilot": ("📊 Copiloto Ads", "#92400e", "#fde68a"),
    "meta_lead_ads": ("🎯 Meta Lead Ads", "#831843", "#fbcfe8"),
    "google_ads": ("🔍 Google Ads", "#1e40af", "#bfdbfe"),
    "web_form": ("📝 Formulario Web", "#155e75", "#a5f3fc"),
    "shopify": ("🛍️ Shopify", "#064e3b", "#6ee7b7"),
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
    var activeChannel = "all";
    var activeKey = "";

    var CHANNEL_BADGES_JS = {
      whatsapp: ["🟢 WhatsApp", "#065f46", "#a7f3d0"],
      messenger: ["🔵 Messenger", "#1e3a8a", "#bfdbfe"],
      instagram: ["🟣 Instagram", "#701a75", "#f5d0fe"],
      web_widget: ["🌐 Web Chat", "#0f766e", "#99f6e4"],
      email_agent: ["✉️ Agente Email", "#3730a3", "#c7d2fe"],
      sms: ["📲 SMS Twilio", "#4c1d95", "#ddd6fe"],
      meta_ads_copilot: ["📊 Copiloto Ads", "#92400e", "#fde68a"],
      meta_lead_ads: ["🎯 Meta Lead Ads", "#831843", "#fbcfe8"],
      google_ads: ["🔍 Google Ads", "#1e40af", "#bfdbfe"],
      web_form: ["📝 Formulario Web", "#155e75", "#a5f3fc"],
      shopify: ["🛍️ Shopify", "#064e3b", "#6ee7b7"]
    };

    function esc(s) {
      return String(s == null ? "" : s)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
    }

    function convKey(ch, phone) {
      return String(ch || "") + "::" + String(phone || "");
    }

    function getRows() { return Array.prototype.slice.call(document.querySelectorAll(".conv-row")); }
    function getThreads() { return Array.prototype.slice.call(document.querySelectorAll(".thread-pane")); }
    function getCtxs() { return Array.prototype.slice.call(document.querySelectorAll(".ctx-pane")); }

    function selectChatByKey(key) {
      if (!key) return;
      activeKey = key;
      try { sessionStorage.setItem("inbox_active_key", key); } catch (e) {}
      getRows().forEach(function(r) { r.classList.toggle("active", r.getAttribute("data-key") === key); });
      getThreads().forEach(function(t) { t.classList.toggle("active", t.getAttribute("data-key") === key); });
      getCtxs().forEach(function(c) { c.classList.toggle("active", c.getAttribute("data-key") === key); });
      var activeMsgs = document.querySelector(".thread-pane.active .thread-msgs");
      if (activeMsgs) activeMsgs.scrollTop = activeMsgs.scrollHeight;
    }

    function bindRowEvents(root) {
      (root || document).querySelectorAll(".conv-row").forEach(function(r) {
        if (r.dataset.bound) return;
        r.dataset.bound = "1";
        r.addEventListener("click", function() { selectChatByKey(r.getAttribute("data-key")); });
      });
      (root || document).querySelectorAll("[data-focus-reply]").forEach(function(btn) {
        if (btn.dataset.bound) return;
        btn.dataset.bound = "1";
        btn.addEventListener("click", function() {
          var inp = document.querySelector(".thread-pane.active input[name='reply_text']");
          if (inp) inp.focus();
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
        selectChatByKey(firstVisibleKey);
      }
    }

    bindRowEvents(document);

    var urlParams = new URLSearchParams(window.location.search || "");
    var paramChat = urlParams.get("chat") || "";
    var paramPhone = urlParams.get("phone") || "";
    var savedKey = "";
    try { savedKey = sessionStorage.getItem("inbox_active_key") || ""; } catch (e) {}
    var initialRow = null;
    if (paramChat) {
      initialRow = document.querySelector('.conv-row[data-key="' + CSS.escape(paramChat) + '"]');
    }
    if (!initialRow && (paramChat || paramPhone)) {
      var targetPhone = paramPhone || (paramChat.split("::")[1] || "");
      if (targetPhone) {
        var allInitRows = getRows();
        for (var idxR = 0; idxR < allInitRows.length; idxR++) {
          if ((allInitRows[idxR].getAttribute("data-key") || "").endsWith("::" + targetPhone)) {
            initialRow = allInitRows[idxR];
            break;
          }
        }
      }
    }
    if (!initialRow && savedKey) {
      initialRow = document.querySelector('.conv-row[data-key="' + CSS.escape(savedKey) + '"]');
    }
    if (initialRow) {
      selectChatByKey(initialRow.getAttribute("data-key"));
    } else {
      var firstRow = document.querySelector(".conv-row.active") || document.querySelector(".conv-row");
      if (firstRow) selectChatByKey(firstRow.getAttribute("data-key"));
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
        wsBadge.textContent = "● En vivo";
        wsBadge.style.background = "rgba(16,185,129,0.16)";
        wsBadge.style.color = "#10b981";
      } else {
        wsBadge.textContent = "○ Sincronizando...";
        wsBadge.style.background = "rgba(245,158,11,0.16)";
        wsBadge.style.color = "#f59e0b";
      }
    }

    function renderBubblesHtml(msgs) {
      if (!msgs || !msgs.length) {
        return "<div style='color:var(--muted);font-size:13px;'>Sin mensajes todavía.</div>";
      }
      return msgs.map(function(m) {
        var sender = String(m.sender || "");
        var cls = sender.indexOf("👤") === 0 ? "in" : "out";
        return '<div class="bubble-wrap ' + cls + '">' +
          '<div class="bubble-meta">' + esc(sender) + ' · ' + esc(m.time || "") + '</div>' +
          '<div class="bubble">' + esc(m.content || "") + '</div></div>';
      }).join("");
    }

    function renderStatusControls(ch, phone, paused) {
      var badge = paused
        ? '<span class="badge" style="background:rgba(239,68,68,0.18);color:#f87171;">🔴 Escalado (IA Pausada)</span>'
        : '<span class="badge" style="background:rgba(16,185,129,0.18);color:#10b981;">🟢 IA Activa</span>';
      var btn = paused
        ? '<form method="post" action="/inbox/resume" style="display:inline;margin:0;">' +
          '<input type="hidden" name="channel" value="' + esc(ch) + '">' +
          '<input type="hidden" name="user_phone" value="' + esc(phone) + '">' +
          '<button type="submit" class="btn btn-primary" style="padding:6px 12px;font-size:12px;">▶ Reactivar IA</button></form>'
        : "";
      return badge + btn;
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
        elEsc.style.color = stats.escalated ? "#f87171" : "var(--accent)";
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
        var hBadge = l.handler_badge || "🤖 Atendido por IA";
        var hName = l.handler_name ? (" · " + l.handler_name) : "";
        var st = l.status || "Nuevo";
        var topLine = isGlobal
          ? ("<strong>" + esc(l.client_name) + "</strong><span class='lead-pill lead-pill-status'>" + esc(st) + "</span>")
          : ("<span style='color:var(--cyan);font-weight:700;'>" + esc(l.service_needed) + "</span><span class='lead-pill lead-pill-status'>" + esc(st) + "</span>");
        var subLine = isGlobal
          ? ("<div style='color:var(--cyan);font-size:11.5px;font-weight:600;'>" + esc(l.service_needed) + "</div><div style='color:var(--muted);font-size:11px;'>" + esc(l.channel) + " · " + esc(l.user_phone) + "</div>")
          : ("<div style='color:var(--muted);font-size:11.5px;margin-top:2px;'>" + esc(String(l.project_goal || "").slice(0, 90)) + "</div>");
        return '<button type="button" class="lead-card" data-lead-id="' + esc(l.id) + '" data-conv-key="' + esc(targetKey) + '" data-is-global="' + (isGlobal ? "1" : "0") + '">' +
          '<div class="lead-card-top">' + topLine + '</div>' +
          subLine +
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
        var badgeInfo = CHANNEL_BADGES_JS[ch] || [ch, "#334155", "#f8fafc"];
        var initial = (cname.slice(0, 1) || phone.slice(0, 1) || "U").toUpperCase();
        var searchBlob = (cname + " " + phone + " " + ch + " " + (lastMsg.content || "")).toLowerCase();

        // Update or create conversation row
        var row = listWrap.querySelector('.conv-row[data-key="' + CSS.escape(key) + '"]');
        var rowHtml =
          '<div class="avatar">' + esc(initial) + '</div>' +
          '<div class="conv-meta">' +
            '<div class="conv-top">' +
              '<strong style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + (paused ? "🔴 " : "🟢 ") + esc(cname) + '</strong>' +
              '<span style="font-size:11px;color:var(--muted);">' + esc(lastMsg.time || "") + '</span>' +
            '</div>' +
            '<div style="margin-top:2px;"><span class="badge" style="background:' + badgeInfo[1] + ';color:' + badgeInfo[2] + ';padding:2px 7px;font-size:10px;">' + esc(badgeInfo[0]) + '</span></div>' +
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

        // Update or create thread pane (preserving input draft)
        var pane = threadsCol.querySelector('.thread-pane[data-key="' + CSS.escape(key) + '"]');
        if (!pane) {
          pane = document.createElement("div");
          pane.className = "thread-pane" + (key === activeKey ? " active" : "");
          pane.setAttribute("data-key", key);
          pane.innerHTML =
            '<div class="thread-head">' +
              '<div style="display:flex;align-items:center;gap:10px;">' +
                '<div class="avatar">' + esc(initial) + '</div>' +
                '<div>' +
                  '<div class="thread-cname" style="font-weight:700;font-size:14.5px;">' + esc(cname) + '</div>' +
                  '<div style="font-size:12px;color:var(--muted);">' + esc(phone) + ' · ' + esc(badgeInfo[0]) + '</div>' +
                '</div>' +
              '</div>' +
              '<div class="thread-status-wrap" style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">' + renderStatusControls(ch, phone, paused) + '</div>' +
            '</div>' +
            '<div class="thread-msgs">' + renderBubblesHtml(msgs) + '</div>' +
            '<form method="post" action="/inbox/reply" class="composer">' +
              '<input type="hidden" name="channel" value="' + esc(ch) + '">' +
              '<input type="hidden" name="user_phone" value="' + esc(phone) + '">' +
              '<input class="input" name="reply_text" maxlength="1500" placeholder="Responder como ' + esc(agentName) + '..." required>' +
              '<button type="submit" class="btn btn-emerald">Enviar</button>' +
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

        // Update or create context pane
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
              '<div class="ctx-title">Perfil de Contacto</div>' +
              '<div style="font-weight:700;font-size:14px;">' + esc(cname) + '</div>' +
              '<div style="color:var(--muted);margin-top:2px;">' + esc(phone) + '</div>' +
              '<div style="margin-top:8px;"><span class="badge" style="background:' + badgeInfo[1] + ';color:' + badgeInfo[2] + ';">' + esc(badgeInfo[0]) + '</span></div>' +
              '<div style="margin-top:10px;"><button type="button" data-focus-reply="1" class="btn btn-ghost" style="width:100%;font-size:12px;">✍️ Tomar control humano</button></div>' +
            '</div>' +
            '<div class="ctx-box"><div class="ctx-title">CRM · Leads de este contacto</div><div class="ctx-contact-leads">' + contactLeads + '</div></div>' +
            '<div class="ctx-box"><div class="ctx-title">Últimos leads globales</div><div class="ctx-global-leads">' + recentGlobalHtml + '</div></div>';
          ctxCol.appendChild(ctx);
        } else {
          var cLeadsEl = ctx.querySelector(".ctx-contact-leads");
          if (cLeadsEl) cLeadsEl.innerHTML = contactLeads;
          var gLeadsEl = ctx.querySelector(".ctx-global-leads");
          if (gLeadsEl) gLeadsEl.innerHTML = recentGlobalHtml;
        }
      });

      bindRowEvents(document);
      if (!activeKey && convs.length) {
        selectChatByKey(convKey(convs[0].channel, convs[0].user_phone));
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

    function syncInbox() {
      if (syncInFlight) { syncQueued = true; return; }
      syncInFlight = true;
      fetch("/api/v1/inbox", { cache: "no-store", credentials: "same-origin" })
        .then(function(r) { return r.ok ? r.json() : null; })
        .then(function(data) { if (data) applyInboxData(data); })
        .catch(function() {})
        .finally(function() {
          syncInFlight = false;
          if (syncQueued) {
            syncQueued = false;
            scheduleSync(150);
          }
        });
    }

    function scheduleSync(delayMs) {
      if (syncTimer) clearTimeout(syncTimer);
      syncTimer = setTimeout(syncInbox, delayMs || 150);
    }

    // WebSocket en tiempo real con keepalive anti-timeout (Cloudflare Tunnel ~100s) + fallback polling
    var ws = null;
    var wsConnected = false;
    var pingTimer = null;
    var reconnectDelay = 1500;

    function connectWs() {
      if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
      var proto = window.location.protocol === "https:" ? "wss://" : "ws://";
      try {
        ws = new WebSocket(proto + window.location.host + "/ws/inbox");
      } catch (e) {
        setWsBadge(false);
        return;
      }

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

      ws.onclose = function() {
        wsConnected = false;
        setWsBadge(false);
        if (pingTimer) { clearInterval(pingTimer); pingTimer = null; }
        var wait = reconnectDelay;
        reconnectDelay = Math.min(reconnectDelay * 1.7, 15000);
        setTimeout(connectWs, wait);
      };

      ws.onerror = function() {
        try { ws.close(); } catch (e) {}
      };
    }

    connectWs();

    // Polling de respaldo cuando WS está desconectado (cada 4s) o red de seguridad (cada 20s)
    var tick = 0;
    setInterval(function() {
      if (document.hidden) return;
      tick++;
      if (!wsConnected || tick % 5 === 0) {
        syncInbox();
      }
    }, 4000);

    document.addEventListener("visibilitychange", function() {
      if (!document.hidden) {
        if (!wsConnected) connectWs();
        scheduleSync(100);
      }
    });

    // --- CRM Interactivo: Drawer de detalle de Lead, Estado, Notas y Control IA/Humano ---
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
      if (ev.key === "Escape") closeLeadDrawer();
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
        selectChatByKey(convKeyVal);
        targetRow.scrollIntoView({ behavior: "smooth", block: "nearest" });
        return true;
      }
      return false;
    }

    function renderLeadDrawer(payload) {
      var l = payload.lead || {};
      var team = payload.team || [];
      var statuses = payload.statuses || ["Nuevo", "Calificado", "En Seguimiento", "Propuesta Enviada", "Ganado", "Perdido"];
      var badgeInfo = CHANNEL_BADGES_JS[l.channel] || [l.channel || "canal", "#334155", "#f8fafc"];
      var hMode = l.handler_mode || "ai";
      var hClass = hMode === "human" ? "lead-pill-human" : (hMode === "escalated" ? "lead-pill-escalated" : "lead-pill-ai");
      var hTitle = l.handler_badge || "🤖 Atendido por IA";
      var hDetail = l.handler_name || "";
      var convCh = l.conv_channel || l.channel || "whatsapp";
      var convPhone = l.conv_user_phone || l.user_phone || "";
      var targetKey = convKey(convCh, convPhone);

      if (drawerTitle) drawerTitle.textContent = l.client_name || "Detalle de Lead";
      if (drawerSub) drawerSub.textContent = (l.user_phone || "") + " · Creado: " + (l.created_at || "—");

      var funnelHtml = "<div style='font-size:12.5px;color:var(--muted);'>No inscrito en ningún Embudo de Venta IA.</div>";
      if (l.funnel) {
        var f = l.funnel;
        var fColors = {
          active: ["rgba(16,185,129,0.16)", "#10b981", "🟢 Activo"],
          paused: ["rgba(245,158,11,0.16)", "#f59e0b", "⏸️ Pausado"],
          completed: ["rgba(99,102,241,0.18)", "#a5b4fc", "✅ Completado"]
        };
        var fc = fColors[f.status] || ["rgba(148,163,184,0.16)", "#cbd5e1", f.status];
        funnelHtml =
          '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">' +
            '<strong style="font-size:13px;">🚀 ' + esc(f.funnel_name) + '</strong>' +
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

      var toggleBtnLabel = l.ai_paused ? "▶ Devolver a IA" : "✍️ Tomar control humano";
      var toggleBtnCls = l.ai_paused ? "btn btn-primary" : "btn btn-ghost";
      var toggleAction = l.ai_paused ? "resume" : "takeover";

      drawerBody.innerHTML =
        '<div class="crm-sec">' +
          '<div class="crm-sec-lbl">Atención en tiempo real</div>' +
          '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">' +
            '<span class="lead-pill ' + hClass + '" style="font-size:12px;padding:5px 11px;">' + esc(hTitle) + '</span>' +
            '<span class="badge" style="background:' + badgeInfo[1] + ';color:' + badgeInfo[2] + ';">' + esc(badgeInfo[0]) + '</span>' +
          '</div>' +
          '<div style="font-size:13px;margin-top:8px;color:var(--text);">Responsable actual: <strong>' + esc(hDetail || "Sin asignar") + '</strong></div>' +
          '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;">' +
            '<button type="button" id="crmGoConvBtn" class="btn btn-emerald" style="flex:1;font-size:12px;">💬 Ir a la conversación</button>' +
            '<button type="button" id="crmToggleAiBtn" data-action="' + toggleAction + '" class="' + toggleBtnCls + '" style="flex:1;font-size:12px;">' + toggleBtnLabel + '</button>' +
          '</div>' +
        '</div>' +
        '<div class="crm-sec">' +
          '<div class="crm-sec-lbl">Detalle comercial del Lead</div>' +
          '<div style="font-size:12.5px;display:grid;gap:6px;">' +
            '<div><span style="color:var(--muted);">Servicio de interés:</span> <strong style="color:var(--cyan);">' + esc(l.service_needed || "—") + '</strong></div>' +
            '<div><span style="color:var(--muted);">Resumen / Objetivo:</span><div style="margin-top:3px;color:var(--text);">' + esc(l.project_goal || "Sin resumen.") + '</div></div>' +
            '<div><span style="color:var(--muted);">Contacto:</span> ' + esc(l.user_phone || "—") + ' · <span style="color:var(--muted);">Fecha:</span> ' + esc(l.created_at || "—") + '</div>' +
          '</div>' +
        '</div>' +
        '<div class="crm-sec">' +
          '<div class="crm-sec-lbl">Embudo de Venta IA</div>' +
          funnelHtml +
        '</div>' +
        '<form id="crmLeadForm" class="crm-sec" style="display:flex;flex-direction:column;gap:10px;">' +
          '<div class="crm-sec-lbl">Gestión CRM</div>' +
          '<div><label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Estado del Lead</label>' +
            '<select id="crmLeadStatus" class="select">' + statusOpts + '</select></div>' +
          '<div><label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Asignar a miembro del equipo</label>' +
            '<select id="crmLeadAssignee" class="select">' + teamOpts + '</select></div>' +
          '<div><label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Notas internas</label>' +
            '<textarea id="crmLeadNotes" class="textarea" rows="3" maxlength="2000" placeholder="Acuerdos, presupuesto, seguimiento...">' + esc(l.notes || "") + '</textarea></div>' +
          '<div id="crmSaveFeedback" style="font-size:12px;min-height:18px;"></div>' +
          '<button type="submit" class="btn btn-primary" style="width:100%;">💾 Guardar ficha CRM</button>' +
        '</form>';

      var goBtn = document.getElementById("crmGoConvBtn");
      if (goBtn) {
        goBtn.addEventListener("click", function() {
          var found = jumpToConversation(targetKey);
          closeLeadDrawer();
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
              if (fb) { fb.style.color = "#10b981"; fb.textContent = "✅ Ficha CRM guardada correctamente."; }
              scheduleSync(100);
            })
            .catch(function() {
              if (fb) { fb.style.color = "#f87171"; fb.textContent = "⚠️ No se pudo guardar la ficha."; }
            });
        });
      }
    }

    function loadLeadDetail(leadId, openNow) {
      currentLeadId = leadId;
      if (openNow && drawerBackdrop) {
        drawerBackdrop.classList.add("open");
        if (drawerBody) drawerBody.innerHTML = "<div style='color:var(--muted);font-size:13px;padding:12px;'>Cargando ficha del lead...</div>";
      }
      fetch("/api/v1/leads/" + encodeURIComponent(leadId), { cache: "no-store", credentials: "same-origin" })
        .then(function(r) { return r.ok ? r.json() : Promise.reject(); })
        .then(function(payload) { renderLeadDrawer(payload); })
        .catch(function() {
          if (drawerBody) drawerBody.innerHTML = "<div style='color:#f87171;font-size:13px;'>No se pudo cargar el detalle de este lead.</div>";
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
    title="Algorithm Operations AI — Commercial ERP & Omnichannel CRM",
    version="12.1.0",
    docs_url="/docs" if DEBUG_DOCS else None,
    redoc_url=None,
    openapi_url="/openapi.json" if DEBUG_DOCS else None,
    lifespan=lifespan,
)

app.include_router(billing_router)
app.include_router(inventory_router)
app.include_router(orders_router)
app.include_router(api_v1_router)


@app.exception_handler(PermissionDeniedError)
async def permission_denied_handler(request: Request, exc: PermissionDeniedError):
    if request.method != "GET":
        return Response(content="No tienes permisos suficientes para esta acción.", status_code=403)
    body = """
    <div class="card" style="max-width:560px;margin:40px auto;text-align:center;padding:38px 28px;">
      <div style="font-size:40px;margin-bottom:10px;">🔒</div>
      <h2 style="margin:0 0 8px;">Acceso restringido por tu rol</h2>
      <p style="color:var(--muted);font-size:14px;margin:0 0 20px;">
        Esta sección está reservada para un nivel de privilegio superior (Dueño o Administrador).
      </p>
      <a href="/inbox" class="btn btn-primary">Volver a Inbox & CRM</a>
    </div>
    """
    return HTMLResponse(content=_shell(exc.tenant, "inbox", "Acceso Restringido", body), status_code=403)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    if request.url.path in {"/widget.js", "/api/widget/chat"}:
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        return response

    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; connect-src 'self' ws: wss:; img-src 'self' https: data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline'; "
        "form-action 'self' https://checkout.stripe.com https://billing.stripe.com; "
        "frame-ancestors 'none';"
    )
    if IS_PRODUCTION:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


def _base_url(request: Request) -> str:
    return APP_BASE_URL if IS_PRODUCTION else str(request.base_url).rstrip("/")


def verify_meta_signature(raw_body: bytes, signature_header: str | None) -> bool:
    if not APP_SECRET:
        return (not IS_PRODUCTION) and ALLOW_INSECURE_WEBHOOK
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(APP_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature_header.split("=", 1)[1], expected)


def _set_auth_cookie(response: RedirectResponse, token: str) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        secure=IS_PRODUCTION,
        samesite="lax",
        max_age=604_800,
    )


# --- Public Landing, Health & Legal ---
@app.get("/", response_class=HTMLResponse)
async def home_landing():
    return render_landing_page()


@app.get("/health")
async def health_check():
    return {"status": "ok", "version": "12.1.0-hardened-ops"}


@app.get("/privacidad", response_class=HTMLResponse)
async def privacy_policy_page():
    return f"""
    <!DOCTYPE html><html lang="es"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Política de Privacidad — Algorithm Operations AI</title>{THEME_INIT_SCRIPT}{SAAS_CSS}</head>
    <body style="max-width:780px;margin:48px auto;padding:0 24px;">
      <div class="card" style="padding:34px;">
        <a href="/" style="font-size:12px;color:var(--muted);text-decoration:none;">← Volver al inicio</a>
        <h1 style="margin:14px 0 12px;">Política de Privacidad — Algorithm Soluciones</h1>
        <p style="color:var(--muted);">Tratamos los datos de autenticación y las integraciones conectadas por cada empresa exclusivamente para operar el servicio de CRM, inventario, órdenes y automatización comercial. Las credenciales se almacenan cifradas con AES-256. Contacto: privacidad@algorithmsoluciones.com.</p>
      </div>
    </body></html>
    """


@app.get("/terminos", response_class=HTMLResponse)
async def terms_of_service_page():
    return f"""
    <!DOCTYPE html><html lang="es"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Condiciones del Servicio — Algorithm Operations AI</title>{THEME_INIT_SCRIPT}{SAAS_CSS}</head>
    <body style="max-width:780px;margin:48px auto;padding:0 24px;">
      <div class="card" style="padding:34px;">
        <a href="/" style="font-size:12px;color:var(--muted);text-decoration:none;">← Volver al inicio</a>
        <h1 style="margin:14px 0 12px;">Condiciones del Servicio — Algorithm Operations AI</h1>
        <p style="color:var(--muted);">Plataforma destinada a empresas para gestión de leads, pedidos, inventario y comunicaciones autorizadas. Cada empresa titular es responsable del cumplimiento normativo aplicable a sus contactos. Contacto: soporte@algorithmsoluciones.com.</p>
      </div>
    </body></html>
    """


# --- Authentication: Local, Strong Passwords, Google OAuth 2.0 & Invites ---
@app.get("/login", response_class=HTMLResponse)
async def login_page(error: str = Query(""), info: str = Query("")):
    return f"""
    <!DOCTYPE html><html lang="es">
    <head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Iniciar Sesión — Algorithm Operations AI</title>{THEME_INIT_SCRIPT}{SAAS_CSS}</head>
    <body style="display:flex;justify-content:center;align-items:center;min-height:100vh;padding:20px;">
      <div class="card" style="width:100%;max-width:440px;padding:34px;">
        <a href="/" style="font-size:12px;color:var(--muted);text-decoration:none;">← Volver al inicio</a>
        <h2 style="margin:12px 0 6px;">⚡ Bienvenido de nuevo</h2>
        <p style="color:var(--muted);font-size:13px;margin:0 0 18px;">Accede como Dueño, Administrador o Agente con tu correo o cuenta de Google asignada.</p>
        {_notice_box(error, "err")}{_notice_box(info, "ok")}

        <a href="/auth/google" class="btn btn-ghost" style="width:100%;margin-bottom:16px;background:#fff;color:#0f172a;border-color:#cbd5e1;font-weight:700;">
          {GOOGLE_SVG}<span>Continuar con Google</span>
        </a>

        <div style="display:flex;align-items:center;gap:10px;margin-bottom:16px;color:var(--muted);font-size:12px;">
          <span style="flex:1;height:1px;background:var(--border);"></span><span>o ingresa con tu correo</span><span style="flex:1;height:1px;background:var(--border);"></span>
        </div>

        <form method="post" action="/login" style="display:flex;flex-direction:column;gap:12px;">
          <input class="input" type="email" name="email" placeholder="Correo electrónico" required>
          <input class="input" type="password" name="password" placeholder="Contraseña" required>
          <div style="text-align:right;">
            <a href="/forgot-password" style="font-size:12px;color:var(--cyan);text-decoration:none;">¿Olvidaste tu contraseña?</a>
          </div>
          <button type="submit" class="btn btn-primary" style="width:100%;">Iniciar Sesión</button>
        </form>
        <p style="margin-top:20px;font-size:13px;color:var(--muted);text-align:center;">
          ¿Aún no tienes cuenta? <a href="/signup" style="color:var(--cyan);font-weight:600;">Registra tu empresa</a>
        </p>
      </div>
    </body></html>
    """


@app.post("/login")
async def login_submit(request: Request, email: str = Form(...), password: str = Form(...)):
    verify_same_origin(request)
    client_ip = _get_client_ip(request)
    clean_email = email.strip().lower()
    brute_key = f"{client_ip}:{clean_email}"
    if await is_login_blocked(client_ip) or await is_login_blocked(brute_key):
        return RedirectResponse(url="/login?error=Demasiados+intentos.+Espera+15+minutos+por+seguridad", status_code=303)

    user = await get_user_by_email(clean_email)
    if not user or not verify_password(password, user["password_hash"]):
        await record_failed_login(client_ip)
        await record_failed_login(brute_key)
        return RedirectResponse(url="/login?error=Correo+o+contraseña+incorrectos", status_code=303)

    if not user.get("is_active", True):
        return RedirectResponse(
            url="/login?error=Tu+cuenta+fue+desactivada+por+la+empresa", status_code=303
        )

    await clear_failed_logins(client_ip)
    await clear_failed_logins(brute_key)
    token = _make_session_token(
        user["id"], user["tenant_id"], user["email"], int(user.get("session_version", 1))
    )
    resp = RedirectResponse(url="/inbox", status_code=303)
    _set_auth_cookie(resp, token)
    return resp


@app.get("/signup", response_class=HTMLResponse)
async def signup_page(error: str = Query(""), plan: str = Query(""), billing: str = Query("")):
    plan_key = plan.strip().lower()
    billing_txt = " · Anual (-16 %)" if billing.strip().lower() == "annual" else ""
    plan_suffix = " · Sin cobro hoy" if FREE_TRIAL_DAYS > 0 else " · Activación inmediata"
    default_badge_txt = (
        f"Prueba gratuita de {FREE_TRIAL_DAYS} días · Sin tarjeta"
        if FREE_TRIAL_DAYS > 0
        else "Activación inmediata · Planes flexibles sin permanencia"
    )
    plan_badge = (
        f"<div class='badge' style='background:rgba(99,102,241,0.18);color:#818cf8;border:1px solid rgba(99,102,241,0.35);margin-bottom:14px;'>"
        f"Plan seleccionado: {html.escape(PLAN_LABELS[plan_key])}{html.escape(billing_txt)}{plan_suffix}</div>"
        if plan_key in PLAN_LABELS
        else f"<div class='badge' style='background:rgba(16,185,129,0.14);color:#10b981;border:1px solid rgba(16,185,129,0.3);margin-bottom:14px;'>{default_badge_txt}</div>"
    )
    return f"""
    <!DOCTYPE html><html lang="es">
    <head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Crear Cuenta — Algorithm Operations AI</title>{THEME_INIT_SCRIPT}{SAAS_CSS}</head>
    <body style="display:flex;justify-content:center;align-items:center;min-height:100vh;padding:20px;">
      <div class="card" style="width:100%;max-width:450px;padding:34px;">
        <a href="/" style="font-size:12px;color:var(--muted);text-decoration:none;">← Volver al inicio</a>
        <h2 style="margin:12px 0 6px;">🚀 Crea tu Cuenta Empresarial</h2>
        <p style="color:var(--muted);font-size:13px;margin:0 0 14px;">Quedarás registrado como Dueño principal y podrás invitar administradores y agentes.</p>
        {plan_badge}{_notice_box(error, "err")}

        <a href="/auth/google" class="btn btn-ghost" style="width:100%;margin-bottom:16px;background:#fff;color:#0f172a;border-color:#cbd5e1;font-weight:700;">
          {GOOGLE_SVG}<span>Registrarse con Google</span>
        </a>

        <div style="display:flex;align-items:center;gap:10px;margin-bottom:16px;color:var(--muted);font-size:12px;">
          <span style="flex:1;height:1px;background:var(--border);"></span><span>o crea tu cuenta con correo</span><span style="flex:1;height:1px;background:var(--border);"></span>
        </div>

        <form method="post" action="/signup" style="display:flex;flex-direction:column;gap:12px;">
          <input class="input" type="text" name="company_name" placeholder="Nombre de tu empresa o tienda" required maxlength="80">
          <input class="input" type="text" name="full_name" placeholder="Tu nombre completo (Dueño)" required maxlength="80">
          <input class="input" type="text" name="website" placeholder="Sitio web o tienda Shopify (opcional)" maxlength="120">
          <input class="input" type="email" name="email" placeholder="Correo electrónico corporativo" required>
          <input class="input" type="password" name="password" data-pw-check="signupPwRules" placeholder="Contraseña segura" required minlength="8">
          {password_checklist_html("signupPwRules")}
          <button type="submit" class="btn btn-emerald" style="width:100%;">Crear Cuenta Empresarial</button>
        </form>
        <p style="margin-top:20px;font-size:13px;color:var(--muted);text-align:center;">
          ¿Ya tienes cuenta? <a href="/login" style="color:var(--cyan);font-weight:600;">Inicia sesión</a>
        </p>
      </div>
      {PASSWORD_CHECKLIST_JS}
    </body></html>
    """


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
        plan_tier="trial",
        full_name=full_name,
    )
    token = _make_session_token(user_id, tenant_id, email.strip().lower(), 1)
    saved_msg = (
        f"Cuenta+creada+en+prueba+gratuita+de+{FREE_TRIAL_DAYS}+días"
        if FREE_TRIAL_DAYS > 0
        else "Cuenta+empresarial+creada+correctamente"
    )
    resp = RedirectResponse(
        url=f"/funnels?saved={saved_msg}", status_code=303
    )
    _set_auth_cookie(resp, token)
    return resp


@app.get("/auth/google")
async def google_oauth_start(request: Request, invite: str = Query("")):
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        return RedirectResponse(
            url="/login?error=El+acceso+con+Google+aún+no+está+habilitado+en+este+servidor",
            status_code=303,
        )
    if invite and not await get_valid_invite_by_token(invite):
        return RedirectResponse(url="/login?error=La+invitación+caducó+o+no+es+válida", status_code=303)

    state = secrets.token_urlsafe(24)
    await store_oauth_state(state)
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
            httponly=True,
            secure=IS_PRODUCTION,
            samesite="lax",
            max_age=600,
        )
    else:
        resp.delete_cookie(INVITE_OAUTH_COOKIE)
    return resp


@app.get("/auth/google/callback")
async def google_oauth_callback(
    request: Request, code: str = Query(""), state: str = Query(""), error: str = Query("")
):
    invite_tok = request.cookies.get(INVITE_OAUTH_COOKIE, "")
    if error or not code or not await consume_oauth_state(state):
        resp = RedirectResponse(
            url="/login?error=Autenticación+con+Google+cancelada+o+inválida", status_code=303
        )
        resp.delete_cookie(INVITE_OAUTH_COOKIE)
        return resp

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
            resp.delete_cookie(INVITE_OAUTH_COOKIE)
            return resp
        access_token = tok_res.json().get("access_token", "")
        info_res = await client.get(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if info_res.status_code >= 400:
            resp = RedirectResponse(url="/login?error=No+se+pudo+obtener+el+perfil+de+Google", status_code=303)
            resp.delete_cookie(INVITE_OAUTH_COOKIE)
            return resp
        profile = info_res.json()

    email = (profile.get("email") or "").strip().lower()
    if not email or not profile.get("email_verified"):
        resp = RedirectResponse(url="/login?error=Correo+de+Google+no+verificado", status_code=303)
        resp.delete_cookie(INVITE_OAUTH_COOKIE)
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
            resp.delete_cookie(INVITE_OAUTH_COOKIE)
            return resp
        existing = await get_user_by_email(email)
        if existing:
            if existing["tenant_id"] != inv["tenant_id"]:
                resp = RedirectResponse(url="/login?error=Ese+correo+ya+pertenece+a+otra+empresa", status_code=303)
                resp.delete_cookie(INVITE_OAUTH_COOKIE)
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
                resp.delete_cookie(INVITE_OAUTH_COOKIE)
                return resp
            tenant_id, user_id, _ = accepted
            sv = 1
        session_tok = _make_session_token(user_id, tenant_id, email, sv)
        resp = RedirectResponse(url="/inbox", status_code=303)
        resp.delete_cookie(INVITE_OAUTH_COOKIE)
        _set_auth_cookie(resp, session_tok)
        return resp

    user = await get_user_by_email(email)
    if user:
        if not user.get("is_active", True):
            return RedirectResponse(url="/login?error=Tu+cuenta+fue+desactivada+por+la+empresa", status_code=303)
        if not user.get("full_name") or not user.get("avatar_url"):
            await update_user_profile(
                user["id"],
                user.get("full_name") or google_name or email.split("@")[0].title(),
                user.get("avatar_url") or google_pic,
            )
        tenant_id, user_id, sv = user["tenant_id"], user["id"], int(user.get("session_version", 1))
    else:
        company_guess = (google_name or email.split("@")[0]).title() + " Workspace"
        tenant_id, user_id = await register_tenant_and_owner(
            company_name=company_guess,
            email=email,
            password=secrets.token_urlsafe(32),
            auth_provider="google",
            plan_tier="trial",
            full_name=google_name,
            avatar_url=google_pic,
        )
        sv = 1

    session_tok = _make_session_token(user_id, tenant_id, email, sv)
    resp = RedirectResponse(url="/inbox", status_code=303)
    _set_auth_cookie(resp, session_tok)
    return resp


# --- Employee Invite Onboarding (/invite) ---
@app.get("/invite", response_class=HTMLResponse)
async def invite_page(token: str = Query(""), error: str = Query("")):
    inv = await get_valid_invite_by_token(token)
    if not inv:
        return f"""
        <!DOCTYPE html><html lang="es"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Invitación inválida</title>{THEME_INIT_SCRIPT}{SAAS_CSS}</head>
        <body style="display:flex;justify-content:center;align-items:center;min-height:100vh;padding:20px;">
          <div class="card" style="max-width:440px;width:100%;text-align:center;padding:34px;">
            <h2 style="margin-top:0;">Enlace expirado o inválido</h2>
            <p style="color:var(--muted);font-size:13.5px;">Pide a tu empresa una nueva invitación desde <strong>Equipo y Accesos</strong>.</p>
            <a href="/login" class="btn btn-primary">Ir a Iniciar Sesión</a>
          </div>
        </body></html>
        """

    role_label = ROLE_LABELS.get(normalize_role(inv["role"]), "Agente")
    safe_logo = safe_avatar_src(inv.get("company_logo_url", ""))
    logo_block = (
        f'<img class="avatar-img lg" style="margin:0 auto 12px;display:block;" src="{html.escape(safe_logo, quote=True)}" alt="Logo">'
        if safe_logo
        else ""
    )
    return f"""
    <!DOCTYPE html><html lang="es"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Activar perfil — {html.escape(inv['company_name'])}</title>{THEME_INIT_SCRIPT}{SAAS_CSS}</head>
    <body style="display:flex;justify-content:center;align-items:center;min-height:100vh;padding:20px;">
      <div class="card" style="width:100%;max-width:460px;padding:34px;">
        {logo_block}
        <h2 style="margin:0 0 6px;text-align:center;">Únete a {html.escape(inv['company_name'])}</h2>
        <p style="color:var(--muted);font-size:13px;text-align:center;margin:0 0 18px;">
          Correo asignado: <strong>{html.escape(inv['email'])}</strong> · Rol: <strong>{html.escape(role_label)}</strong>
        </p>
        {_notice_box(error, "err")}

        <a href="/auth/google?invite={quote(token)}" class="btn btn-ghost" style="width:100%;margin-bottom:16px;background:#fff;color:#0f172a;border-color:#cbd5e1;font-weight:700;">
          {GOOGLE_SVG}<span>Activar perfil con mi cuenta de Google</span>
        </a>

        <div style="display:flex;align-items:center;gap:10px;margin-bottom:16px;color:var(--muted);font-size:12px;">
          <span style="flex:1;height:1px;background:var(--border);"></span><span>o define tu contraseña</span><span style="flex:1;height:1px;background:var(--border);"></span>
        </div>

        <form method="post" action="/invite" style="display:flex;flex-direction:column;gap:12px;">
          <input type="hidden" name="token" value="{html.escape(token)}">
          <input class="input" type="text" name="full_name" value="{html.escape(inv['full_name'])}" placeholder="Tu nombre completo" required maxlength="80">
          <input class="input" type="password" name="password" data-pw-check="invPwRules" placeholder="Crea una contraseña segura" required minlength="8">
          {password_checklist_html("invPwRules")}
          <button type="submit" class="btn btn-emerald" style="width:100%;">Activar Mi Perfil</button>
        </form>
      </div>
      {PASSWORD_CHECKLIST_JS}
    </body></html>
    """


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
    session_tok = _make_session_token(user_id, tenant_id, email, 1)
    resp = RedirectResponse(url="/inbox", status_code=303)
    _set_auth_cookie(resp, session_tok)
    return resp


@app.get("/forgot-password", response_class=HTMLResponse)
async def forgot_password_page(sent: str = Query("")):
    msg_box = (
        _notice_box("Si el correo existe, enviamos un enlace seguro para restablecer tu contraseña (válido 30 min).", "ok")
        if sent
        else ""
    )
    return f"""
    <!DOCTYPE html><html lang="es">
    <head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Recuperar Contraseña</title>{THEME_INIT_SCRIPT}{SAAS_CSS}</head>
    <body style="display:flex;justify-content:center;align-items:center;min-height:100vh;padding:20px;">
      <div class="card" style="width:100%;max-width:420px;padding:32px;">
        <a href="/login" style="font-size:12px;color:var(--muted);text-decoration:none;">← Volver a Iniciar Sesión</a>
        <h2 style="margin:12px 0 6px;">🔑 Recuperar Contraseña</h2>
        <p style="color:var(--muted);font-size:13px;margin-top:0;">Te enviaremos un enlace cifrado de un solo uso.</p>
        {msg_box}
        <form method="post" action="/forgot-password" style="display:flex;flex-direction:column;gap:12px;">
          <input class="input" type="email" name="email" placeholder="Correo electrónico registrado" required>
          <button type="submit" class="btn btn-primary" style="width:100%;">Enviar Enlace de Recuperación</button>
        </form>
      </div>
    </body></html>
    """


@app.post("/forgot-password")
async def forgot_password_submit(request: Request, email: str = Form(...)):
    verify_same_origin(request)
    user = await get_user_by_email(email)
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
    return f"""
    <!DOCTYPE html><html lang="es">
    <head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Nueva Contraseña</title>{THEME_INIT_SCRIPT}{SAAS_CSS}</head>
    <body style="display:flex;justify-content:center;align-items:center;min-height:100vh;padding:20px;">
      <div class="card" style="width:100%;max-width:430px;padding:32px;">
        <h2 style="margin-top:0;">🛡️ Define tu Nueva Contraseña</h2>
        {_notice_box(error, "err")}
        <form method="post" action="/reset-password" style="display:flex;flex-direction:column;gap:12px;">
          <input type="hidden" name="token" value="{html.escape(token)}">
          <input class="input" type="password" name="new_password" data-pw-check="rstPwRules" placeholder="Nueva contraseña segura" required minlength="8">
          {password_checklist_html("rstPwRules")}
          <button type="submit" class="btn btn-emerald" style="width:100%;">Guardar Nueva Contraseña</button>
        </form>
      </div>
      {PASSWORD_CHECKLIST_JS}
    </body></html>
    """


@app.post("/reset-password")
async def reset_password_submit(
    request: Request, token: str = Form(...), new_password: str = Form(...)
):
    verify_same_origin(request)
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


@app.post("/logout")
async def logout(request: Request):
    verify_same_origin(request)
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie(COOKIE_NAME)
    return resp


# --- Account / Profile (Todos los roles; Logo solo Dueño) ---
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
            f'<img id="compLogoPrev" class="avatar-img lg" style="border-radius:14px;" src="{html.escape(safe_lg, quote=True)}" alt="Logo">'
            if safe_lg
            else f'<div id="compLogoPrev" class="avatar lg" style="border-radius:14px;">{html.escape((tenant["company_name"][:2] or "AF").upper())}</div>'
        )
        logo_card = f"""
        <div class="card">
          <h3 style="margin-top:0;">🏢 Logotipo de la Empresa (Solo Dueño)</h3>
          <form method="post" action="/account/company-logo" enctype="multipart/form-data" style="display:flex;gap:18px;align-items:center;flex-wrap:wrap;">
            {logo_prev}
            <div style="flex:1;min-width:240px;display:flex;flex-direction:column;gap:10px;">
              <input type="hidden" name="logo_data" id="logoDataInput">
              <input class="input" type="file" name="logo_file" accept="image/png,image/jpeg,image/webp,image/gif" data-img-resize="logoDataInput" data-img-preview="compLogoPrev">
              <input class="input" type="text" name="logo_url" value="{html.escape(safe_lg if safe_lg.startswith('https://') else '')}" placeholder="O pega una URL HTTPS de tu logotipo">
              <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Guardar Logotipo</button>
            </div>
          </form>
        </div>
        """

    pw_card = (
        f"""
        <div class="card">
          <h3 style="margin-top:0;">🔑 Cambiar Contraseña</h3>
          <form method="post" action="/account/password" style="display:flex;flex-direction:column;gap:10px;max-width:440px;">
            <input class="input" type="password" name="current_password" placeholder="Contraseña actual" required>
            <input class="input" type="password" name="new_password" data-pw-check="accPwRules" placeholder="Nueva contraseña segura" required minlength="8">
            {password_checklist_html("accPwRules")}
            <button type="submit" class="btn btn-emerald" style="align-self:flex-start;">Actualizar Contraseña</button>
          </form>
        </div>
        """
        if tenant.get("auth_provider") != "google"
        else """
        <div class="card">
          <h3 style="margin-top:0;">🔑 Acceso con Google</h3>
          <p style="color:var(--muted);font-size:13.5px;margin:0;">Tu perfil está vinculado a Google Sign-In.</p>
        </div>
        """
    )

    body = f"""
    <h1 style="margin:0 0 8px;font-size:24px;">👤 Mi Perfil</h1>
    <p style="color:var(--muted);font-size:14px;margin-top:0;margin-bottom:20px;">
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
          <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Guardar Perfil</button>
        </div>
      </form>
    </div>

    {logo_card}
    {pw_card}

    <div class="card">
      <h3 style="margin-top:0;">🛡️ Seguridad de Sesiones</h3>
      <p style="color:var(--muted);font-size:13px;margin-top:0;">
        Si iniciaste sesión en otra computadora o cambiaste de equipo, cierra todas las sesiones abiertas de inmediato.
      </p>
      <form method="post" action="/account/logout-all" style="margin:0;">
        <button type="submit" class="btn btn-danger">🔒 Cerrar sesión en todos los dispositivos</button>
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
    fresh_tok = _make_session_token(user["id"], user["tenant_id"], user["email"], new_sv)
    resp = RedirectResponse(url="/account?saved=Contraseña+actualizada+y+sesiones+anteriores+cerradas", status_code=303)
    _set_auth_cookie(resp, fresh_tok)
    return resp


@app.post("/account/logout-all")
async def account_logout_all(
    request: Request, tenant: dict = Depends(require_current_tenant)
):
    verify_same_origin(request)
    await bump_user_session_version(tenant["user_id"])
    resp = RedirectResponse(
        url="/login?info=Se+cerraron+todas+tus+sesiones+activas+en+todos+los+dispositivos",
        status_code=303,
    )
    resp.delete_cookie(COOKIE_NAME)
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
        <div class="card" style="border-color:var(--cyan);background:rgba(56,189,248,0.08);">
          <div style="font-size:13px;font-weight:700;margin-bottom:6px;">🔗 Enlace de invitación generado (válido 7 días)</div>
          <input class="input" value="{html.escape(last_invite_link, quote=True)}" readonly onclick="this.select();" style="font-family:monospace;font-size:12px;">
        </div>
        """

    role_badges_map = {
        "owner": '<span class="badge" style="background:rgba(245,158,11,0.18);color:#f59e0b;">👑 Dueño</span>',
        "admin": '<span class="badge" style="background:rgba(139,92,246,0.18);color:#a78bfa;">🛡️ Admin</span>',
        "agent": '<span class="badge" style="background:rgba(56,189,248,0.16);color:var(--cyan);">🎧 Agente</span>',
    }

    rows_html = ""
    for m in members:
        m_role = normalize_role(m["role"])
        is_self = m["id"] == tenant["user_id"]
        status_pill = (
            '<span class="badge" style="background:rgba(16,185,129,0.16);color:#10b981;">Activo</span>'
            if m["is_active"]
            else '<span class="badge" style="background:rgba(239,68,68,0.16);color:#f87171;">Desactivado</span>'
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
        f'<div class="card"><h3 style="margin-top:0;">⏳ Invitaciones pendientes</h3>'
        f'<div class="table-wrap"><table class="clean"><thead><tr><th>Empleado</th><th>Rol</th><th>Vigencia</th><th>Acción</th></tr></thead><tbody>{inv_rows}</tbody></table></div></div>'
        if inv_rows
        else ""
    )

    body = f"""
    <h1 style="margin:0 0 8px;font-size:24px;">👥 Equipo y Jerarquía de Accesos</h1>
    <p style="color:var(--muted);font-size:14px;margin-top:0;margin-bottom:18px;">
      <strong>Dueño</strong> controla pagos SaaS, API Keys y administradores. <strong>Admin Empleado</strong> opera el negocio, stock, agentes y CSV contador. <strong>Agente</strong> atiende Inbox, registra órdenes y hace conteos ciegos.
    </p>
    {_notice_box(saved, "ok")}{_notice_box(error, "err")}
    {invite_banner}

    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-lbl">Dueños Activos</div><div class="kpi-val" style="color:#f59e0b;">{owners_count}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Admins Empleados</div><div class="kpi-val" style="color:#a78bfa;">{admins_count}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Agentes Activos</div><div class="kpi-val" style="color:var(--cyan);">{agents_count}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Invitaciones Pendientes</div><div class="kpi-val" style="color:var(--accent);">{len(invites)}</div></div>
    </div>

    <div class="card">
      <h3 style="margin-top:0;">➕ Invitar o crear empleado</h3>
      <form method="post" action="/team/create" style="display:flex;flex-direction:column;gap:12px;">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="full_name" placeholder="Nombre del empleado" required maxlength="80" style="flex:1;min-width:190px;">
          <input class="input" type="email" name="email" placeholder="Correo corporativo o Google asignado" required style="flex:1;min-width:220px;">
        </div>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <select name="role" class="select" style="flex:1;min-width:220px;">{role_options_html}</select>
          <select name="auth_mode" id="authModeSel" class="select" style="flex:1;min-width:240px;">
            <option value="invite">🔗 Generar enlace de invitación (Google o Contraseña)</option>
            <option value="google">🔐 Pre-asignar solo acceso con Google (SSO)</option>
            <option value="password">🔑 Crear con contraseña temporal</option>
          </select>
        </div>
        <div id="tempPwWrap" style="display:none;flex-direction:column;gap:8px;">
          <input class="input" type="password" name="temp_password" data-pw-check="teamPwRules" placeholder="Contraseña temporal segura">
          {password_checklist_html("teamPwRules")}
        </div>
        <button type="submit" class="btn btn-emerald" style="align-self:flex-start;">Añadir al Equipo</button>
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
        resp.delete_cookie(LAST_INVITE_COOKIE)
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
        key=LAST_INVITE_COOKIE, value=invite_url, httponly=True, secure=IS_PRODUCTION, samesite="lax", max_age=120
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
    tenant: dict = Depends(require_permission("billing.manage")),
):
    plan_key = (tenant.get("plan_tier") or "trial").strip().lower()
    bill_curr = normalize_currency(tenant.get("billing_currency") or tenant.get("default_currency"))
    op_curr = normalize_currency(tenant.get("default_currency"))
    tz_val = (tenant.get("timezone") or "America/Mexico_City").strip()
    overage_mode = normalize_overage_mode(tenant.get("overage_mode"))
    allowed_origins = (tenant.get("allowed_widget_origins") or "").strip()

    cat = get_currency_catalog(bill_curr)
    plan_info = get_plan_spec(plan_key, bill_curr)
    raw_sub_status = (tenant.get("subscription_status") or "trial").strip().lower()
    sub_status_labels = {
        "trial": f"PRUEBA ({FREE_TRIAL_DAYS} DÍAS)" if FREE_TRIAL_DAYS > 0 else "PENDIENTE DE PLAN",
        "active": "ACTIVA",
        "past_due": "PAGO PENDIENTE",
        "canceled": "CANCELADA",
        "unpaid": "IMPAGADA",
    }
    sub_status = sub_status_labels.get(raw_sub_status, raw_sub_status.upper())
    used_convs = await get_monthly_usage_count(tenant["tenant_id"])
    quota = evaluate_ai_quota(tenant, used_convs)
    pct_bar = min(100, quota["pct"])

    overview = await asyncio.to_thread(get_billing_overview, tenant)

    quota_alert = ""
    if quota["exceeded"]:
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
                f"padding:12px 14px;background:var(--card-2);border:1px solid var(--border);border-radius:11px;margin-bottom:8px;'>"
                f"<div><strong>💳 {html.escape(c['brand'])} •••• {html.escape(c['last4'])}</strong> "
                f"<span style='color:var(--muted);font-size:12px;margin-left:8px;'>Vence {html.escape(c['exp_month'])}/{html.escape(c['exp_year'])}</span></div>"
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
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:8px;">
      <div>
        <h1 style="margin:0;font-size:24px;">💳 Pagos, Suscripción, Moneda y Cuotas IA</h1>
        <p style="color:var(--muted);font-size:13.5px;margin:4px 0 0;">Sección exclusiva para el <strong>Dueño</strong>. Configura tu moneda (MXN, EUR o USD) y cómo responder al superar la cuota IA.</p>
      </div>
      <form method="post" action="/billing/portal" style="margin:0;">
        <button type="submit" class="btn btn-ghost">🔐 Portal Seguro de Facturación</button>
      </form>
    </div>
    {_notice_box(saved, "ok")}{_notice_box(error, "err")}{_notice_box(overview.get("error", ""), "err")}{quota_alert}

    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
        <div>
          <div style="font-size:12px;color:var(--muted);font-weight:700;text-transform:uppercase;">Suscripción actual ({html.escape(bill_curr)})</div>
          <div style="font-size:20px;font-weight:800;margin-top:4px;">{html.escape(plan_info['label'])}</div>
          <div style="font-size:12.5px;color:var(--muted);margin-top:4px;">Estado: <span class="badge" style="background:rgba(16,185,129,0.18);color:#10b981;">{html.escape(sub_status)}</span>{renew_note}</div>
        </div>
        <div style="text-align:right;min-width:210px;">
          <div style="font-size:12px;color:var(--muted);margin-bottom:5px;">Uso mensual IA: <strong>{quota['used']} / {quota['limit']} ({quota['pct']}%)</strong></div>
          <div style="height:8px;border-radius:999px;background:var(--card-2);border:1px solid var(--border);overflow:hidden;">
            <div style="height:100%;width:{pct_bar}%;background:linear-gradient(90deg,#6366f1,{'#ef4444' if quota['exceeded'] else '#10b981'});"></div>
          </div>
          <div style="font-size:11px;color:var(--muted);margin-top:4px;">Excedente extra: {html.escape(quota['overage_price_label'])} por cada 1,000 respuestas</div>
        </div>
      </div>
    </div>

    <div class="card">
      <h3 style="margin-top:0;">🌍 Moneda, Zona Horaria, Cuota IA y Dominios del Widget</h3>
      <form method="post" action="/billing/preferences" style="display:flex;flex-direction:column;gap:12px;">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <div style="flex:1;min-width:170px;">
            <label style="font-size:12px;color:var(--muted);">Moneda operativa (catálogo y ventas)</label>
            <select name="default_currency" class="select" style="margin-top:4px;">
              <option value="MXN"{_sel(op_curr, "MXN")}>🇲🇽 Peso Mexicano (MXN)</option>
              <option value="EUR"{_sel(op_curr, "EUR")}>🇪🇸 Euro (EUR)</option>
              <option value="USD"{_sel(op_curr, "USD")}>🇺🇸 Dólar (USD)</option>
            </select>
          </div>
          <div style="flex:1;min-width:170px;">
            <label style="font-size:12px;color:var(--muted);">Moneda de planes y suscripción</label>
            <select name="billing_currency" class="select" style="margin-top:4px;">
              <option value="MXN"{_sel(bill_curr, "MXN")}>🇲🇽 MXN ($1,290 / $2,990 / $5,990)</option>
              <option value="EUR"{_sel(bill_curr, "EUR")}>🇪🇸 EUR (69 € / 149 € / 329 €)</option>
              <option value="USD"{_sel(bill_curr, "USD")}>🇺🇸 USD ($69 / $149 / $329)</option>
            </select>
          </div>
          <div style="flex:1;min-width:210px;">
            <label style="font-size:12px;color:var(--muted);">Zona horaria de operación</label>
            <select name="timezone" class="select" style="margin-top:4px;">{tz_options}</select>
          </div>
        </div>

        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <div style="flex:1;min-width:240px;">
            <label style="font-size:12px;color:var(--muted);">Al superar el 100% de respuestas IA incluidas:</label>
            <select name="overage_mode" class="select" style="margin-top:4px;">
              <option value="pay_as_you_go"{_sel(overage_mode, "pay_as_you_go")}>⚡ Excedente automático ({html.escape(quota['overage_price_label'])} / 1,000 respuestas · Sin cortar ventas)</option>
              <option value="pause_ai"{_sel(overage_mode, "pause_ai")}>🛑 Pausar IA al límite y derivar chats a equipo humano</option>
            </select>
          </div>
          <div style="flex:1;min-width:240px;">
            <label style="font-size:12px;color:var(--muted);">Dominios autorizados para el Widget Web (opcional, separados por coma)</label>
            <input class="input" name="allowed_widget_origins" value="{html.escape(allowed_origins)}" placeholder="https://mitienda.mx, https://www.mitienda.mx" style="margin-top:4px;">
          </div>
        </div>

        <button type="submit" class="btn btn-emerald" style="align-self:flex-start;">Guardar Preferencias</button>
      </form>
    </div>

    <div class="card">
      <h3 style="margin-top:0;">💳 Tarjetas guardadas</h3>
      {cards_html}
    </div>

    <div class="card">
      <h3 style="margin-top:0;">🚀 Planes disponibles en {html.escape(bill_curr)}</h3>
      <div class="plan-grid">{plan_cards_html}</div>
      <div style="margin-top:12px;font-size:12.5px;color:var(--muted);">
        ¿Tu empresa supera las 25,000 conversaciones al mes? Contáctanos para activar el <strong>Plan Enterprise</strong> con cuota dedicada o llave propia de Google Cloud.
      </div>
    </div>

    <div class="card">
      <h3 style="margin-top:0;">🧾 Historial de facturas</h3>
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
    hub_mode: str | None = Query(None, alias="hub.mode"),
    hub_challenge: str | None = Query(None, alias="hub.challenge"),
    hub_verify_token: str | None = Query(None, alias="hub.verify_token"),
):
    if (
        hub_mode == "subscribe"
        and hub_verify_token
        and secrets.compare_digest(hub_verify_token, VERIFY_TOKEN)
    ):
        return int(hub_challenge) if hub_challenge and hub_challenge.isdigit() else hub_challenge
    raise HTTPException(status_code=403, detail="Invalid verification token")


@app.post("/webhook")
async def unified_meta_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_hub_signature_256: str | None = Header(None),
):
    raw_body = await request.body()
    if len(raw_body) > 250_000:
        raise HTTPException(status_code=413, detail="Payload too large")
    if not verify_meta_signature(raw_body, x_hub_signature_256):
        raise HTTPException(status_code=401, detail="Invalid HMAC signature")

    payload = await request.json()
    events = parse_meta_webhook(payload)
    for ev in events:
        if await is_duplicate_message(ev["message_id"]):
            continue
        if ev.get("event_type") == "meta_lead_ad":
            await enqueue_job(
                {
                    "event_type": "meta_lead_ad",
                    "leadgen_id": ev["leadgen_id"],
                    "channel_account_id": ev["channel_account_id"],
                }
            )
        else:
            job = {
                "event_type": "chat_message",
                "channel": ev["channel"],
                "channel_account_id": ev["channel_account_id"],
                "sender_id": ev["sender_id"],
                "sender_name": ev["sender_name"],
                "text": ev["text"][:MAX_MESSAGE_CHARS],
            }
            if not await enqueue_job(job):
                background_tasks.add_task(
                    process_incoming_message,
                    ev["sender_id"],
                    ev["sender_name"],
                    ev["text"][:MAX_MESSAGE_CHARS],
                    ev["channel"],
                    ev["channel_account_id"],
                )
    return {"status": "accepted", "events_processed": len(events)}


@app.post("/webhooks/shopify/{tenant_id}")
async def shopify_store_webhook(
    tenant_id: str,
    request: Request,
    x_shopify_hmac_sha256: str | None = Header(None),
    x_shopify_topic: str = Header(""),
):
    raw_body = await request.body()
    if len(raw_body) > 250_000:
        raise HTTPException(status_code=413, detail="Payload too large")
    tenant = await get_tenant_by_id(tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    if not verify_shopify_hmac(raw_body, x_shopify_hmac_sha256, tenant.get("shopify_webhook_secret", "")):
        raise HTTPException(status_code=401, detail="Invalid Shopify HMAC signature")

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


@app.post("/webhooks/leads/{tenant_id}")
async def google_ads_and_web_form_webhook(
    tenant_id: str, request: Request, key: str = Query("")
):
    raw_body = await request.body()
    if len(raw_body) > 100_000:
        raise HTTPException(status_code=413, detail="Payload too large")
    tenant = await get_tenant_by_id(tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    expected_key = (tenant.get("webhook_lead_key") or "").strip()
    if not expected_key:
        raise HTTPException(status_code=403, detail="Lead webhook key not initialized")

    data = await request.json()
    if "user_column_data" in data:
        provided_key = str(data.get("google_key") or key or "")
        if not secrets.compare_digest(provided_key, expected_key):
            raise HTTPException(status_code=401, detail="Invalid Google Ads webhook key")
        fields = {str(c.get("column_id", "")): str(c.get("string_value", "")) for c in data.get("user_column_data", [])}
        name = (fields.get("FULL_NAME") or fields.get("FIRST_NAME") or "Lead Google Ads")[:80]
        phone = fields.get("PHONE_NUMBER", "")[:30]
        email = fields.get("EMAIL", "")[:120]
        source, trigger = "google_ads", "google_lead_ad"
        summary = f"Google Ads Campaign {data.get('campaign_id', '')} | " + ", ".join(f"{k}: {v}" for k, v in fields.items() if v)
    else:
        provided_key = str(key or data.get("api_key") or request.headers.get("x-lead-key") or "")
        if not secrets.compare_digest(provided_key, expected_key):
            raise HTTPException(status_code=401, detail="Invalid form webhook key")
        name = str(data.get("name") or data.get("nombre") or "Lead Formulario Web")[:80]
        phone = str(data.get("phone") or data.get("telefono") or data.get("whatsapp") or "")[:30]
        email = str(data.get("email") or data.get("correo") or "")[:120]
        message = str(data.get("message") or data.get("mensaje") or data.get("service") or "Consulta web")[:400]
        source, trigger, summary = "web_form", "web_form_lead", f"Formulario Web: {message}"

    await save_lead(tenant_id, source, phone or email or "lead", name, source, summary[:500])
    runs = await enqueue_funnel_runs_for_trigger(tenant_id, trigger, name, phone, email, summary[:900])
    return {"status": "received", "source": source, "funnels_triggered": len(runs)}


# --- Omnichannel Inbox (Todos los roles; simulador solo Dueño/Admin) ---
@app.get("/inbox", response_class=HTMLResponse)
async def omnichannel_inbox(tenant: dict = Depends(require_permission("inbox.operate"))):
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

    def _lead_card_html(l: dict, is_global: bool = False) -> str:
        mode = l.get("handler_mode") or "ai"
        pill_cls = (
            "lead-pill-human"
            if mode == "human"
            else ("lead-pill-escalated" if mode == "escalated" else "lead-pill-ai")
        )
        h_badge = l.get("handler_badge") or "🤖 Atendido por IA"
        h_name = l.get("handler_name") or ""
        h_txt = f"{h_badge} · {h_name}" if h_name else h_badge
        st = l.get("status") or "Nuevo"
        ch_for_conv = l.get("conv_channel") or l.get("channel") or "whatsapp"
        target_key = html.escape(f"{ch_for_conv}::{l['user_phone']}", quote=True)
        top_line = (
            f"<strong>{html.escape(l['client_name'])}</strong>"
            f"<span class='lead-pill lead-pill-status'>{html.escape(st)}</span>"
            if is_global
            else f"<span style='color:var(--cyan);font-weight:700;'>{html.escape(l['service_needed'])}</span>"
            f"<span class='lead-pill lead-pill-status'>{html.escape(st)}</span>"
        )
        sub_line = (
            f"<div style='color:var(--cyan);font-size:11.5px;font-weight:600;'>{html.escape(l['service_needed'])}</div>"
            f"<div style='color:var(--muted);font-size:11px;'>{html.escape(l['channel'])} · {html.escape(l['user_phone'])}</div>"
            if is_global
            else f"<div style='color:var(--muted);font-size:11.5px;margin-top:2px;'>{html.escape(str(l.get('project_goal', ''))[:90])}</div>"
        )
        return (
            f'<button type="button" class="lead-card" data-lead-id="{l["id"]}" '
            f'data-conv-key="{target_key}" data-is-global="{"1" if is_global else "0"}">'
            f'<div class="lead-card-top">{top_line}</div>'
            f"{sub_line}"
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
        ch_label, ch_bg, ch_fg = CHANNEL_BADGES.get(ch, (ch, "#334155", "#f8fafc"))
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
              <strong style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">{'🔴' if paused else '🟢'} {html.escape(cname)}</strong>
              <span style="font-size:11px;color:var(--muted);">{html.escape(str(last_msg.get('time', '')))}</span>
            </div>
            <div style="margin-top:2px;"><span class="badge" style="background:{ch_bg};color:{ch_fg};padding:2px 7px;font-size:10px;">{html.escape(ch_label)}</span></div>
            <div class="conv-preview">{html.escape(str(last_msg.get('content', ''))[:65])}</div>
          </div>
        </button>
        """

        bubbles = "".join(
            f'<div class="bubble-wrap {"in" if str(m.get("sender", "")).startswith("👤") else "out"}">'
            f'<div class="bubble-meta">{html.escape(str(m.get("sender", "")))} · {html.escape(str(m.get("time", "")))}</div>'
            f'<div class="bubble">{html.escape(str(m.get("content", "")))}</div></div>'
            for m in msgs
        )
        status_badge = (
            '<span class="badge" style="background:rgba(239,68,68,0.18);color:#f87171;">🔴 Escalado (IA Pausada)</span>'
            if paused
            else '<span class="badge" style="background:rgba(16,185,129,0.18);color:#10b981;">🟢 IA Activa</span>'
        )
        resume_btn = (
            f'<form method="post" action="/inbox/resume" style="display:inline;margin:0;">'
            f'<input type="hidden" name="channel" value="{html.escape(ch)}"><input type="hidden" name="user_phone" value="{html.escape(phone)}">'
            f'<button type="submit" class="btn btn-primary" style="padding:6px 12px;font-size:12px;">▶ Reactivar IA</button></form>'
            if paused
            else ""
        )

        threads_html += f"""
        <div class="thread-pane{active_cls}" data-idx="{idx}" data-key="{conv_key}">
          <div class="thread-head">
            <div style="display:flex;align-items:center;gap:10px;">
              <div class="avatar">{initial}</div>
              <div>
                <div class="thread-cname" style="font-weight:700;font-size:14.5px;">{html.escape(cname)}</div>
                <div style="font-size:12px;color:var(--muted);">{html.escape(phone)} · {html.escape(ch_label)}</div>
              </div>
            </div>
            <div class="thread-status-wrap" data-paused="{'true' if paused else 'false'}" style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">{status_badge}{resume_btn}</div>
          </div>
          <div class="thread-msgs" data-msg-count="{len(msgs)}">{bubbles or "<div style='color:var(--muted);font-size:13px;'>Sin mensajes todavía.</div>"}</div>
          <form method="post" action="/inbox/reply" class="composer">
            <input type="hidden" name="channel" value="{html.escape(ch)}"><input type="hidden" name="user_phone" value="{html.escape(phone)}">
            <input class="input" name="reply_text" maxlength="1500" placeholder="Responder como {html.escape(tenant['user_name'])}..." required>
            <button type="submit" class="btn btn-emerald">Enviar</button>
          </form>
        </div>
        """

        lead_items = "".join(
            _lead_card_html(l, is_global=False)
            for l in leads_by_phone.get(phone, [])
        ) or "<div style='color:var(--muted);'>Sin ficha calificada aún.</div>"

        ctxs_html += f"""
        <div class="ctx-pane{active_cls}" data-idx="{idx}" data-key="{conv_key}">
          <div class="ctx-box">
            <div class="ctx-title">Perfil de Contacto</div>
            <div style="font-weight:700;font-size:14px;">{html.escape(cname)}</div>
            <div style="color:var(--muted);margin-top:2px;">{html.escape(phone)}</div>
            <div style="margin-top:8px;"><span class="badge" style="background:{ch_bg};color:{ch_fg};">{html.escape(ch_label)}</span></div>
            <div style="margin-top:10px;"><button type="button" data-focus-reply="1" class="btn btn-ghost" style="width:100%;font-size:12px;">✍️ Tomar control humano</button></div>
          </div>
          <div class="ctx-box"><div class="ctx-title">CRM · Leads de este contacto</div><div class="ctx-contact-leads">{lead_items}</div></div>
          <div class="ctx-box"><div class="ctx-title">Últimos leads globales</div><div class="ctx-global-leads">{recent_leads_global}</div></div>
        </div>
        """

    inbox_body = (
        f"""
        <div class="inbox-shell">
          <div class="ibx-col ibx-list-col">
            <div class="ibx-list-head">
              <input class="input" id="ibxSearch" placeholder="Buscar nombre, teléfono o texto..." style="padding:8px 11px;font-size:12.5px;">
              <div class="filter-pills">
                <button type="button" class="fpill active" data-filter="all">Todos</button>
                <button type="button" class="fpill" data-filter="whatsapp">WA</button>
                <button type="button" class="fpill" data-filter="instagram">IG</button>
                <button type="button" class="fpill" data-filter="messenger">FB</button>
                <button type="button" class="fpill" data-filter="sms">SMS</button>
                <button type="button" class="fpill" data-filter="web_widget">Web</button>
              </div>
            </div>
            <div class="conv-scroll">{list_html}</div>
          </div>
          <div class="ibx-col" id="ibxThreadsCol" data-agent-name="{html.escape(tenant['user_name'], quote=True)}">{threads_html}</div>
          <aside class="ibx-col ibx-ctx-col" id="ibxCtxCol">{ctxs_html}</aside>
        </div>
        """
        if conversations
        else '<div class="card" style="text-align:center;padding:48px 24px;"><h3 style="margin:0 0 8px;">Tu bandeja omnicanal está lista</h3><p style="color:var(--muted);font-size:14px;margin:0;">Cuando lleguen conversaciones aparecerán aquí.</p></div>'
    )

    sim_btn = '<button type="button" id="toggleSimBtn" class="btn btn-primary">🧪 Simulador IA</button>' if can_sim else ""
    sim_box = (
        f"""
        <div id="simPanel" class="card sim-panel">
          <div style="font-size:13px;font-weight:700;margin-bottom:10px;">🧪 Simulador Multi-Agente</div>
          <form method="post" action="/inbox/simulate" style="display:flex;gap:10px;flex-wrap:wrap;">
            <select name="agent_id" class="select" style="width:240px;" required>{agent_options}</select>
            <input class="input" name="user_phone" value="+524421112233" maxlength="40" style="width:150px;">
            <input class="input" name="text" maxlength="1500" placeholder="Ej: Hola, quiero cotizar..." required style="flex:1;min-width:220px;">
            <button type="submit" class="btn btn-emerald">Enviar Prueba</button>
          </form>
        </div>
        """
        if can_sim
        else ""
    )

    lead_drawer_html = """
    <div id="crmLeadBackdrop" class="crm-drawer-backdrop" role="dialog" aria-modal="true" aria-labelledby="crmLeadTitle">
      <div id="crmLeadDrawer" class="crm-drawer">
        <div class="crm-drawer-head">
          <div>
            <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.06em;color:var(--cyan);">Ficha CRM Interactiva</div>
            <h3 id="crmLeadTitle" style="margin:3px 0 2px;font-size:18px;">Detalle de Lead</h3>
            <div id="crmLeadSub" style="font-size:12px;color:var(--muted);"></div>
          </div>
          <button type="button" id="crmLeadClose" class="btn btn-ghost" style="padding:5px 10px;font-size:13px;" aria-label="Cerrar">✕</button>
        </div>
        <div id="crmLeadBody" class="crm-drawer-body"></div>
      </div>
    </div>
    """

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:18px;flex-wrap:wrap;gap:10px;">
      <div>
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
          <h1 style="margin:0;font-size:23px;">Inbox Omnicanal & CRM</h1>
          <span id="wsStatusBadge" class="badge" style="background:rgba(245,158,11,0.16);color:#f59e0b;">○ Conectando...</span>
        </div>
        <div style="font-size:12.5px;color:var(--muted);">Atención híbrida IA + equipo humano con trazabilidad por agente.</div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">{sim_btn}<a href="/inbox" class="btn btn-ghost">🔄 Actualizar</a></div>
    </div>
    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-lbl">Conversaciones</div><div class="kpi-val" id="kpiConvs">{len(conversations)}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Escaladas a humano</div><div class="kpi-val" id="kpiEscalated" style="color:{'#f87171' if escalated_count else 'var(--accent)'};">{escalated_count}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Leads Calificados CRM</div><div class="kpi-val" id="kpiLeads" style="color:var(--cyan);">{len(leads)}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Agentes IA Activos</div><div class="kpi-val" id="kpiAgents" style="color:var(--accent);">{sum(1 for a in agents if a['is_active'])}</div></div>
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
    tenant_id = tenant["tenant_id"]
    clean_reply = reply_text.strip()[:MAX_MESSAGE_CHARS]
    sender_label = f"🎧 {tenant['user_name']}"
    await save_message(
        tenant_id, channel, user_phone, "Usuario", sender_label, clean_reply, "human_reply"
    )
    await set_ai_paused(tenant_id, channel, user_phone, True)
    await send_outbound_message(tenant_id, channel, user_phone, clean_reply)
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
    return RedirectResponse(url="/inbox", status_code=303)


@app.post("/inbox/resume")
async def resume_ai(
    request: Request,
    channel: str = Form("whatsapp"),
    user_phone: str = Form(...),
    tenant: dict = Depends(require_permission("inbox.operate")),
):
    verify_same_origin(request)
    tenant_id = tenant["tenant_id"]
    await set_ai_paused(tenant_id, channel, user_phone, False)
    sys_msg = f"Control devuelto a la IA por {tenant['user_name']}."
    await save_message(
        tenant_id, channel, user_phone, "Usuario", "⚙️ Sistema",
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
      "Nuevo": ["#38bdf8", "rgba(56,189,248,0.16)"],
      "Calificado": ["#a5b4fc", "rgba(99,102,241,0.18)"],
      "En Seguimiento": ["#f59e0b", "rgba(245,158,11,0.18)"],
      "Propuesta Enviada": ["#c084fc", "rgba(192,132,252,0.18)"],
      "Ganado": ["#10b981", "rgba(16,185,129,0.18)"],
      "Perdido": ["#f87171", "rgba(239,68,68,0.18)"]
    };
    var CHANNEL_BADGES_JS = {
      whatsapp: ["🟢 WA", "#065f46", "#a7f3d0"],
      messenger: ["🔵 FB", "#1e3a8a", "#bfdbfe"],
      instagram: ["🟣 IG", "#701a75", "#f5d0fe"],
      web_widget: ["🌐 Web", "#0f766e", "#99f6e4"],
      email_agent: ["✉️ Email", "#3730a3", "#c7d2fe"],
      sms: ["📲 SMS", "#4c1d95", "#ddd6fe"],
      meta_lead_ads: ["🎯 Meta Ads", "#831843", "#fbcfe8"],
      google_ads: ["🔍 Google Ads", "#1e40af", "#bfdbfe"],
      web_form: ["📝 Form", "#155e75", "#a5f3fc"],
      shopify: ["🛍️ Shopify", "#064e3b", "#6ee7b7"]
    };

    function esc(s) {
      return String(s == null ? "" : s)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
    }

    var state = {
      view: "kanban",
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
      if (m === "human") return ["lead-pill-human", "👤 Humano", l.handler_name || ""];
      if (m === "escalated") return ["lead-pill-escalated", "🚨 Escalado", l.handler_name || ""];
      return ["lead-pill-ai", "🤖 IA", l.handler_name || ""];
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
          body.innerHTML = "<div style='color:var(--muted);font-size:11.5px;text-align:center;padding:18px 8px;opacity:0.7;'>Arrastra un lead aquí</div>";
          return;
        }

        body.innerHTML = list.map(function(l) {
          var chInfo = CHANNEL_BADGES_JS[l.channel] || [l.channel || "canal", "#334155", "#f8fafc"];
          var hm = handlerMeta(l);
          var funnelChip = l.funnel
            ? '<span class="lead-pill" style="background:rgba(99,102,241,0.16);color:#c7d2fe;">🚀 Paso ' + esc(l.funnel.current_step) + '</span>'
            : "";
          var asgChip = l.assigned_user_name
            ? '<span style="font-size:11px;color:var(--muted);">👤 ' + esc(l.assigned_user_name) + '</span>'
            : "";
          var opts = STATUSES.map(function(s) {
            return '<option value="' + esc(s) + '"' + (s === st ? " selected" : "") + '>Mover → ' + esc(s) + '</option>';
          }).join("");

          return '<div class="kanban-card" draggable="true" data-lead-id="' + esc(l.id) + '" data-status="' + esc(st) + '">' +
            '<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:6px;">' +
              '<strong style="font-size:13px;line-height:1.25;">' + esc(l.client_name) + '</strong>' +
              '<span class="badge" style="background:' + chInfo[1] + ';color:' + chInfo[2] + ';padding:2px 6px;font-size:10px;flex-shrink:0;">' + esc(chInfo[0]) + '</span>' +
            '</div>' +
            '<div style="font-size:11px;color:var(--muted);margin-top:2px;">' + esc(l.user_phone) + '</div>' +
            '<div style="font-size:12px;color:var(--cyan);font-weight:600;margin-top:6px;">' + esc(l.service_needed) + '</div>' +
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
        var chInfo = CHANNEL_BADGES_JS[l.channel] || [l.channel || "canal", "#334155", "#f8fafc"];
        var hm = handlerMeta(l);
        var st = l.status || "Nuevo";
        var sm = STATUS_META[st] || ["#a5b4fc", "rgba(99,102,241,0.18)"];
        var funnelTxt = l.funnel
          ? ('🚀 ' + esc(l.funnel.funnel_name) + ' <span style="color:var(--muted);font-size:11px;">(Paso ' + esc(l.funnel.current_step) + ')</span>')
          : '<span style="color:var(--muted);">—</span>';
        return '<tr class="crm-table-row" data-lead-id="' + esc(l.id) + '">' +
          '<td><strong>' + esc(l.client_name) + '</strong></td>' +
          '<td style="font-size:12px;color:var(--muted);">' + esc(l.user_phone) + '</td>' +
          '<td><span class="badge" style="background:' + chInfo[1] + ';color:' + chInfo[2] + ';font-size:10.5px;">' + esc(chInfo[0]) + '</span></td>' +
          '<td style="color:var(--cyan);font-weight:600;font-size:12.5px;">' + esc(l.service_needed) + '</td>' +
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
        fetchLeads();
      });
    }

    // Drag & Drop en columnas Kanban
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

    // Quick stage dropdown dentro de la tarjeta Kanban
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

    // Drawer lateral detallado (reutiliza /api/v1/leads/{id} + /api/v1/inbox/takeover|resume)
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
      var chInfo = CHANNEL_BADGES_JS[l.channel] || [l.channel || "canal", "#334155", "#f8fafc"];
      var hMode = l.handler_mode || "ai";
      var hClass = hMode === "human" ? "lead-pill-human" : (hMode === "escalated" ? "lead-pill-escalated" : "lead-pill-ai");
      var convCh = l.conv_channel || l.channel || "whatsapp";
      var convPhone = l.conv_user_phone || l.user_phone || "";
      var inboxHref = "/inbox?chat=" + encodeURIComponent(convCh + "::" + convPhone);

      if (drawerTitle) drawerTitle.textContent = l.client_name || "Detalle de Lead";
      if (drawerSub) drawerSub.textContent = (l.user_phone || "") + " · Creado: " + (l.created_at || "—");

      var funnelHtml = "<div style='font-size:12.5px;color:var(--muted);'>No inscrito en ningún Embudo de Venta IA.</div>";
      if (l.funnel) {
        var f = l.funnel;
        funnelHtml =
          '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">' +
            '<strong style="font-size:13px;">🚀 ' + esc(f.funnel_name) + '</strong>' +
            '<span class="badge" style="background:rgba(99,102,241,0.18);color:#a5b4fc;">' + esc(f.status) + ' · Paso ' + esc(f.current_step) + '</span>' +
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

      var toggleBtnLabel = l.ai_paused ? "▶ Devolver a IA" : "✍️ Tomar control humano";
      var toggleBtnCls = l.ai_paused ? "btn btn-primary" : "btn btn-ghost";
      var toggleAction = l.ai_paused ? "resume" : "takeover";

      drawerBody.innerHTML =
        '<div class="crm-sec">' +
          '<div class="crm-sec-lbl">Atención en tiempo real</div>' +
          '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">' +
            '<span class="lead-pill ' + hClass + '" style="font-size:12px;padding:5px 11px;">' + esc(l.handler_badge || "🤖 Atendido por IA") + '</span>' +
            '<span class="badge" style="background:' + chInfo[1] + ';color:' + chInfo[2] + ';">' + esc(chInfo[0]) + '</span>' +
          '</div>' +
          '<div style="font-size:13px;margin-top:8px;">Responsable actual: <strong>' + esc(l.handler_name || "Sin asignar") + '</strong></div>' +
          '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;">' +
            '<a href="' + inboxHref + '" class="btn btn-emerald" style="flex:1;font-size:12px;">💬 Ir a la conversación en /inbox</a>' +
            '<button type="button" id="crmDrawerToggleAi" data-action="' + toggleAction + '" class="' + toggleBtnCls + '" style="flex:1;font-size:12px;">' + toggleBtnLabel + '</button>' +
          '</div>' +
        '</div>' +
        '<div class="crm-sec">' +
          '<div class="crm-sec-lbl">Detalle comercial del Lead</div>' +
          '<div style="font-size:12.5px;display:grid;gap:6px;">' +
            '<div><span style="color:var(--muted);">Servicio de interés:</span> <strong style="color:var(--cyan);">' + esc(l.service_needed || "—") + '</strong></div>' +
            '<div><span style="color:var(--muted);">Resumen / Objetivo:</span><div style="margin-top:3px;">' + esc(l.project_goal || "Sin resumen.") + '</div></div>' +
            '<div><span style="color:var(--muted);">Contacto:</span> ' + esc(l.user_phone || "—") + ' · <span style="color:var(--muted);">Fecha:</span> ' + esc(l.created_at || "—") + '</div>' +
          '</div>' +
        '</div>' +
        '<div class="crm-sec"><div class="crm-sec-lbl">Embudo de Venta IA</div>' + funnelHtml + '</div>' +
        '<form id="crmDrawerForm" class="crm-sec" style="display:flex;flex-direction:column;gap:10px;">' +
          '<div class="crm-sec-lbl">Gestión CRM</div>' +
          '<div><label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Estado del Lead</label>' +
            '<select id="crmDStatus" class="select">' + statusOpts + '</select></div>' +
          '<div><label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Asesor asignado</label>' +
            '<select id="crmDAssignee" class="select">' + teamOpts + '</select></div>' +
          '<div><label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Notas internas</label>' +
            '<textarea id="crmDNotes" class="textarea" rows="3" maxlength="2000">' + esc(l.notes || "") + '</textarea></div>' +
          '<div id="crmDFb" style="font-size:12px;min-height:18px;"></div>' +
          '<button type="submit" class="btn btn-primary" style="width:100%;">💾 Guardar ficha CRM</button>' +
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
              if (fb) { fb.style.color = "#10b981"; fb.textContent = "✅ Ficha CRM actualizada."; }
              scheduleFetch(80);
            })
            .catch(function() {
              if (fb) { fb.style.color = "#f87171"; fb.textContent = "⚠️ Error al guardar."; }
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
          if (drawerBody) drawerBody.innerHTML = "<div style='color:#f87171;font-size:13px;'>No se pudo cargar este lead.</div>";
        });
    }

    // Modal + Nuevo Lead manual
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
            if (newFeedback) { newFeedback.style.color = "#f87171"; newFeedback.textContent = "⚠️ Verifica los campos obligatorios."; }
          });
      });
    }

    // WebSocket en tiempo real (escucha inbox.lead_updated, inbox.ai_status, inbox.message)
    var ws = null;
    var pingTimer = null;
    var reconnectDelay = 1500;

    function setWsBadge(ok) {
      if (!wsBadge) return;
      if (ok) {
        wsBadge.textContent = "● En vivo";
        wsBadge.style.background = "rgba(16,185,129,0.16)";
        wsBadge.style.color = "#10b981";
      } else {
        wsBadge.textContent = "○ Sincronizando...";
        wsBadge.style.background = "rgba(245,158,11,0.16)";
        wsBadge.style.color = "#f59e0b";
      }
    }

    function connectWs() {
      if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
      var proto = window.location.protocol === "https:" ? "wss://" : "ws://";
      try { ws = new WebSocket(proto + window.location.host + "/ws/inbox"); } catch (e) { setWsBadge(false); return; }
      ws.onopen = function() {
        reconnectDelay = 1500;
        setWsBadge(true);
        if (pingTimer) clearInterval(pingTimer);
        pingTimer = setInterval(function() {
          if (ws && ws.readyState === WebSocket.OPEN) { try { ws.send("ping"); } catch (e) {} }
        }, 25000);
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
      ws.onclose = function() {
        setWsBadge(false);
        if (pingTimer) { clearInterval(pingTimer); pingTimer = null; }
        var wait = reconnectDelay;
        reconnectDelay = Math.min(reconnectDelay * 1.7, 15000);
        setTimeout(connectWs, wait);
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
        "Nuevo": ("#38bdf8", "rgba(56,189,248,0.16)"),
        "Calificado": ("#a5b4fc", "rgba(99,102,241,0.18)"),
        "En Seguimiento": ("#f59e0b", "rgba(245,158,11,0.18)"),
        "Propuesta Enviada": ("#c084fc", "rgba(192,132,252,0.18)"),
        "Ganado": ("#10b981", "rgba(16,185,129,0.18)"),
        "Perdido": ("#f87171", "rgba(239,68,68,0.18)"),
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

    team_filter_opts = "".join(
        f'<option value="{m["id"]}">{html.escape(m.get("full_name") or m["email"].split("@")[0].title())}</option>'
        for m in team
    )
    status_opts = "".join(f'<option value="{html.escape(st)}">{html.escape(st)}</option>' for st in LEAD_STATUSES)
    export_btn = (
        '<a id="crmExportCsvBtn" href="/api/v1/leads/export.csv" class="btn btn-ghost">📥 Exportar CSV</a>'
        if can_export
        else ""
    )

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px;flex-wrap:wrap;gap:12px;">
      <div>
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
          <h1 style="margin:0;font-size:24px;">📊 CRM & Pipeline</h1>
          <span id="crmWsBadge" class="badge" style="background:rgba(245,158,11,0.16);color:#f59e0b;">○ Conectando...</span>
        </div>
        <div style="font-size:12.5px;color:var(--muted);">Gestiona tu embudo comercial en Kanban o Tabla con estado en vivo de atención IA vs. Humano.</div>
      </div>
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
        <div class="view-switch" role="tablist" aria-label="Modo de vista">
          <button type="button" id="btnViewKanban" class="view-btn active">📋 Kanban</button>
          <button type="button" id="btnViewTable" class="view-btn">📑 Tabla</button>
        </div>
        <button type="button" id="crmNewLeadBtn" class="btn btn-emerald">+ Nuevo Lead</button>
        {export_btn}
      </div>
    </div>

    <div class="kpi-grid-6">
      <div class="kpi-card"><div class="kpi-lbl">Total de leads</div><div class="kpi-val" id="kpiCrmTotal">{total}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Calificados</div><div class="kpi-val" id="kpiCrmCalificado" style="color:#a5b4fc;">{counts['Calificado']}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">En Seguimiento</div><div class="kpi-val" id="kpiCrmSeguimiento" style="color:#f59e0b;">{counts['En Seguimiento']}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Propuesta Enviada</div><div class="kpi-val" id="kpiCrmPropuesta" style="color:#c084fc;">{counts['Propuesta Enviada']}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Ganados</div><div class="kpi-val" id="kpiCrmGanado" style="color:var(--accent);">{won}</div></div>
      <div class="kpi-card"><div class="kpi-lbl">Tasa conversión</div><div class="kpi-val" id="kpiCrmConvRate" style="color:var(--cyan);">{conv_rate}%</div></div>
    </div>

    <div class="card" style="padding:14px 16px;margin-bottom:16px;">
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
        <input class="input" id="crmSearch" placeholder="Buscar por nombre, teléfono, interés o notas..." style="flex:2;min-width:210px;padding:8px 11px;font-size:13px;">
        <select id="crmFilterChannel" class="select" style="width:145px;padding:8px 10px;font-size:12.5px;">
          <option value="all">Canal: Todos</option>
          <option value="whatsapp">🟢 WhatsApp</option>
          <option value="instagram">🟣 Instagram</option>
          <option value="messenger">🔵 Messenger</option>
          <option value="sms">📲 SMS</option>
          <option value="web_widget">🌐 Web Chat</option>
          <option value="shopify">🛍️ Shopify</option>
          <option value="meta_lead_ads">🎯 Meta Ads</option>
          <option value="google_ads">🔍 Google Ads</option>
          <option value="web_form">📝 Form Web</option>
        </select>
        <select id="crmFilterStatus" class="select" style="width:165px;padding:8px 10px;font-size:12.5px;">
          <option value="all">Estado: Todos</option>
          {status_opts}
        </select>
        <select id="crmFilterHandler" class="select" style="width:165px;padding:8px 10px;font-size:12.5px;">
          <option value="all">Atención: Todas</option>
          <option value="ai">🤖 Atendido por IA</option>
          <option value="escalated">🚨 Escalado</option>
          <option value="human">👤 Atendido por Humano</option>
        </select>
        <select id="crmFilterAssignee" class="select" style="width:165px;padding:8px 10px;font-size:12.5px;">
          <option value="all">Asesor: Todos</option>
          <option value="unassigned">Sin asignar</option>
          {team_filter_opts}
        </select>
        <button type="button" id="crmClearFilters" class="btn btn-ghost" style="padding:8px 12px;font-size:12px;">Limpiar</button>
      </div>
    </div>

    <div id="crmKanbanWrap">
      <div class="kanban-board">{kanban_cols_html}</div>
    </div>

    <div id="crmTableWrap" class="card" style="display:none;padding:0;overflow:hidden;">
      <div class="table-wrap" style="border:none;">
        <table class="clean">
          <thead>
            <tr>
              <th>Nombre</th><th>Teléfono</th><th>Canal</th><th>Servicio de interés</th>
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
            <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.06em;color:var(--cyan);">Ficha CRM Interactiva</div>
            <h3 id="crmLeadTitle" style="margin:3px 0 2px;font-size:18px;">Detalle de Lead</h3>
            <div id="crmLeadSub" style="font-size:12px;color:var(--muted);"></div>
          </div>
          <button type="button" id="crmLeadClose" class="btn btn-ghost" style="padding:5px 10px;font-size:13px;" aria-label="Cerrar">✕</button>
        </div>
        <div id="crmLeadBody" class="crm-drawer-body"></div>
      </div>
    </div>

    <div id="crmNewModalBackdrop" class="crm-modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="crmNewModalTitle">
      <div class="crm-modal">
        <div class="crm-modal-head">
          <strong id="crmNewModalTitle" style="font-size:15px;">➕ Nuevo Lead Manual</strong>
          <button type="button" id="crmNewModalClose" class="btn btn-ghost" style="padding:4px 9px;font-size:12px;">✕</button>
        </div>
        <form id="crmNewLeadForm" class="crm-modal-body">
          <div style="display:flex;gap:10px;flex-wrap:wrap;">
            <input class="input" id="newLeadName" placeholder="Nombre del cliente *" required maxlength="80" style="flex:1;min-width:190px;">
            <input class="input" id="newLeadPhone" placeholder="Teléfono / WhatsApp *" required maxlength="40" style="flex:1;min-width:170px;">
          </div>
          <div style="display:flex;gap:10px;flex-wrap:wrap;">
            <select id="newLeadChannel" class="select" style="flex:1;min-width:150px;">
              <option value="whatsapp">🟢 WhatsApp</option>
              <option value="instagram">🟣 Instagram</option>
              <option value="messenger">🔵 Messenger</option>
              <option value="sms">📲 SMS</option>
              <option value="web_widget">🌐 Web Chat</option>
              <option value="web_form">📝 Formulario Web</option>
            </select>
            <select id="newLeadStatus" class="select" style="flex:1;min-width:150px;">{status_opts}</select>
          </div>
          <input class="input" id="newLeadService" placeholder="Servicio de interés (ej. Tienda Shopify + Meta Ads) *" required maxlength="120">
          <input class="input" id="newLeadGoal" placeholder="Resumen / objetivo comercial" maxlength="500">
          <select id="newLeadAssignee" class="select">
            <option value="">Asignar asesor (opcional)</option>
            {team_filter_opts}
          </select>
          <textarea class="textarea" id="newLeadNotes" rows="2" maxlength="2000" placeholder="Notas internas iniciales..."></textarea>
          <div id="crmNewLeadFeedback" style="font-size:12px;min-height:16px;"></div>
          <button type="submit" class="btn btn-emerald" style="width:100%;">Crear Lead en Pipeline</button>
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
    saved: str = Query(""), tenant: dict = Depends(require_permission("funnels.manage"))
):
    tenant_id = tenant["tenant_id"]
    funnels = await list_funnels(tenant_id)
    runs = await list_recent_funnel_runs(tenant_id)

    funnels_html = ""
    for f in funnels:
        state_pill = (
            '<span class="badge" style="background:rgba(16,185,129,0.2);color:#6ee7b7;">🟢 Activo</span>'
            if f["is_active"]
            else '<span class="badge" style="background:#334155;color:#94a3b8;">⏸️ Pausado</span>'
        )
        sms_line = f"<div><strong>📲 SMS Rescate:</strong> {html.escape(f.get('step3_sms_prompt') or 'Activado')}</div>" if f.get("step3_send_sms") else ""
        funnels_html += f"""
        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
            <div><strong style="font-size:16px;">🚀 {html.escape(f['funnel_name'])}</strong>
              <span class="badge" style="background:rgba(99,102,241,0.2);color:#a5b4fc;margin-left:8px;">Disparador: {html.escape(f['trigger_event'])}</span> {state_pill}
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
        f"<span style='color:var(--cyan);'>{html.escape(r['funnel_name'])}</span> · Estado: <strong>{html.escape(r['status'])}</strong> (Paso {r['current_step']}) — "
        f"<span style='color:var(--muted);'>{html.escape(r['last_log'] or 'En cola...')}</span></div>"
        for r in runs
    ) or "<p style='color:var(--muted);font-size:13px;'>Aún no se ha disparado ningún embudo.</p>"

    body = f"""
    <h1 style="margin:0 0 8px;font-size:24px;">🚀 Embudos de Venta Automatizados</h1>
    <p style="color:var(--muted);font-size:14px;margin-top:0;margin-bottom:22px;">Meta Lead Ads, Google Ads, formularios web y Shopify → WhatsApp → Email HTML → SMS + Retargeting.</p>
    {_notice_box(saved, "ok")}

    <div class="card">
      <h3 style="margin-top:0;font-size:16px;">🧪 Simular Entrada de Lead</h3>
      <form method="post" action="/funnels/test-trigger" style="display:flex;gap:10px;flex-wrap:wrap;">
        <select name="trigger_event" class="select" style="width:230px;">
          <option value="meta_lead_ad">🎯 Meta Lead Ads</option>
          <option value="google_lead_ad">🔍 Google Ads</option>
          <option value="web_form_lead">📝 Formulario Web</option>
          <option value="shopify_abandoned_cart">🛍️ Carrito Abandonado Shopify</option>
          <option value="shopify_new_order">📦 Nuevo Pedido Shopify</option>
        </select>
        <input class="input" name="prospect_name" value="Andrea Gómez" required style="width:150px;">
        <input class="input" name="prospect_phone" value="+524421112233" style="width:150px;">
        <input class="input" name="prospect_email" value="andrea@ejemplo.com" style="width:180px;">
        <input class="input" name="context_data" value="Interesada en campaña Ads + Tienda Online" style="flex:1;min-width:190px;">
        <button type="submit" class="btn btn-emerald">Disparar Embudo</button>
      </form>
    </div>

    <div class="card">
      <h3 style="margin-top:0;font-size:16px;">➕ Crear Nuevo Embudo</h3>
      <form method="post" action="/funnels/create" style="display:flex;flex-direction:column;gap:10px;">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="funnel_name" placeholder="Nombre del embudo" required style="flex:1;min-width:220px;">
          <select name="trigger_event" class="select" style="width:260px;">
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
        <textarea class="textarea" name="step2_email_prompt" rows="2" placeholder="Paso 2 (Email HTML IA)..."></textarea>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" type="number" name="step3_delay_mins" value="1440" min="1" style="width:140px;">
          <input class="input" name="step3_wa_prompt" placeholder="Paso 3 (Follow-up WhatsApp final)..." style="flex:1;min-width:220px;">
        </div>
        <label style="font-size:13px;display:flex;align-items:center;gap:8px;"><input type="checkbox" name="step3_send_sms" value="1"> 📲 Activar SMS de rescate (Twilio) en Paso 3</label>
        <input class="input" name="step3_sms_prompt" maxlength="260" placeholder="Texto breve del SMS de rescate">
        <label style="font-size:13px;color:var(--muted);display:flex;align-items:center;gap:8px;"><input type="checkbox" name="sync_meta_retargeting" value="1" checked> Sincronizar con Público Personalizado Meta Ads</label>
        <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Guardar Embudo</button>
      </form>
    </div>

    <h3 style="font-size:16px;margin-bottom:12px;">📋 Tus Embudos</h3>
    {funnels_html}
    <div class="card"><h3 style="margin-top:0;font-size:16px;">⚡ Ejecuciones Recientes</h3>{runs_html}</div>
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
    await save_lead(tenant["tenant_id"], trigger_event, prospect_phone or prospect_email or "demo", prospect_name, trigger_event, context_data)
    await enqueue_funnel_runs_for_trigger(tenant["tenant_id"], trigger_event, prospect_name, prospect_phone, prospect_email, context_data)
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
    plan_info = PLAN_LIMITS.get(tenant.get("plan_tier", "trial"), PLAN_LIMITS["trial"])
    widget_code = f'<script src="{_base_url(request)}/widget.js?tenant={tenant["tenant_id"]}" async></script>'

    cards = ""
    for a in agents:
        ch_label, ch_bg, ch_fg = CHANNEL_BADGES.get(a["channel"], (a["channel"], "#334155", "#fff"))
        has_token = bool(a.get("access_token"))
        tok_badge = (
            '<span class="badge" style="background:rgba(16,185,129,0.14);color:#10b981;margin-left:6px;">🔐 Token AES-256 guardado</span>'
            if has_token
            else '<span class="badge" style="background:rgba(148,163,184,0.14);color:var(--muted);margin-left:6px;">Sin token propio</span>'
        )
        tok_placeholder = (
            "•••• Token guardado (déjalo vacío para conservar el actual)"
            if has_token
            else "Token permanente de Meta (opcional, cifrado AES-256)"
        )
        cards += f"""
        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
            <div>
              <span class="badge" style="background:{ch_bg};color:{ch_fg};">{html.escape(ch_label)}</span>
              <strong style="font-size:16px;margin-left:8px;">{html.escape(a['agent_name'])}</strong>
              <span style="font-size:12px;color:var(--muted);margin-left:8px;">({'🟢 Activo' if a['is_active'] else '⏸️ Pausado'} · ID: {html.escape(a['channel_account_id'] or 'Sin ID')})</span>
              {tok_badge}
            </div>
            <div style="display:flex;gap:6px;flex-wrap:wrap;">
              <button type="button" class="btn btn-primary" data-edit-agent="{a['id']}" style="padding:6px 12px;font-size:12px;">✏️ Editar</button>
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
                  <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Nombre del agente</label>
                  <input class="input" name="agent_name" value="{html.escape(a['agent_name'], quote=True)}" required maxlength="80">
                </div>
                <div style="flex:1;min-width:220px;">
                  <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Phone Number ID o Page/IG ID</label>
                  <input class="input" name="channel_account_id" value="{html.escape(a.get('channel_account_id') or '', quote=True)}" placeholder="Phone Number ID o Page/IG ID (opcional)" maxlength="60">
                </div>
              </div>
              <div>
                <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Token permanente de Meta (AES-256 · opcional)</label>
                <input class="input" type="password" name="access_token" autocomplete="new-password" placeholder="{html.escape(tok_placeholder, quote=True)}">
              </div>
              <div>
                <label style="font-size:11.5px;color:var(--muted);display:block;margin-bottom:4px;">Instrucciones comerciales</label>
                <textarea class="textarea" name="system_instructions" rows="3" required maxlength="2000">{html.escape(a['system_instructions'])}</textarea>
              </div>
              <div style="display:flex;gap:8px;flex-wrap:wrap;">
                <button type="submit" class="btn btn-emerald">Guardar Cambios</button>
                <button type="button" class="btn btn-ghost" data-cancel-agent="{a['id']}">Cancelar</button>
              </div>
            </form>
          </div>
        </div>
        """

    agents_js = """
    <script>
      (function() {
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

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;flex-wrap:wrap;gap:8px;">
      <h1 style="margin:0;font-size:24px;">🤖 Mis Agentes Autónomos</h1>
      <span class="badge" style="background:rgba(99,102,241,0.18);color:#818cf8;">{len(agents)} / {plan_info['max_agents']} agentes</span>
    </div>
    {_notice_box(saved, "ok")}{_notice_box(error, "err")}

    <div class="card">
      <h3 style="margin-top:0;font-size:16px;">➕ Crear Nuevo Agente</h3>
      <form method="post" action="/agents/create" style="display:flex;flex-direction:column;gap:10px;">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="agent_name" placeholder="Nombre del agente" required maxlength="80" style="flex:1;min-width:220px;">
          <select name="channel" class="select" style="width:240px;" required>
            <option value="whatsapp">🟢 WhatsApp Cloud API</option>
            <option value="email_agent">✉️ Agente Email</option>
            <option value="instagram">🟣 Instagram DM</option>
            <option value="messenger">🔵 Facebook Messenger</option>
            <option value="web_widget">🌐 Chat Web Embebido</option>
            <option value="meta_ads_copilot">📊 Copiloto Meta Ads</option>
          </select>
        </div>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="channel_account_id" placeholder="Phone Number ID o Page/IG ID (opcional)" maxlength="60" style="flex:1;min-width:220px;">
          <input class="input" type="password" name="access_token" placeholder="Token permanente de Meta (cifrado AES-256)" style="flex:1;min-width:220px;">
        </div>
        <textarea class="textarea" name="system_instructions" rows="3" required maxlength="2000" placeholder="Instrucciones comerciales del agente..."></textarea>
        <button type="submit" class="btn btn-emerald" style="align-self:flex-start;">Crear Agente</button>
      </form>
    </div>

    <div class="card" style="border-style:dashed;border-color:var(--cyan);">
      <div style="font-size:13px;font-weight:700;margin-bottom:6px;">🌐 Script de Chat Web IA</div>
      <code style="display:block;padding:10px;background:var(--card-2);border-radius:8px;color:var(--cyan);font-size:12px;overflow-x:auto;">{html.escape(widget_code)}</code>
    </div>
    {cards or "<p style='color:var(--muted);'>No tienes agentes creados todavía.</p>"}
    {agents_js}
    """
    return _shell(tenant, "agents", "Mis Agentes IA", body)


@app.post("/agents/create")
async def agents_create(
    request: Request,
    agent_name: str = Form(...),
    channel: str = Form(...),
    channel_account_id: str = Form(""),
    access_token: str = Form(""),
    system_instructions: str = Form(...),
    tenant: dict = Depends(require_permission("agents.manage")),
):
    verify_same_origin(request)
    existing = await list_tenant_agents(tenant["tenant_id"])
    plan_info = PLAN_LIMITS.get(tenant.get("plan_tier", "trial"), PLAN_LIMITS["trial"])
    if len(existing) >= plan_info["max_agents"]:
        return RedirectResponse(url="/agents?error=Límite+de+agentes+alcanzado+para+tu+plan", status_code=303)
    try:
        await create_agent(tenant["tenant_id"], agent_name, channel, channel_account_id, access_token, system_instructions)
    except asyncpg.UniqueViolationError:
        return RedirectResponse(
            url="/agents?error=Ese+Phone+Number+ID+o+cuenta+ya+está+asignado+a+otro+agente",
            status_code=303,
        )
    return RedirectResponse(url="/agents?saved=Agente+creado", status_code=303)


@app.post("/agents/update")
async def agents_update(
    request: Request,
    agent_id: int = Form(...),
    agent_name: str = Form(...),
    channel_account_id: str = Form(""),
    access_token: str = Form(""),
    system_instructions: str = Form(...),
    tenant: dict = Depends(require_permission("agents.manage")),
):
    verify_same_origin(request)
    if not agent_name.strip() or not system_instructions.strip():
        return RedirectResponse(
            url="/agents?error=El+nombre+y+las+instrucciones+comerciales+son+obligatorios",
            status_code=303,
        )
    try:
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
            "token_updated": bool(access_token.strip()),
        },
    )
    return RedirectResponse(url="/agents?saved=Agente+actualizado+correctamente", status_code=303)


@app.post("/agents/toggle")
async def agents_toggle(
    request: Request, agent_id: int = Form(...), tenant: dict = Depends(require_permission("agents.manage"))
):
    verify_same_origin(request)
    await toggle_agent_status(tenant["tenant_id"], agent_id)
    return RedirectResponse(url="/agents", status_code=303)


@app.post("/agents/delete")
async def agents_delete(
    request: Request, agent_id: int = Form(...), tenant: dict = Depends(require_permission("agents.manage"))
):
    verify_same_origin(request)
    await delete_agent(tenant["tenant_id"], agent_id)
    return RedirectResponse(url="/agents", status_code=303)


# --- Knowledge Base (Lectura todos; edición Dueño/Admin) ---
@app.get("/knowledge", response_class=HTMLResponse)
async def knowledge_page(tenant: dict = Depends(require_current_tenant)):
    can_edit = has_permission(tenant["user_role"], "knowledge.edit")
    docs = await get_knowledge_docs(tenant["tenant_id"])

    add_card = (
        """
        <div class="card">
          <h3 style="margin-top:0;font-size:16px;">➕ Añadir Documento o Política</h3>
          <form method="post" action="/knowledge/add" style="display:flex;flex-direction:column;gap:10px;">
            <input class="input" name="title" placeholder="Título (ej. Precios, Envíos, Garantías)" required maxlength="120">
            <textarea class="textarea" name="content" rows="4" placeholder="Escribe los detalles exactos..." required maxlength="4000"></textarea>
            <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Guardar en Memoria</button>
          </form>
        </div>
        """
        if can_edit
        else "<div class='badge' style='background:rgba(56,189,248,0.16);color:var(--cyan);margin-bottom:16px;'>Modo consulta — solo Dueño/Admin pueden editar</div>"
    )

    docs_html = ""
    for d in docs:
        del_btn = (
            f'<form method="post" action="/knowledge/delete" style="margin:0;"><input type="hidden" name="doc_id" value="{d["id"]}"><button type="submit" class="btn btn-danger">Borrar</button></form>'
            if can_edit
            else ""
        )
        docs_html += f"""
        <div class="card" style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;">
          <div><strong style="color:var(--cyan);font-size:15px;">{html.escape(d['title'])}</strong><p style="margin:6px 0 0;font-size:13px;color:var(--muted);">{html.escape(d['content'])}</p></div>
          {del_btn}
        </div>
        """

    body = f"""
    <h1 style="margin:0 0 8px;font-size:24px;">📚 Base de Conocimiento IA</h1>
    <p style="color:var(--muted);font-size:14px;margin-top:0;margin-bottom:22px;">Alimenta en tiempo real a todos tus agentes IA.</p>
    {add_card}{docs_html or "<p style='color:var(--muted);font-size:13px;'>Aún no hay documentos.</p>"}
    """
    return _shell(tenant, "knowledge", "Conocimiento IA", body)


@app.post("/knowledge/add")
async def knowledge_add(
    request: Request,
    title: str = Form(...),
    content: str = Form(...),
    tenant: dict = Depends(require_permission("knowledge.edit")),
):
    verify_same_origin(request)
    await add_knowledge_doc(tenant["tenant_id"], title, content)
    return RedirectResponse(url="/knowledge", status_code=303)


@app.post("/knowledge/delete")
async def knowledge_delete(
    request: Request, doc_id: int = Form(...), tenant: dict = Depends(require_permission("knowledge.edit"))
):
    verify_same_origin(request)
    await delete_knowledge_doc(tenant["tenant_id"], doc_id)
    return RedirectResponse(url="/knowledge", status_code=303)


# --- Settings: Integrations & Email Branding (SOLO Dueño) ---
@app.get("/settings", response_class=HTMLResponse)
async def settings_page(
    request: Request, saved: str = Query(""), tenant: dict = Depends(require_permission("settings.manage"))
):
    base_url = _base_url(request)
    shopify_webhook_url = f"{base_url}/webhooks/shopify/{tenant['tenant_id']}"
    leads_webhook_url = f"{base_url}/webhooks/leads/{tenant['tenant_id']}"
    lead_key = tenant.get("webhook_lead_key", "")

    body = f"""
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:8px;">
      <h1 style="margin:0;font-size:24px;">⚙️ Configuración e Integraciones</h1>
      <a href="/billing" class="btn btn-ghost">💳 Ir a Pagos y Suscripción</a>
    </div>
    <p style="color:var(--muted);font-size:14px;margin-top:0;margin-bottom:22px;">Exclusivo para el <strong>Dueño</strong>. Credenciales cifradas con AES-256.</p>
    {_notice_box(saved, "ok")}

    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:14px;">
        <h3 style="margin:0;">🎨 Diseño Visual de Correo Electrónico</h3>
        <a href="/settings/email-preview" target="_blank" rel="noopener" class="btn btn-ghost">👁️ Vista Previa HTML</a>
      </div>
      <form method="post" action="/settings/email-branding" style="display:flex;flex-direction:column;gap:12px;">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="email_logo_url" value="{html.escape(tenant.get('email_logo_url', ''))}" placeholder="URL HTTPS Logotipo" style="flex:1;min-width:240px;">
          <input type="color" name="email_brand_color" value="{html.escape(tenant.get('email_brand_color', '#6366f1'))}" style="width:48px;height:38px;border:1px solid var(--border);border-radius:8px;background:transparent;">
        </div>
        <input class="input" name="email_banner_url" value="{html.escape(tenant.get('email_banner_url', ''))}" placeholder="URL HTTPS Banner principal">
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <input class="input" name="email_cta_text" value="{html.escape(tenant.get('email_cta_text', ''))}" placeholder="Texto del botón CTA" style="flex:1;min-width:200px;">
          <input class="input" name="email_cta_url" value="{html.escape(tenant.get('email_cta_url', ''))}" placeholder="Enlace HTTPS del botón" style="flex:1;min-width:220px;">
        </div>
        <textarea class="textarea" name="email_signature" rows="2" placeholder="Firma comercial">{html.escape(tenant.get('email_signature', ''))}</textarea>
        <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Guardar Diseño</button>
      </form>
      <hr style="border-color:var(--border);margin:16px 0;">
      <form method="post" action="/settings/test-email" style="display:flex;gap:8px;flex-wrap:wrap;">
        <input class="input" type="email" name="test_email" value="{html.escape(tenant['user_email'])}" required style="max-width:280px;">
        <button type="submit" class="btn btn-ghost">📨 Enviar Correo de Prueba</button>
      </form>
    </div>

    <div class="card" style="border-style:dashed;border-color:var(--cyan);">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
        <h3 style="margin:0;">🎯 Webhooks Google Ads y Formularios Web</h3>
        <form method="post" action="/settings/rotate-lead-key" style="margin:0;"><button type="submit" class="btn btn-ghost" style="font-size:12px;">🔁 Rotar llave</button></form>
      </div>
      <div style="font-size:12px;display:grid;gap:6px;margin-top:10px;">
        <div><strong>URL Webhook:</strong> <code style="color:var(--cyan);">{html.escape(leads_webhook_url)}</code></div>
        <div><strong>API / Google Key:</strong> <code style="color:#10b981;">{html.escape(lead_key)}</code></div>
        <div><strong>URL directa:</strong> <code style="color:var(--muted);word-break:break-all;">{html.escape(leads_webhook_url)}?key={html.escape(lead_key)}</code></div>
      </div>
    </div>

    <form method="post" action="/settings" class="card" style="display:flex;flex-direction:column;gap:14px;">
      <h3 style="margin:0;">🏢 Empresa y Escalado</h3>
      <input class="input" name="company_name" value="{html.escape(tenant['company_name'])}" required>
      <input class="input" name="website" value="{html.escape(tenant.get('website', ''))}" placeholder="Sitio web">
      <input class="input" name="call_slots" value="{html.escape(tenant.get('call_slots', ''))}" required>
      <textarea class="textarea" name="escalation_rules" rows="2" required>{html.escape(tenant.get('escalation_rules', ''))}</textarea>
      <input class="input" name="human_agent_phone" value="{html.escape(tenant.get('human_agent_phone', ''))}" placeholder="WhatsApp supervisor">

      <hr style="border-color:var(--border);width:100%;">
      <h3 style="margin:0;">🛍️ Shopify</h3>
      <div style="font-size:12px;color:var(--cyan);">URL Webhook: <code>{html.escape(shopify_webhook_url)}</code></div>
      <input class="input" name="shopify_domain" value="{html.escape(tenant.get('shopify_domain', ''))}" placeholder="mitienda.myshopify.com">
      <input class="input" type="password" name="new_shopify_token" placeholder="{'•••• Guardado' if tenant.get('shopify_access_token') else 'Shopify Admin Token'}">
      <input class="input" type="password" name="new_shopify_secret" placeholder="{'•••• Guardado' if tenant.get('shopify_webhook_secret') else 'Shopify Webhook Secret'}">

      <hr style="border-color:var(--border);width:100%;">
      <h3 style="margin:0;">📊 Meta Ads</h3>
      <input class="input" name="meta_ad_account_id" value="{html.escape(tenant.get('meta_ad_account_id', ''))}" placeholder="act_123456789">
      <input class="input" name="meta_audience_id" value="{html.escape(tenant.get('meta_audience_id', ''))}" placeholder="Custom Audience ID">
      <input class="input" type="password" name="new_ads_token" placeholder="{'•••• Guardado' if tenant.get('ads_access_token') else 'Meta Marketing Token'}">

      <hr style="border-color:var(--border);width:100%;">
      <h3 style="margin:0;">📲 SMS Twilio</h3>
      <div style="display:flex;gap:10px;flex-wrap:wrap;">
        <input class="input" name="twilio_account_sid" value="{html.escape(tenant.get('twilio_account_sid', ''))}" placeholder="Twilio Account SID" style="flex:1;min-width:220px;">
        <input class="input" name="twilio_from_number" value="{html.escape(tenant.get('twilio_from_number', ''))}" placeholder="+52..." style="width:200px;">
      </div>
      <input class="input" type="password" name="new_twilio_token" placeholder="{'•••• Guardado' if tenant.get('twilio_auth_token') else 'Twilio Auth Token'}">

      <hr style="border-color:var(--border);width:100%;">
      <h3 style="margin:0;">✉️ SMTP</h3>
      <div style="display:flex;gap:10px;flex-wrap:wrap;">
        <input class="input" name="smtp_host" value="{html.escape(tenant.get('smtp_host', ''))}" placeholder="smtp.gmail.com" style="flex:1;min-width:200px;">
        <input class="input" type="number" name="smtp_port" value="{tenant.get('smtp_port', 587)}" style="width:110px;">
      </div>
      <input class="input" name="smtp_user" value="{html.escape(tenant.get('smtp_user', ''))}" placeholder="Usuario SMTP">
      <input class="input" type="password" name="new_smtp_pass" placeholder="{'•••• Guardado' if tenant.get('smtp_password') else 'Contraseña / App Password SMTP'}">

      <button type="submit" class="btn btn-emerald" style="align-self:flex-start;">Guardar Integraciones</button>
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


@app.post("/settings")
async def settings_save(
    request: Request,
    company_name: str = Form(...),
    website: str = Form(""),
    call_slots: str = Form(...),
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
      const btn = document.createElement("button");
      btn.textContent = "💬 Chat IA";
      Object.assign(btn.style, {{position:"fixed",bottom:"20px",right:"20px",zIndex:"99999",background:"linear-gradient(135deg,#6366f1,#8b5cf6)",color:"#fff",border:"none",borderRadius:"999px",padding:"13px 20px",fontWeight:"bold",cursor:"pointer",boxShadow:"0 6px 20px rgba(99,102,241,0.4)"}});
      const box = document.createElement("div");
      Object.assign(box.style, {{display:"none",position:"fixed",bottom:"80px",right:"20px",width:"330px",height:"420px",zIndex:"99999",background:"#0b1120",color:"#fff",borderRadius:"16px",border:"1px solid #1e293b",flexDirection:"column",overflow:"hidden",fontFamily:"system-ui,sans-serif",boxShadow:"0 14px 35px rgba(0,0,0,0.5)"}});
      box.innerHTML = '<div style="padding:14px;background:#111827;border-bottom:1px solid #1e293b;font-weight:bold;font-size:14px;">⚡ Asistente Virtual</div><div id="saas-msgs" style="flex:1;padding:12px;overflow-y:auto;font-size:13px;"></div><form id="saas-form" style="display:flex;border-top:1px solid #1e293b;"><input id="saas-inp" placeholder="Escribe tu consulta..." style="flex:1;padding:12px;border:none;background:#090d16;color:#fff;outline:none;"><button style="background:#10b981;color:#fff;border:none;padding:0 16px;font-weight:bold;cursor:pointer;">Enviar</button></form>';
      document.body.appendChild(btn); document.body.appendChild(box);
      const msgs = box.querySelector("#saas-msgs");
      function addMsg(content, isUser) {{
        const row = document.createElement("div");
        row.style.margin = "6px 0"; row.style.textAlign = isUser ? "right" : "left";
        const span = document.createElement("span");
        span.textContent = content;
        span.style.background = isUser ? "#6366f1" : "#1e293b";
        span.style.padding = "7px 11px"; span.style.borderRadius = "10px"; span.style.display = "inline-block";
        row.appendChild(span); msgs.appendChild(row); msgs.scrollTop = msgs.scrollHeight;
      }}
      btn.onclick = () => {{ box.style.display = box.style.display === "none" ? "flex" : "none"; }};
      box.querySelector("#saas-form").onsubmit = async (e) => {{
        e.preventDefault();
        const inp = box.querySelector("#saas-inp");
        const txt = inp.value.trim(); if (!txt) return;
        inp.value = ""; addMsg(txt, true);
        const res = await fetch(API, {{method:"POST",headers:{{"Content-Type":"application/json"}},body:JSON.stringify({{tenant_id:TENANT,visitor_id:vid,text:txt}})}});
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

    origin = request.headers.get("origin") or request.headers.get("referer") or ""
    if not is_widget_origin_allowed(origin, tenant.get("allowed_widget_origins", "")):
        raise HTTPException(status_code=403, detail="Origin not allowed for this widget")

    ip = _get_client_ip(request)
    ok_rl, _ = await check_rate_limit(f"widget:{tid}:{ip}", max_requests=15, window_seconds=60)
    if not ok_rl:
        raise HTTPException(status_code=429, detail="Demasiados mensajes. Intenta en un minuto.")

    decision = await process_incoming_message(
        user_phone=req.visitor_id.strip()[:40],
        customer_name=req.visitor_name.strip()[:60],
        text=req.text.strip()[:MAX_MESSAGE_CHARS],
        channel="web_widget",
        tenant_id_override=tid,
    )
    return {"reply_text": decision.reply_text, "escalated": decision.escalate_to_human}