import html

SAAS_CSS = """
<style>
  :root {
    --bg: #070b14;
    --bg-elev: #0c1222;
    --surface: #0b1120;
    --card: #111827;
    --card-2: #090e1a;
    --border: rgba(148, 163, 184, 0.16);
    --border-strong: rgba(99, 102, 241, 0.45);
    --primary: #6366f1;
    --primary-2: #8b5cf6;
    --accent: #10b981;
    --cyan: #38bdf8;
    --danger: #ef4444;
    --text: #f8fafc;
    --muted: #94a3b8;
    --bubble-in: #1e293b;
    --bubble-in-text: #f8fafc;
    --bubble-out: linear-gradient(135deg, #4f46e5, #6366f1);
    --shadow-sm: 0 2px 10px rgba(0, 0, 0, 0.25);
    --shadow-md: 0 12px 32px rgba(0, 0, 0, 0.32);
  }
  html[data-theme="light"] {
    --bg: #f4f6fb;
    --bg-elev: #ffffff;
    --surface: #0f172a;
    --card: #ffffff;
    --card-2: #f8fafc;
    --border: #e2e8f0;
    --border-strong: #818cf8;
    --primary: #4f46e5;
    --primary-2: #6366f1;
    --accent: #059669;
    --cyan: #0284c7;
    --text: #0f172a;
    --muted: #64748b;
    --bubble-in: #f1f5f9;
    --bubble-in-text: #0f172a;
    --bubble-out: linear-gradient(135deg, #4f46e5, #6366f1);
    --shadow-sm: 0 1px 3px rgba(15, 23, 42, 0.06);
    --shadow-md: 0 10px 26px rgba(15, 23, 42, 0.08);
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
    line-height: 1.5;
    -webkit-font-smoothing: antialiased;
  }
  a { color: inherit; }
  .btn {
    display: inline-flex; align-items: center; justify-content: center; gap: 7px;
    padding: 9px 16px; border-radius: 10px; font-weight: 600; font-size: 13px;
    text-decoration: none; border: 1px solid transparent; cursor: pointer;
    transition: transform 0.14s ease, box-shadow 0.14s ease, background 0.14s ease;
    white-space: nowrap;
  }
  .btn:hover { transform: translateY(-1px); }
  .btn-primary {
    background: linear-gradient(135deg, var(--primary), var(--primary-2));
    color: #fff; box-shadow: 0 4px 14px rgba(99, 102, 241, 0.35);
  }
  .btn-emerald {
    background: linear-gradient(135deg, #10b981, #059669);
    color: #fff; box-shadow: 0 4px 12px rgba(16, 185, 129, 0.25);
  }
  .btn-ghost {
    background: transparent; color: var(--text); border-color: var(--border);
  }
  .btn-ghost:hover { background: rgba(148, 163, 184, 0.1); }
  .btn-danger {
    background: rgba(239, 68, 68, 0.12); color: #ef4444;
    border-color: rgba(239, 68, 68, 0.3); padding: 6px 12px; font-size: 12px;
  }
  .input, .select, .textarea {
    width: 100%; padding: 10px 13px; border-radius: 10px;
    border: 1px solid var(--border); background: var(--card-2); color: var(--text);
    font-size: 13.5px; font-family: inherit; outline: none;
    transition: border-color 0.14s ease, box-shadow 0.14s ease;
  }
  .input:focus, .select:focus, .textarea:focus {
    border-color: var(--primary); box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.18);
  }
  .card {
    background: var(--card); border: 1px solid var(--border);
    border-radius: 16px; padding: 20px; margin-bottom: 18px;
    box-shadow: var(--shadow-sm);
  }
  .badge {
    display: inline-flex; align-items: center; gap: 5px;
    padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700;
  }

  /* App Shell */
  .app-shell { display: flex; min-height: 100vh; }
  .sidebar {
    width: 256px; flex-shrink: 0; background: var(--surface); color: #f8fafc;
    border-right: 1px solid rgba(148, 163, 184, 0.14);
    padding: 20px 14px; display: flex; flex-direction: column; justify-content: space-between;
    position: sticky; top: 0; height: 100vh;
  }
  .side-brand {
    display: flex; align-items: center; gap: 10px;
    padding: 4px 8px 18px; border-bottom: 1px solid rgba(148, 163, 184, 0.14); margin-bottom: 16px;
  }
  .side-mark {
    width: 34px; height: 34px; border-radius: 10px; flex-shrink: 0;
    background: linear-gradient(135deg, #6366f1, #10b981);
    display: grid; place-items: center; font-weight: 800; color: #fff;
  }
  .nav-group-lbl {
    font-size: 10px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.08em;
    color: #64748b; padding: 0 12px 8px;
  }
  .nav-item {
    display: flex; align-items: center; gap: 10px; padding: 10px 12px;
    border-radius: 10px; text-decoration: none; font-size: 13.5px; font-weight: 600;
    color: #94a3b8; margin-bottom: 4px; transition: 0.14s ease;
  }
  .nav-item svg { width: 17px; height: 17px; flex-shrink: 0; }
  .nav-item:hover { background: rgba(255, 255, 255, 0.06); color: #f8fafc; }
  .nav-item.active {
    background: rgba(99, 102, 241, 0.22); color: #e0e7ff;
    box-shadow: inset 3px 0 0 #818cf8;
  }
  .side-foot {
    border-top: 1px solid rgba(148, 163, 184, 0.14); padding-top: 12px;
    display: grid; gap: 8px;
  }
  .side-btn {
    width: 100%; display: flex; align-items: center; gap: 9px;
    padding: 9px 12px; border-radius: 10px; font-size: 13px; font-weight: 600;
    background: rgba(255, 255, 255, 0.05); color: #cbd5e1;
    border: 1px solid rgba(148, 163, 184, 0.14); cursor: pointer;
  }
  .side-btn:hover { background: rgba(255, 255, 255, 0.1); color: #fff; }
  .main-content { flex: 1; min-width: 0; padding: 26px 32px; max-width: 1360px; }

  /* KPI Strip */
  .kpi-grid {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
    gap: 14px; margin-bottom: 20px;
  }
  .kpi-card {
    background: var(--card); border: 1px solid var(--border);
    border-radius: 14px; padding: 16px 18px; box-shadow: var(--shadow-sm);
  }
  .kpi-lbl { font-size: 12px; color: var(--muted); font-weight: 600; }
  .kpi-val { font-size: 28px; font-weight: 800; letter-spacing: -0.02em; margin-top: 2px; }

  /* Richpanel-style 3-column Inbox */
  .inbox-shell {
    display: grid; grid-template-columns: 290px minmax(0, 1fr) 290px;
    background: var(--card); border: 1px solid var(--border);
    border-radius: 16px; overflow: hidden; box-shadow: var(--shadow-md);
    min-height: 580px;
  }
  .ibx-col { display: flex; flex-direction: column; min-height: 0; }
  .ibx-list-col { border-right: 1px solid var(--border); background: var(--card-2); }
  .ibx-ctx-col { border-left: 1px solid var(--border); background: var(--card-2); padding: 16px; overflow-y: auto; }
  .ibx-list-head { padding: 12px; border-bottom: 1px solid var(--border); display: grid; gap: 8px; }
  .filter-pills { display: flex; gap: 5px; flex-wrap: wrap; }
  .fpill {
    background: transparent; border: 1px solid var(--border); color: var(--muted);
    padding: 3px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; cursor: pointer;
  }
  .fpill.active { background: var(--primary); border-color: var(--primary); color: #fff; }
  .conv-scroll { overflow-y: auto; max-height: 560px; }
  .conv-row {
    width: 100%; text-align: left; background: transparent; border: none;
    border-bottom: 1px solid var(--border); padding: 13px 14px;
    display: flex; gap: 10px; align-items: flex-start; cursor: pointer; color: var(--text);
    transition: background 0.12s ease;
  }
  .conv-row:hover { background: rgba(99, 102, 241, 0.06); }
  .conv-row.active {
    background: rgba(99, 102, 241, 0.13);
    box-shadow: inset 3px 0 0 var(--primary);
  }
  .avatar {
    width: 34px; height: 34px; border-radius: 10px; flex-shrink: 0;
    background: linear-gradient(135deg, #4f46e5, #06b6d4); color: #fff;
    display: grid; place-items: center; font-weight: 800; font-size: 13px;
  }
  .conv-meta { flex: 1; min-width: 0; }
  .conv-top { display: flex; justify-content: space-between; gap: 6px; align-items: center; font-size: 13px; }
  .conv-preview {
    font-size: 12px; color: var(--muted); margin-top: 3px;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .thread-pane { display: none; flex-direction: column; height: 100%; }
  .thread-pane.active { display: flex; }
  .thread-head {
    padding: 14px 18px; border-bottom: 1px solid var(--border);
    display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap;
    background: var(--card);
  }
  .thread-msgs {
    flex: 1; overflow-y: auto; max-height: 440px; padding: 18px;
    display: flex; flex-direction: column; gap: 10px;
  }
  .bubble-wrap { display: flex; flex-direction: column; max-width: 78%; }
  .bubble-wrap.in { align-self: flex-start; }
  .bubble-wrap.out { align-self: flex-end; align-items: flex-end; }
  .bubble-meta { font-size: 11px; color: var(--muted); margin-bottom: 3px; }
  .bubble {
    padding: 10px 14px; border-radius: 14px; font-size: 13.5px; line-height: 1.48;
    word-wrap: break-word;
  }
  .bubble-wrap.in .bubble { background: var(--bubble-in); color: var(--bubble-in-text); border-bottom-left-radius: 4px; }
  .bubble-wrap.out .bubble { background: var(--bubble-out); color: #fff; border-bottom-right-radius: 4px; }
  .composer {
    padding: 12px 16px; border-top: 1px solid var(--border);
    background: var(--card); display: flex; gap: 8px; align-items: center;
  }
  .ctx-pane { display: none; }
  .ctx-pane.active { display: grid; gap: 14px; }
  .ctx-box {
    background: var(--card); border: 1px solid var(--border);
    border-radius: 12px; padding: 12px 14px; font-size: 12.5px;
  }
  .ctx-title {
    font-size: 11px; font-weight: 800; text-transform: uppercase; letter-spacing: 0.06em;
    color: var(--muted); margin-bottom: 8px;
  }
  .sim-panel { display: none; }
  .sim-panel.open { display: block; }

  @media (max-width: 1120px) {
    .inbox-shell { grid-template-columns: 260px minmax(0, 1fr); }
    .ibx-ctx-col { grid-column: 1 / -1; border-left: none; border-top: 1px solid var(--border); }
  }
  @media (max-width: 820px) {
    .app-shell { flex-direction: column; }
    .sidebar { width: 100%; height: auto; position: static; padding: 14px; }
    .main-content { padding: 16px; }
    .inbox-shell { grid-template-columns: 1fr; }
    .ibx-list-col { border-right: none; border-bottom: 1px solid var(--border); max-height: 280px; }
  }
</style>
"""

THEME_INIT_SCRIPT = """
<script>
  (function() {
    try {
      var saved = localStorage.getItem("saas_theme");
      if (saved === "light") document.documentElement.setAttribute("data-theme", "light");
    } catch (e) {}
  })();
</script>
"""

THEME_TOGGLE_SCRIPT = """
<script>
  (function() {
    var btn = document.getElementById("themeToggle");
    if (!btn) return;
    function syncLabel() {
      var isLight = document.documentElement.getAttribute("data-theme") === "light";
      btn.innerHTML = isLight ? "🌙 Modo Oscuro" : "☀️ Modo Claro";
    }
    syncLabel();
    btn.addEventListener("click", function() {
      var isLight = document.documentElement.getAttribute("data-theme") === "light";
      if (isLight) {
        document.documentElement.removeAttribute("data-theme");
        localStorage.setItem("saas_theme", "dark");
      } else {
        document.documentElement.setAttribute("data-theme", "light");
        localStorage.setItem("saas_theme", "light");
      }
      syncLabel();
    });
  })();
</script>
"""

NAV_ICONS = {
    "inbox": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',
    "funnels": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/></svg>',
    "agents": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="10" rx="2"/><circle cx="12" cy="5" r="2"/><path d="M12 7v4"/><line x1="8" y1="16" x2="8.01" y2="16"/><line x1="16" y1="16" x2="16.01" y2="16"/></svg>',
    "knowledge": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>',
    "settings": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>',
}


def render_landing_page() -> str:
    """Compact fallback portal page on the API domain when the main landing lives separately."""
    return f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
      <meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
      <title>Algorithm Funnel AI — Acceso a Plataforma</title>
      {SAAS_CSS}
    </head>
    <body style="min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px;background:radial-gradient(circle at 50% 0%,rgba(99,102,241,0.22),transparent 55%),var(--bg);">
      <div class="card" style="max-width:480px;width:100%;text-align:center;padding:38px 32px;">
        <div class="side-mark" style="margin:0 auto 16px;width:48px;height:48px;font-size:20px;">⚡</div>
        <h1 style="margin:0 0 8px;font-size:26px;">Algorithm Funnel AI</h1>
        <p style="color:var(--muted);font-size:14px;margin:0 0 26px;">
          Plataforma SaaS omnicanal para WhatsApp, Instagram, Messenger, Shopify, Email IA y Meta Ads.
        </p>
        <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;">
          <a href="/login" class="btn btn-primary" style="min-width:160px;">Iniciar Sesión</a>
          <a href="/signup" class="btn btn-ghost" style="min-width:160px;">Crear Cuenta</a>
        </div>
      </div>
    </body>
    </html>
    """


def render_app_shell(
    company: str, email: str, active: str, page_title: str, body_html: str
) -> str:
    def nav(href: str, label: str, key: str) -> str:
        cls = "nav-item active" if active == key else "nav-item"
        return f'<a href="{href}" class="{cls}">{NAV_ICONS[key]}<span>{label}</span></a>'

    return f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
      <meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
      <title>{html.escape(page_title)} — {html.escape(company)}</title>
      {THEME_INIT_SCRIPT}
      {SAAS_CSS}
    </head>
    <body>
      <div class="app-shell">
        <aside class="sidebar">
          <div>
            <div class="side-brand">
              <div class="side-mark">⚡</div>
              <div style="overflow:hidden;">
                <div style="font-weight:700;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">{html.escape(company)}</div>
                <div style="font-size:11px;color:#94a3b8;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">{html.escape(email)}</div>
              </div>
            </div>
            <div class="nav-group-lbl">Operación</div>
            {nav('/inbox', 'Inbox & CRM', 'inbox')}
            {nav('/funnels', 'Embudos de Venta IA', 'funnels')}
            {nav('/agents', 'Mis Agentes IA', 'agents')}
            <div class="nav-group-lbl" style="margin-top:14px;">Configuración</div>
            {nav('/knowledge', 'Base de Conocimiento', 'knowledge')}
            {nav('/settings', 'Shopify, Ads & SMTP', 'settings')}
          </div>
          <div class="side-foot">
            <button type="button" id="themeToggle" class="side-btn">☀️ Modo Claro</button>
            <form method="post" action="/logout" style="margin:0;">
              <button type="submit" class="side-btn">↪ Cerrar Sesión</button>
            </form>
          </div>
        </aside>
        <main class="main-content">
          {body_html}
        </main>
      </div>
      {THEME_TOGGLE_SCRIPT}
    </body>
    </html>
    """