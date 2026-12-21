import html
from app.auth_helpers import safe_avatar_src
from app.config import FREE_TRIAL_DAYS
from app.core.permissions import has_permission, normalize_role

THEME_INIT_SCRIPT = """
<script>
  (function() {
    try {
      var saved = localStorage.getItem("af_theme") || "dark";
      document.documentElement.setAttribute("data-theme", saved);
    } catch (e) {}
  })();
</script>
"""

THEME_TOGGLE_SCRIPT = """
<script>
  (function() {
    var btn = document.getElementById("themeToggleBtn");
    function paint() {
      var cur = document.documentElement.getAttribute("data-theme") || "dark";
      if (btn) btn.textContent = cur === "light" ? "🌙 Modo Oscuro" : "☀️ Modo Claro";
    }
    if (btn) {
      btn.addEventListener("click", function() {
        var cur = document.documentElement.getAttribute("data-theme") || "dark";
        var next = cur === "light" ? "dark" : "light";
        document.documentElement.setAttribute("data-theme", next);
        try { localStorage.setItem("af_theme", next); } catch (e) {}
        paint();
      });
      paint();
    }
  })();
</script>
"""

NAV_ICONS = {
    "inbox": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',
    "crm": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="5" height="18" rx="1"/><rect x="10" y="3" width="5" height="12" rx="1"/><rect x="17" y="3" width="5" height="15" rx="1"/></svg>',
    "orders": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>',
    "inventory": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" y1="22.08" x2="12" y2="12"/></svg>',
    "funnels": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/></svg>',
    "agents": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="11" width="18" height="10" rx="2"/><circle cx="12" cy="5" r="2"/><path d="M12 7v4"/><line x1="8" y1="16" x2="8" y2="16"/><line x1="16" y1="16" x2="16" y2="16"/></svg>',
    "knowledge": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>',
    "team": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>',
    "billing": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="1" y="4" width="22" height="16" rx="2" ry="2"/><line x1="1" y1="10" x2="23" y2="10"/></svg>',
    "settings": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>',
    "account": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>',
}

SAAS_CSS = """
<style>
  :root {
    --bg: #070b14;
    --sidebar: #0b1120;
    --card: #10182b;
    --card-2: #0a101f;
    --border: rgba(148, 163, 184, 0.16);
    --text: #f8fafc;
    --muted: #94a3b8;
    --primary: #6366f1;
    --primary-2: #8b5cf6;
    --accent: #10b981;
    --cyan: #38bdf8;
    --danger: #ef4444;
    --shadow: 0 12px 32px rgba(0, 0, 0, 0.35);
  }
  [data-theme="light"] {
    --bg: #f1f5f9;
    --sidebar: #ffffff;
    --card: #ffffff;
    --card-2: #f8fafc;
    --border: #e2e8f0;
    --text: #0f172a;
    --muted: #64748b;
    --primary: #4f46e5;
    --primary-2: #7c3aed;
    --accent: #059669;
    --cyan: #0284c7;
    --shadow: 0 8px 24px rgba(15, 23, 42, 0.06);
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

  .app-shell { display: flex; min-height: 100vh; }
  .sidebar {
    width: 256px; flex-shrink: 0;
    background: var(--sidebar);
    border-right: 1px solid var(--border);
    padding: 18px 14px;
    display: flex; flex-direction: column; gap: 14px;
    position: sticky; top: 0; height: 100vh; overflow-y: auto;
  }
  .sb-brand { display: flex; align-items: center; gap: 10px; padding: 4px 6px; }
  .sb-logo {
    width: 36px; height: 36px; border-radius: 10px; flex-shrink: 0;
    background: linear-gradient(135deg, var(--primary), var(--accent));
    color: #fff; font-weight: 800; font-size: 14px;
    display: grid; place-items: center; overflow: hidden;
  }
  .sb-logo img { width: 100%; height: 100%; object-fit: cover; display: block; }
  .sb-company { font-weight: 800; font-size: 14px; line-height: 1.2; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sb-sub { font-size: 11px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

  .sb-sec { font-size: 10.5px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.08em; color: var(--muted); padding: 8px 10px 4px; }
  .sb-nav { display: flex; flex-direction: column; gap: 3px; }
  .sb-link {
    display: flex; align-items: center; gap: 10px;
    padding: 9px 11px; border-radius: 10px; font-size: 13.5px; font-weight: 500;
    color: var(--muted); text-decoration: none; transition: background .15s, color .15s;
  }
  .sb-link:hover { background: rgba(99, 102, 241, 0.1); color: var(--text); }
  .sb-link.active { background: rgba(99, 102, 241, 0.18); color: var(--text); font-weight: 700; border: 1px solid rgba(99, 102, 241, 0.35); }

  .sb-foot { margin-top: auto; display: flex; flex-direction: column; gap: 8px; padding-top: 12px; border-top: 1px solid var(--border); }
  .sb-profile {
    display: flex; align-items: center; gap: 10px; padding: 8px; border-radius: 11px;
    background: var(--card-2); border: 1px solid var(--border); text-decoration: none;
  }
  .sb-profile:hover { border-color: var(--primary); }
  .avatar-img { width: 34px; height: 34px; border-radius: 50%; object-fit: cover; flex-shrink: 0; border: 1px solid var(--border); }
  .avatar {
    width: 34px; height: 34px; border-radius: 50%; flex-shrink: 0;
    background: linear-gradient(135deg, var(--primary), var(--primary-2));
    color: #fff; font-weight: 700; font-size: 13px; display: grid; place-items: center; overflow: hidden;
  }
  .avatar.lg { width: 72px; height: 72px; font-size: 26px; }
  .avatar-img.lg { width: 72px; height: 72px; }
  .role-pill {
    display: inline-block; padding: 1px 7px; border-radius: 999px; font-size: 10px; font-weight: 700;
    margin-top: 2px;
  }
  .role-owner { background: rgba(245, 158, 11, 0.18); color: #f59e0b; border: 1px solid rgba(245, 158, 11, 0.35); }
  .role-admin { background: rgba(139, 92, 246, 0.18); color: #a78bfa; border: 1px solid rgba(139, 92, 246, 0.38); }
  .role-agent { background: rgba(56, 189, 248, 0.16); color: var(--cyan); border: 1px solid rgba(56, 189, 248, 0.35); }

  .main-pane { flex: 1; padding: 26px 30px; min-width: 0; max-width: 1400px; }

  .card {
    background: var(--card); border: 1px solid var(--border);
    border-radius: 16px; padding: 22px; margin-bottom: 18px; box-shadow: var(--shadow);
  }
  .input, .select, .textarea {
    background: var(--card-2); color: var(--text);
    border: 1px solid var(--border); border-radius: 10px;
    padding: 10px 12px; font-size: 13.5px; font-family: inherit; outline: none; width: 100%;
  }
  .input:focus, .select:focus, .textarea:focus { border-color: var(--primary); }

  .btn {
    display: inline-flex; align-items: center; justify-content: center; gap: 7px;
    padding: 9px 15px; border-radius: 10px; font-weight: 600; font-size: 13px;
    border: 1px solid transparent; cursor: pointer; text-decoration: none; font-family: inherit;
    transition: opacity .15s, transform .12s;
  }
  .btn:hover { opacity: 0.93; transform: translateY(-1px); }
  .btn-primary { background: linear-gradient(135deg, var(--primary), var(--primary-2)); color: #fff; }
  .btn-emerald { background: linear-gradient(135deg, #10b981, #059669); color: #fff; }
  .btn-ghost { background: var(--card-2); border-color: var(--border); color: var(--text); }
  .btn-danger { background: rgba(239, 68, 68, 0.14); border-color: rgba(239, 68, 68, 0.35); color: #f87171; padding: 6px 11px; font-size: 12px; }
  .badge { display: inline-flex; align-items: center; gap: 5px; padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700; }

  .kpi-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 18px; }
  .kpi-card { background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 15px 18px; }
  .kpi-lbl { font-size: 12px; color: var(--muted); font-weight: 600; }
  .kpi-val { font-size: 26px; font-weight: 800; margin-top: 4px; }

  .pw-rules { display: flex; flex-wrap: wrap; gap: 6px; margin-top: -4px; margin-bottom: 4px; }
  .pw-rules span {
    font-size: 11px; padding: 3px 8px; border-radius: 999px;
    background: var(--card-2); border: 1px solid var(--border); color: var(--muted);
  }
  .pw-rules span.ok { background: rgba(16, 185, 129, 0.16); border-color: rgba(16, 185, 129, 0.45); color: var(--accent); font-weight: 700; }

  .sim-panel { display: none; }
  .sim-panel.open { display: block; }
  .inbox-shell {
    display: grid; grid-template-columns: 290px 1fr 270px; gap: 12px;
    height: calc(100vh - 210px); min-height: 520px;
  }
  .ibx-col { background: var(--card); border: 1px solid var(--border); border-radius: 15px; display: flex; flex-direction: column; overflow: hidden; }
  .ibx-list-head { padding: 11px; border-bottom: 1px solid var(--border); display: flex; flex-direction: column; gap: 8px; }
  .filter-pills { display: flex; gap: 4px; flex-wrap: wrap; }
  .fpill {
    background: var(--card-2); border: 1px solid var(--border); color: var(--muted);
    padding: 3px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; cursor: pointer;
  }
  .fpill.active { background: var(--primary); border-color: var(--primary); color: #fff; }
  .conv-scroll { flex: 1; overflow-y: auto; padding: 6px; display: flex; flex-direction: column; gap: 4px; }
  .conv-row {
    width: 100%; background: transparent; border: 1px solid transparent; border-radius: 10px;
    padding: 9px; display: flex; gap: 9px; text-align: left; color: var(--text); cursor: pointer;
  }
  .conv-row:hover { background: var(--card-2); }
  .conv-row.active { background: rgba(99, 102, 241, 0.14); border-color: rgba(99, 102, 241, 0.4); }
  .conv-meta { flex: 1; min-width: 0; }
  .conv-top { display: flex; justify-content: space-between; align-items: center; gap: 6px; font-size: 13px; }
  .conv-preview { font-size: 11.5px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; margin-top: 3px; }

  .thread-pane { display: none; flex-direction: column; height: 100%; }
  .thread-pane.active { display: flex; }
  .thread-head { padding: 12px 15px; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
  .thread-msgs { flex: 1; overflow-y: auto; padding: 14px; display: flex; flex-direction: column; gap: 10px; }
  .bubble-wrap { display: flex; flex-direction: column; max-width: 82%; }
  .bubble-wrap.in { align-self: flex-start; }
  .bubble-wrap.out { align-self: flex-end; align-items: flex-end; }
  .bubble-meta { font-size: 10.5px; color: var(--muted); margin-bottom: 2px; }
  .bubble { padding: 9px 12px; border-radius: 12px; font-size: 13px; white-space: pre-wrap; word-break: break-word; }
  .bubble-wrap.in .bubble { background: var(--card-2); border: 1px solid var(--border); }
  .bubble-wrap.out .bubble { background: linear-gradient(135deg, var(--primary), var(--primary-2)); color: #fff; }
  .composer { padding: 10px; border-top: 1px solid var(--border); display: flex; gap: 8px; }

  .ctx-pane { display: none; flex-direction: column; gap: 10px; padding: 12px; overflow-y: auto; height: 100%; }
  .ctx-pane.active { display: flex; }
  .ctx-box { background: var(--card-2); border: 1px solid var(--border); border-radius: 12px; padding: 12px; font-size: 12.5px; }
  .ctx-title { font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); margin-bottom: 8px; }

  .lead-card {
    display: block; width: 100%; text-align: left; font-family: inherit; color: var(--text);
    background: var(--card); border: 1px solid var(--border); border-radius: 10px;
    padding: 9px 10px; margin-bottom: 7px; cursor: pointer;
    transition: border-color .15s ease, background .15s ease, transform .12s ease;
  }
  .lead-card:last-child { margin-bottom: 0; }
  .lead-card:hover { border-color: var(--primary); background: rgba(99, 102, 241, 0.1); transform: translateY(-1px); }
  .lead-card-top { display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 3px; }
  .lead-meta-row { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; margin-top: 6px; }
  .lead-pill { display: inline-flex; align-items: center; gap: 4px; padding: 2px 7px; border-radius: 999px; font-size: 10px; font-weight: 700; }
  .lead-pill-ai { background: rgba(16, 185, 129, 0.16); color: #10b981; }
  .lead-pill-human { background: rgba(56, 189, 248, 0.16); color: var(--cyan); }
  .lead-pill-escalated { background: rgba(239, 68, 68, 0.18); color: #f87171; }
  .lead-pill-status { background: rgba(99, 102, 241, 0.18); color: #a5b4fc; }

  .crm-drawer-backdrop {
    position: fixed; inset: 0; z-index: 900; background: rgba(2, 6, 23, 0.65);
    backdrop-filter: blur(4px); display: none; justify-content: flex-end;
  }
  .crm-drawer-backdrop.open { display: flex; }
  .crm-drawer {
    width: 100%; max-width: 470px; height: 100%; background: var(--card);
    border-left: 1px solid var(--border); box-shadow: -12px 0 40px rgba(0, 0, 0, 0.5);
    display: flex; flex-direction: column; overflow: hidden;
  }
  .crm-drawer-head {
    padding: 16px 20px; border-bottom: 1px solid var(--border);
    display: flex; justify-content: space-between; align-items: flex-start; gap: 12px;
    background: var(--card-2);
  }
  .crm-drawer-body {
    flex: 1; overflow-y: auto; padding: 18px 20px; display: flex; flex-direction: column; gap: 14px;
  }
  .crm-sec {
    background: var(--card-2); border: 1px solid var(--border); border-radius: 12px; padding: 13px 14px;
  }
  .crm-sec-lbl {
    font-size: 10.5px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.06em;
    color: var(--muted); margin-bottom: 6px;
  }

  .kpi-grid-6 { display: grid; grid-template-columns: repeat(6, 1fr); gap: 10px; margin-bottom: 16px; }
  .view-switch {
    display: inline-flex; gap: 4px; padding: 4px; border-radius: 11px;
    background: var(--card-2); border: 1px solid var(--border);
  }
  .view-btn {
    background: transparent; border: none; color: var(--muted);
    padding: 6px 13px; border-radius: 8px; font-size: 12.5px; font-weight: 600; cursor: pointer;
    font-family: inherit; transition: background .15s, color .15s;
  }
  .view-btn.active { background: linear-gradient(135deg, var(--primary), var(--primary-2)); color: #fff; }

  .kanban-board {
    display: grid; grid-template-columns: repeat(6, minmax(230px, 1fr));
    gap: 12px; overflow-x: auto; padding-bottom: 10px; align-items: start;
  }
  .kanban-col {
    background: var(--card); border: 1px solid var(--border); border-radius: 14px;
    display: flex; flex-direction: column; min-height: 440px; max-height: calc(100vh - 300px);
    transition: border-color .15s, background .15s;
  }
  .kanban-col.drag-over { border-color: var(--primary); background: rgba(99, 102, 241, 0.08); }
  .kanban-col-head {
    padding: 12px 13px; border-bottom: 1px solid var(--border);
    display: flex; justify-content: space-between; align-items: center; gap: 8px;
    background: var(--card-2); border-radius: 14px 14px 0 0;
  }
  .kanban-col-body {
    flex: 1; overflow-y: auto; padding: 10px; display: flex; flex-direction: column; gap: 9px;
  }
  .kanban-card {
    background: var(--card-2); border: 1px solid var(--border); border-radius: 11px;
    padding: 11px; cursor: grab; transition: border-color .15s, transform .12s, box-shadow .15s;
  }
  .kanban-card:hover { border-color: var(--primary); transform: translateY(-1px); box-shadow: 0 8px 20px rgba(0,0,0,0.28); }
  .kanban-card.dragging { opacity: 0.45; cursor: grabbing; }
  .kanban-quick-sel {
    background: var(--card); color: var(--muted); border: 1px solid var(--border);
    border-radius: 7px; padding: 3px 6px; font-size: 11px; font-family: inherit; width: 100%; margin-top: 8px; cursor: pointer;
  }
  .kanban-quick-sel:hover { border-color: var(--primary); color: var(--text); }
  .crm-table-row { cursor: pointer; transition: background .12s; }
  .crm-table-row:hover { background: rgba(99, 102, 241, 0.08); }

  .crm-modal-backdrop {
    position: fixed; inset: 0; z-index: 950; background: rgba(2, 6, 23, 0.7);
    backdrop-filter: blur(4px); display: none; align-items: center; justify-content: center; padding: 20px;
  }
  .crm-modal-backdrop.open { display: flex; }
  .crm-modal {
    width: 100%; max-width: 520px; background: var(--card); border: 1px solid var(--border);
    border-radius: 16px; box-shadow: 0 24px 60px rgba(0, 0, 0, 0.55); overflow: hidden;
  }
  .crm-modal-head {
    padding: 15px 20px; border-bottom: 1px solid var(--border); background: var(--card-2);
    display: flex; justify-content: space-between; align-items: center;
  }
  .crm-modal-body { padding: 18px 20px; display: flex; flex-direction: column; gap: 11px; }

  @media (max-width: 1240px) { .kpi-grid-6 { grid-template-columns: repeat(3, 1fr); } }
  @media (max-width: 720px) { .kpi-grid-6 { grid-template-columns: repeat(2, 1fr); } }

  .table-wrap { overflow-x: auto; border: 1px solid var(--border); border-radius: 12px; }
  table.clean { width: 100%; border-collapse: collapse; min-width: 560px; font-size: 13px; }
  table.clean th, table.clean td { padding: 11px 14px; border-bottom: 1px solid var(--border); text-align: left; }
  table.clean th { font-size: 11.5px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); background: var(--card-2); }
  table.clean tr:last-child td { border-bottom: none; }

  .plan-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; }
  .plan-box { background: var(--card-2); border: 1px solid var(--border); border-radius: 14px; padding: 18px; display: flex; flex-direction: column; gap: 8px; }
  .plan-box.current { border-color: var(--accent); }

  @media (max-width: 1100px) {
    .inbox-shell { grid-template-columns: 260px 1fr; height: auto; min-height: 600px; }
    .ibx-ctx-col { display: none; }
    .plan-grid { grid-template-columns: 1fr; }
  }
  @media (max-width: 820px) {
    .app-shell { flex-direction: column; }
    .sidebar { width: 100%; height: auto; position: relative; }
    .main-pane { padding: 18px; }
    .kpi-grid { grid-template-columns: repeat(2, 1fr); }
    .inbox-shell { grid-template-columns: 1fr; }
  }
</style>
"""


def _avatar_html(name: str, avatar_url: str, css_extra: str = "") -> str:
    safe_src = safe_avatar_src(avatar_url)
    if safe_src:
        return f'<img class="avatar-img {css_extra}" src="{html.escape(safe_src, quote=True)}" alt="Avatar">'
    initial = html.escape((name[:1] or "U").upper())
    return f'<div class="avatar {css_extra}">{initial}</div>'


def render_app_shell(
    company: str,
    user_email: str,
    active_tab: str,
    title: str,
    body: str,
    user_name: str = "",
    user_role: str = "owner",
    user_avatar: str = "",
    company_logo: str = "",
) -> str:
    role = normalize_role(user_role)
    display_name = (user_name or user_email.split("@")[0].title())[:40]
    role_badges = {
        "owner": '<span class="role-pill role-owner">👑 Dueño</span>',
        "admin": '<span class="role-pill role-admin">🛡️ Admin</span>',
        "agent": '<span class="role-pill role-agent">🎧 Agente</span>',
    }
    role_badge = role_badges[role]

    safe_logo = safe_avatar_src(company_logo)
    logo_html = (
        f'<img src="{html.escape(safe_logo, quote=True)}" alt="Logo">'
        if safe_logo
        else html.escape((company[:2] or "AF").upper())
    )

    def _link(tab_key: str, href: str, label: str) -> str:
        cls = " active" if active_tab == tab_key else ""
        return f'<a href="{href}" class="sb-link{cls}">{NAV_ICONS.get(tab_key, "")}<span>{label}</span></a>'

    operacion_links = (
        _link("inbox", "/inbox", "Inbox & CRM")
        + _link("crm", "/crm", "CRM & Pipeline")
        + _link("orders", "/orders", "Ventas y Órdenes")
        + _link("inventory", "/inventory", "Inventario y Stock")
    )
    if has_permission(role, "funnels.manage"):
        operacion_links += _link("funnels", "/funnels", "Embudos de Venta IA")
    if has_permission(role, "agents.manage"):
        operacion_links += _link("agents", "/agents", "Mis Agentes IA")
    operacion_links += _link("knowledge", "/knowledge", "Base de Conocimiento")

    admin_links = ""
    if has_permission(role, "team.manage_agents"):
        admin_links += _link("team", "/team", "Equipo y Accesos")
    if has_permission(role, "billing.manage"):
        admin_links += _link("billing", "/billing", "Pagos y Suscripción")
    if has_permission(role, "settings.manage"):
        admin_links += _link("settings", "/settings", "Configuración e Integraciones")

    admin_section = (
        f'<div class="sb-sec">Empresa</div><nav class="sb-nav">{admin_links}</nav>'
        if admin_links
        else ""
    )
    cuenta_section = (
        '<div class="sb-sec">Cuenta</div>'
        '<nav class="sb-nav">' + _link("account", "/account", "Mi Perfil") + "</nav>"
    )

    return f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
      <meta charset="UTF-8">
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
      <title>{html.escape(title)} — {html.escape(company)}</title>
      {THEME_INIT_SCRIPT}
      {SAAS_CSS}
    </head>
    <body>
      <div class="app-shell">
        <aside class="sidebar">
          <div class="sb-brand">
            <div class="sb-logo">{logo_html}</div>
            <div style="min-width:0;">
              <div class="sb-company">{html.escape(company)}</div>
              <div class="sb-sub">Algorithm Operations AI</div>
            </div>
          </div>

          <div class="sb-sec">Operación</div>
          <nav class="sb-nav">{operacion_links}</nav>

          {admin_section}
          {cuenta_section}

          <div class="sb-foot">
            <a href="/account" class="sb-profile">
              {_avatar_html(display_name, user_avatar)}
              <div style="min-width:0;">
                <div style="font-size:12.5px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">{html.escape(display_name)}</div>
                <div style="font-size:10.5px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">{html.escape(user_email)}</div>
                {role_badge}
              </div>
            </a>
            <button type="button" id="themeToggleBtn" class="btn btn-ghost" style="width:100%;font-size:12px;">☀️ Modo Claro</button>
            <form method="post" action="/logout" style="margin:0;">
              <button type="submit" class="btn btn-ghost" style="width:100%;font-size:12px;color:#f87171;">↩ Cerrar Sesión</button>
            </form>
          </div>
        </aside>
        <main class="main-pane">{body}</main>
      </div>
      {THEME_TOGGLE_SCRIPT}
    </body>
    </html>
    """


def render_landing_page() -> str:
    return f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
      <meta charset="UTF-8">
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
      <title>Algorithm Operations AI — CRM, Inventario y Embudos con IA</title>
      {THEME_INIT_SCRIPT}
      {SAAS_CSS}
    </head>
    <body style="display:flex;justify-content:center;align-items:center;min-height:100vh;padding:24px;">
      <div class="card" style="max-width:640px;width:100%;text-align:center;padding:42px 32px;">
        <div class="badge" style="background:rgba(16,185,129,0.16);color:#10b981;margin-bottom:14px;">⚡ Plataforma Multi-Empresa con Roles, Inventario y Embudos IA</div>
        <h1 style="margin:0 0 12px;font-size:32px;letter-spacing:-0.02em;">Algorithm Operations AI</h1>
        <p style="color:var(--muted);font-size:15px;margin:0 0 26px;">
          Convierte leads de Meta Ads, Google Ads, formularios web y Shopify en ventas con agentes de IA, control de stock en vivo, órdenes y exportación limpia para tu contador.
        </p>
        <div style="display:flex;gap:12px;justify-content:center;flex-wrap:wrap;">
          <a href="/signup" class="btn btn-emerald" style="padding:12px 22px;">{f"Probar {FREE_TRIAL_DAYS} días gratis" if FREE_TRIAL_DAYS > 0 else "Empezar ahora"}</a>
          <a href="/login" class="btn btn-ghost" style="padding:12px 22px;">Iniciar sesión</a>
        </div>
      </div>
    </body>
    </html>
    """