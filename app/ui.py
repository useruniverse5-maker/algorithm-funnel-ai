import html
import json
from app.auth_helpers import safe_avatar_src
from app.config import FREE_TRIAL_DAYS
from app.core.permissions import has_permission, normalize_role

BRAND_HEAD_ASSETS = """
<link rel="icon" href="/static/brand/favicon.ico" type="image/x-icon">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600;700&family=Plus+Jakarta+Sans:wght@500;600;700;800&display=swap" rel="stylesheet">
"""

THEME_INIT_SCRIPT = """
<script>
  (function() {
    try {
      var saved = localStorage.getItem("af_theme") || "light";
      document.documentElement.setAttribute("data-theme", saved);
    } catch (e) {
      document.documentElement.setAttribute("data-theme", "light");
    }
  })();
</script>
"""

UI_ICONS = {
    "inbox": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',
    "crm": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="5" height="18" rx="1"/><rect x="10" y="3" width="5" height="12" rx="1"/><rect x="17" y="3" width="5" height="15" rx="1"/></svg>',
    "orders": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>',
    "inventory": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" y1="22.08" x2="12" y2="12"/></svg>',
    "funnels": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/></svg>',
    "agents": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="11" width="18" height="10" rx="2"/><circle cx="12" cy="5" r="2"/><path d="M12 7v4"/><line x1="8" y1="16" x2="8.01" y2="16"/><line x1="16" y1="16" x2="16.01" y2="16"/></svg>',
    "templates": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/><line x1="9" y1="10" x2="15" y2="10"/><line x1="9" y1="14" x2="13" y2="14"/></svg>',
    "knowledge": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>',
    "team": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>',
    "billing": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="1" y="4" width="22" height="16" rx="2" ry="2"/><line x1="1" y1="10" x2="23" y2="10"/></svg>',
    "settings": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>',
    "account": '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>',
    "menu": '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="18" x2="21" y2="18"/></svg>',
    "x": '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>',
    "sun": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>',
    "moon": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>',
    "logout": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/></svg>',
    "plus": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>',
    "edit": '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 1 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg>',
    "refresh": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>',
    "download": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>',
    "arrow_left": '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="19" y1="12" x2="5" y2="12"/><polyline points="12 19 5 12 12 5"/></svg>',
    "info": '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>',
    "check": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>',
    "alert": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>',
    "lock": '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>',
    "shield": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>',
    "sliders": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/></svg>',
    "play": '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="5 3 19 12 5 21 5 3"/></svg>',
    "send": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>',
    "key": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4"/></svg>',
    "mail": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/></svg>',
    "globe": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>',
    "table": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2"/><line x1="3" y1="9" x2="21" y2="9"/><line x1="3" y1="15" x2="21" y2="15"/><line x1="9" y1="3" x2="9" y2="21"/></svg>',
    "columns": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2"/><line x1="9" y1="3" x2="9" y2="21"/><line x1="15" y1="3" x2="15" y2="21"/></svg>',
    "user": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>',
    "eye": '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0"/><circle cx="12" cy="12" r="3"/></svg>',
    "eye_off": '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10.733 5.076a10.744 10.744 0 0 1 11.205 6.575 1 1 0 0 1 0 .696 10.747 10.747 0 0 1-1.444 2.49"/><path d="M14.084 14.158a3 3 0 0 1-4.242-4.242"/><path d="M17.479 17.499a10.75 10.75 0 0 1-15.417-5.151 1 1 0 0 1 0-.696 10.75 10.75 0 0 1 4.446-5.143"/><path d="m2 2 20 20"/></svg>',
    "tag": '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20.59 13.41l-7.17 7.17a2 2 0 0 1-2.83 0L2 12V2h10l8.59 8.59a2 2 0 0 1 0 2.82z"/><line x1="7" y1="7" x2="7.01" y2="7"/></svg>',
    "superadmin": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>',
}

NAV_ICONS = UI_ICONS

PASSWORD_TOGGLE_SCRIPT = f"""
<script>
  (function() {{
    var EYE_OPEN = '{UI_ICONS["eye"]}';
    var EYE_OFF = '{UI_ICONS["eye_off"]}';
    document.addEventListener("click", function(ev) {{
      var btn = ev.target && ev.target.closest ? ev.target.closest("button[data-pw-toggle]") : null;
      if (!btn) return;
      var wrap = btn.closest(".pw-field");
      if (!wrap) return;
      var inp = wrap.querySelector("input");
      if (!inp) return;
      var showing = inp.type === "text";
      inp.type = showing ? "password" : "text";
      btn.setAttribute("aria-pressed", showing ? "false" : "true");
      btn.setAttribute("aria-label", showing ? "Mostrar contraseña" : "Ocultar contraseña");
      btn.innerHTML = showing ? EYE_OPEN : EYE_OFF;
    }});
  }})();
</script>
"""

THEME_TOGGLE_SCRIPT = f"""
<script>
  (function() {{
    var SUN_SVG = '{UI_ICONS["sun"]}';
    var MOON_SVG = '{UI_ICONS["moon"]}';
    var btn = document.getElementById("themeToggleBtn");
    function paint() {{
      var cur = document.documentElement.getAttribute("data-theme") || "light";
      if (btn) {{
        btn.innerHTML = cur === "light"
          ? (MOON_SVG + '<span>Modo oscuro</span>')
          : (SUN_SVG + '<span>Modo claro</span>');
      }}
    }}
    if (btn) {{
      btn.addEventListener("click", function() {{
        var cur = document.documentElement.getAttribute("data-theme") || "light";
        var next = cur === "light" ? "dark" : "light";
        document.documentElement.setAttribute("data-theme", next);
        try {{ localStorage.setItem("af_theme", next); }} catch (e) {{}}
        paint();
      }});
      paint();
    }}

    var sidebar = document.getElementById("appSidebar");
    var scrim = document.getElementById("sidebarScrim");
    var openBtn = document.getElementById("mobileNavToggle");
    var closeBtn = document.getElementById("sidebarCloseBtn");

    function setNavOpen(open) {{
      if (sidebar) sidebar.classList.toggle("open", !!open);
      if (scrim) scrim.classList.toggle("open", !!open);
      if (openBtn) openBtn.setAttribute("aria-expanded", open ? "true" : "false");
      document.body.classList.toggle("nav-drawer-open", !!open);
    }}
    if (openBtn) openBtn.addEventListener("click", function() {{ setNavOpen(!(sidebar && sidebar.classList.contains("open"))); }});
    if (closeBtn) closeBtn.addEventListener("click", function() {{ setNavOpen(false); }});
    if (scrim) scrim.addEventListener("click", function() {{ setNavOpen(false); }});
    if (sidebar) {{
      sidebar.querySelectorAll("a.sb-link, a.sb-profile").forEach(function(link) {{
        link.addEventListener("click", function() {{ setNavOpen(false); }});
      }});
    }}
    document.addEventListener("keydown", function(ev) {{
      if (ev.key === "Escape") setNavOpen(false);
    }});
  }})();
</script>
"""

SAAS_CSS = """
<style>
  :root {
    color-scheme: light;
    --bg: #fafafa;
    --sidebar: #ffffff;
    --card: #ffffff;
    --card-2: #f4f5f7;
    --card-3: #eaedf2;
    --border: #e4e7ec;
    --border-strong: #d0d5dd;
    --text: #111827;
    --heading: #090d16;
    --muted: #525d70;
    --muted-2: #768096;
    --brand: #087354;
    --brand-hover: #065c43;
    --brand-soft: #e9f5f0;
    --brand-border: #b6dfd0;
    --primary: #087354;
    --primary-2: #0f172a;
    --accent: #087354;
    --cyan: #1d4ed8;
    --info: #1d4ed8;
    --info-soft: #eff6ff;
    --warning: #b45309;
    --warning-soft: #fef3c7;
    --danger: #dc2626;
    --danger-soft: #fef2f2;
    --shadow: 0 1px 2px rgba(9, 13, 22, 0.035);
    --shadow-md: 0 12px 32px rgba(9, 13, 22, 0.08);
    --radius-sm: 8px;
    --radius: 12px;
    --radius-lg: 16px;
    --font-display: "Plus Jakarta Sans", system-ui, -apple-system, sans-serif;
    --font-body: "Inter", system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    --font-mono: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }

  [data-theme="dark"] {
    color-scheme: dark;
    --bg: #090d12;
    --sidebar: #0c1118;
    --card: #101620;
    --card-2: #151d2a;
    --card-3: #1c2636;
    --border: rgba(255, 255, 255, 0.08);
    --border-strong: rgba(255, 255, 255, 0.15);
    --text: #eef2f6;
    --heading: #ffffff;
    --muted: #93a1b5;
    --muted-2: #68778c;
    --brand: #27b78d;
    --brand-hover: #1fa07a;
    --brand-soft: rgba(39, 183, 141, 0.11);
    --brand-border: rgba(39, 183, 141, 0.28);
    --primary: #27b78d;
    --primary-2: #e2e8f0;
    --accent: #27b78d;
    --cyan: #60a5fa;
    --info: #60a5fa;
    --info-soft: rgba(59, 130, 246, 0.14);
    --warning: #f59e0b;
    --warning-soft: rgba(245, 158, 11, 0.14);
    --danger: #f87171;
    --danger-soft: rgba(239, 68, 68, 0.14);
    --shadow: 0 1px 3px rgba(0, 0, 0, 0.28);
    --shadow-md: 0 16px 40px rgba(0, 0, 0, 0.45);
  }

  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    max-width: 100%;
    overflow-x: hidden;
    background: var(--bg);
    color: var(--text);
    font-family: var(--font-body);
    font-size: 14px;
    line-height: 1.5;
    -webkit-font-smoothing: antialiased;
  }
  body.nav-drawer-open { overflow: hidden; }
  h1, h2, h3, h4 {
    font-family: var(--font-display);
    color: var(--heading);
    letter-spacing: -0.025em;
    line-height: 1.2;
  }
  a { color: inherit; }
  code, .mono {
    font-family: var(--font-mono);
  }
  code {
    font-size: 12px;
    background: var(--card-2);
    border: 1px solid var(--border);
    padding: 2px 6px;
    border-radius: 6px;
  }
  .tabular, .kpi-val, table.clean td, .bubble-meta, .kanban-count {
    font-variant-numeric: tabular-nums;
  }

  .alg-logo-pair { display: inline-flex; align-items: center; }
  .alg-logo-pair img { height: 30px; width: auto; object-fit: contain; display: block; }
  .alg-logo-pair .alg-logo-dark { display: none; }
  [data-theme="dark"] .alg-logo-pair .alg-logo-light { display: none; }
  [data-theme="dark"] .alg-logo-pair .alg-logo-dark { display: block; }

  /* Mobile Top Header (< 1024px) */
  .mobile-topbar {
    display: none;
    position: sticky;
    top: 0;
    z-index: 60;
    height: 56px;
    background: var(--sidebar);
    border-bottom: 1px solid var(--border);
    padding: 0 12px;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
  }
  .mobile-topbar-left { display: flex; align-items: center; gap: 10px; min-width: 0; }
  .mobile-menu-btn {
    width: 44px; height: 44px;
    display: inline-flex; align-items: center; justify-content: center;
    background: transparent; border: 1px solid var(--border); border-radius: 10px;
    color: var(--text); cursor: pointer; flex-shrink: 0;
  }
  .mobile-topbar-title {
    font-family: var(--font-display);
    font-weight: 700; font-size: 14px; color: var(--heading);
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .sidebar-scrim {
    display: none;
    position: fixed; inset: 0; z-index: 75;
    background: rgba(7, 11, 22, 0.55);
  }
  .sidebar-scrim.open { display: block; }
  .sb-close-btn {
    display: none;
    width: 40px; height: 40px;
    align-items: center; justify-content: center;
    background: var(--card-2); border: 1px solid var(--border); border-radius: 9px;
    color: var(--text); cursor: pointer; flex-shrink: 0;
  }

  /* App Shell */
  .app-shell { display: flex; min-height: 100vh; width: 100%; max-width: 100%; }
  .sidebar {
    width: 260px; flex-shrink: 0;
    background: var(--sidebar);
    border-right: 1px solid var(--border);
    padding: 16px 12px;
    display: flex; flex-direction: column; gap: 12px;
    position: sticky; top: 0; height: 100vh; overflow-y: auto;
  }
  .sb-head-row {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    padding: 2px 6px 10px; border-bottom: 1px solid var(--border);
  }
  .sb-brand-link { display: flex; flex-direction: column; gap: 6px; text-decoration: none; min-width: 0; }
  .sb-workspace-row { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .sb-logo {
    width: 24px; height: 24px; border-radius: 6px; flex-shrink: 0;
    background: var(--brand-soft); border: 1px solid var(--brand-border);
    color: var(--brand); font-weight: 700; font-size: 10px;
    display: grid; place-items: center; overflow: hidden;
  }
  .sb-logo img { width: 100%; height: 100%; object-fit: cover; display: block; }
  .sb-company {
    font-weight: 700; font-size: 12.5px; color: var(--heading);
    line-height: 1.25; white-space: normal; word-break: break-word;
    display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .sb-sub {
    font-size: 11px; color: var(--muted);
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }

  .sb-sec {
    font-size: 10.5px; font-weight: 700; text-transform: uppercase;
    letter-spacing: 0.08em; color: var(--muted-2); padding: 6px 10px 2px;
  }
  .sb-nav { display: flex; flex-direction: column; gap: 2px; }
  .sb-link {
    display: flex; align-items: center; gap: 10px;
    padding: 9px 11px; border-radius: 9px; font-size: 13.5px; font-weight: 600;
    color: var(--muted); text-decoration: none; border: 1px solid transparent;
    transition: background 0.14s ease, color 0.14s ease, border-color 0.14s ease;
  }
  .sb-link:hover { background: var(--card-2); color: var(--heading); }
  .sb-link.active {
    background: var(--brand-soft); color: var(--brand);
    font-weight: 700; border-color: var(--brand-border);
  }

  .sb-foot {
    margin-top: auto; display: flex; flex-direction: column; gap: 8px;
    padding-top: 12px; border-top: 1px solid var(--border);
  }
  .sb-profile {
    display: flex; align-items: center; gap: 10px; padding: 8px 9px; border-radius: 10px;
    background: var(--card-2); border: 1px solid var(--border); text-decoration: none;
    transition: border-color 0.14s ease;
  }
  .sb-profile:hover { border-color: var(--border-strong); }
  .avatar-img {
    width: 34px; height: 34px; border-radius: 50%; object-fit: cover; flex-shrink: 0;
    border: 1px solid var(--border);
  }
  .avatar {
    width: 34px; height: 34px; border-radius: 50%; flex-shrink: 0;
    background: var(--brand-soft); border: 1px solid var(--brand-border);
    color: var(--brand); font-weight: 700; font-size: 13px;
    display: grid; place-items: center; overflow: hidden;
  }
  .avatar.lg { width: 68px; height: 68px; font-size: 24px; }
  .avatar-img.lg { width: 68px; height: 68px; }

  .role-pill {
    display: inline-flex; align-items: center; padding: 1px 7px; border-radius: 999px;
    font-size: 10px; font-weight: 700; margin-top: 2px; border: 1px solid transparent;
  }
  .role-owner { background: var(--warning-soft); color: var(--warning); border-color: rgba(180, 83, 9, 0.24); }
  .role-admin { background: var(--info-soft); color: var(--info); border-color: rgba(37, 99, 235, 0.24); }
  .role-agent { background: var(--brand-soft); color: var(--brand); border-color: var(--brand-border); }
  .role-super { background: #0f172a; color: #34d399; border-color: rgba(52, 211, 153, 0.32); }
  [data-theme="dark"] .role-super { background: rgba(39, 183, 141, 0.16); color: #5eead4; border-color: rgba(39, 183, 141, 0.35); }

  /* Paywall Banner, VIP Setup Card & Upgrade Modal */
  .plan-banner {
    display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
    background: var(--card);
    border: 1px solid var(--border-strong);
    border-left: 3px solid var(--warning);
    border-radius: var(--radius);
    padding: 12px 16px;
    margin-bottom: 18px;
    box-shadow: var(--shadow);
  }
  .plan-banner-copy { display: flex; align-items: center; gap: 10px; min-width: 0; flex: 1; }
  .plan-banner-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .vip-card {
    background: #0a1119;
    color: #f4f7fb;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: var(--radius-lg);
    padding: 24px;
    margin-bottom: 18px;
    box-shadow: var(--shadow-md);
  }
  .vip-card h2, .vip-card h3 { color: #ffffff; }
  .vip-list {
    list-style: none; padding: 0; margin: 14px 0 18px;
    display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 9px 16px;
  }
  .vip-list li {
    display: flex; align-items: flex-start; gap: 8px;
    font-size: 13px; color: #dbe6f3; line-height: 1.45;
  }
  .vip-check {
    width: 18px; height: 18px; border-radius: 50%; flex-shrink: 0; margin-top: 1px;
    display: grid; place-items: center;
    background: rgba(39, 183, 141, 0.2); color: #27b78d;
  }
  @media (max-width: 720px) {
    .vip-list { grid-template-columns: 1fr; }
  }
  .pw-modal-backdrop {
    position: fixed; inset: 0; z-index: 950;
    background: rgba(7, 11, 22, 0.62);
    display: none; align-items: center; justify-content: center; padding: 16px;
  }
  .pw-modal-backdrop.open { display: flex; }
  .pw-modal {
    width: 100%; max-width: 500px;
    background: var(--card); border: 1px solid var(--border-strong);
    border-radius: var(--radius-lg); padding: 26px; box-shadow: var(--shadow-md);
  }
  .lock-chip {
    display: inline-flex; align-items: center; gap: 5px;
    padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700;
    background: var(--warning-soft); color: var(--warning);
    border: 1px solid rgba(180, 83, 9, 0.26);
  }
  .onboarding-wrap {
    min-height: 100dvh; display: flex; align-items: center; justify-content: center;
    padding: 28px 16px; background: var(--bg);
  }
  .onboarding-card {
    width: 100%; max-width: 720px; background: var(--card);
    border: 1px solid var(--border); border-radius: var(--radius-lg);
    padding: 30px; box-shadow: var(--shadow-md);
  }
  .onboarding-grid {
    display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px;
  }
  @media (max-width: 680px) {
    .onboarding-grid { grid-template-columns: 1fr; }
    .onboarding-card { padding: 20px 16px; }
  }

  .main-pane { flex: 1; padding: 26px 30px; min-width: 0; max-width: 1460px; width: 100%; }

  /* Surfaces, Forms & Buttons */
  .card {
    background: var(--card); border: 1px solid var(--border);
    border-radius: var(--radius); padding: 20px; margin-bottom: 16px;
    box-shadow: var(--shadow);
  }
  .input, .select, .textarea {
    background: var(--card); color: var(--text);
    border: 1px solid var(--border-strong); border-radius: var(--radius-sm);
    padding: 9px 12px; font-size: 13.5px; font-family: inherit;
    outline: none; width: 100%; min-height: 40px;
    transition: border-color 0.14s ease, box-shadow 0.14s ease;
  }
  [data-theme="dark"] .input, [data-theme="dark"] .select, [data-theme="dark"] .textarea {
    background: var(--card-2);
  }
  .input:focus, .select:focus, .textarea:focus {
    border-color: var(--brand);
    box-shadow: 0 0 0 3px var(--brand-soft);
  }
  .input::placeholder, .textarea::placeholder { color: var(--muted-2); }

  /* Password visibility toggle */
  .pw-field {
    position: relative;
    display: flex;
    align-items: center;
    width: 100%;
  }
  .pw-field .input {
    padding-right: 46px;
  }
  .pw-toggle-btn {
    position: absolute;
    right: 2px;
    top: 50%;
    transform: translateY(-50%);
    width: 38px;
    height: 38px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    background: transparent;
    border: none;
    border-radius: 7px;
    color: var(--muted-2);
    cursor: pointer;
    padding: 0;
    transition: color 0.16s ease, background 0.16s ease;
  }
  .pw-toggle-btn:hover {
    color: var(--heading);
    background: var(--card-2);
  }
  .pw-toggle-btn:focus-visible {
    outline: 2px solid var(--brand);
    outline-offset: -2px;
    color: var(--brand);
  }
  .pw-toggle-btn[aria-pressed="true"] {
    color: var(--brand);
  }
  @media (max-width: 768px) {
    .pw-field .input {
      min-height: 44px;
      padding-right: 48px;
    }
    .pw-toggle-btn {
      width: 44px;
      height: 44px;
      right: 0;
    }
  }

  .btn {
    display: inline-flex; align-items: center; justify-content: center; gap: 7px;
    min-height: 38px; padding: 8px 14px; border-radius: var(--radius-sm);
    font-weight: 600; font-size: 13px; border: 1px solid transparent;
    cursor: pointer; text-decoration: none; font-family: inherit; white-space: nowrap;
    transition: background 0.14s ease, border-color 0.14s ease, color 0.14s ease;
  }
  .btn:disabled { opacity: 0.55; cursor: not-allowed; }
  .btn-primary { background: var(--brand); color: #ffffff; border-color: var(--brand); }
  .btn-primary:hover { background: var(--brand-hover); border-color: var(--brand-hover); }
  [data-theme="dark"] .btn-primary { color: #041913; font-weight: 700; }
  .btn-emerald { background: var(--brand); color: #ffffff; border-color: var(--brand); }
  .btn-emerald:hover { background: var(--brand-hover); border-color: var(--brand-hover); }
  [data-theme="dark"] .btn-emerald { color: #041913; font-weight: 700; }
  .btn-ghost { background: var(--card); border-color: var(--border-strong); color: var(--text); }
  .btn-ghost:hover { background: var(--card-2); border-color: var(--border-strong); }
  .btn-danger {
    background: var(--danger-soft); border-color: rgba(220, 38, 38, 0.28);
    color: var(--danger); padding: 6px 11px; font-size: 12px; min-height: 34px;
  }
  .btn-danger:hover { border-color: var(--danger); }

  .badge {
    display: inline-flex; align-items: center; gap: 5px;
    padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700;
    border: 1px solid transparent;
  }

  /* KPIs */
  .kpi-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; margin-bottom: 16px; }
  .kpi-grid-6 { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 10px; margin-bottom: 16px; }
  .kpi-card {
    background: var(--card); border: 1px solid var(--border);
    border-radius: var(--radius); padding: 14px 16px; box-shadow: var(--shadow);
  }
  .kpi-lbl { font-size: 12px; color: var(--muted); font-weight: 600; }
  .kpi-val {
    font-family: var(--font-display); font-size: 25px; font-weight: 700;
    margin-top: 4px; color: var(--heading);
  }

  /* Password Rules */
  .pw-rules { display: flex; flex-wrap: wrap; gap: 6px; margin-top: -2px; margin-bottom: 4px; }
  .pw-rules span {
    font-size: 11px; padding: 3px 8px; border-radius: 999px;
    background: var(--card-2); border: 1px solid var(--border); color: var(--muted);
  }
  .pw-rules span.ok {
    background: var(--brand-soft); border-color: var(--brand-border);
    color: var(--brand); font-weight: 700;
  }

  /* Inbox 3-Column Desktop + Real Messaging Mobile */
  .sim-panel { display: none; }
  .sim-panel.open { display: block; }
  .inbox-shell {
    display: grid; grid-template-columns: 300px minmax(0, 1fr) 280px; gap: 12px;
    height: calc(100vh - 205px); min-height: 520px; position: relative;
  }
  .ibx-col {
    background: var(--card); border: 1px solid var(--border);
    border-radius: var(--radius); display: flex; flex-direction: column;
    overflow: hidden; min-width: 0; box-shadow: var(--shadow);
  }
  .ibx-list-head {
    padding: 11px; border-bottom: 1px solid var(--border);
    display: flex; flex-direction: column; gap: 8px;
  }
  .filter-pills {
    display: flex; gap: 5px; flex-wrap: nowrap;
    overflow-x: auto; -webkit-overflow-scrolling: touch; padding-bottom: 2px;
    scrollbar-width: none;
  }
  .filter-pills::-webkit-scrollbar { display: none; }
  .fpill {
    background: var(--card-2); border: 1px solid var(--border); color: var(--muted);
    padding: 5px 10px; border-radius: 999px; font-size: 11.5px; font-weight: 600;
    cursor: pointer; flex-shrink: 0; min-height: 30px;
    transition: background 0.14s ease, color 0.14s ease, border-color 0.14s ease;
  }
  .fpill.active { background: var(--brand); border-color: var(--brand); color: #ffffff; }
  [data-theme="dark"] .fpill.active { color: #041913; }

  .conv-scroll { flex: 1; overflow-y: auto; padding: 6px; display: flex; flex-direction: column; gap: 4px; }
  .conv-row {
    width: 100%; background: transparent; border: 1px solid transparent; border-radius: 10px;
    padding: 10px; display: flex; gap: 10px; text-align: left; color: var(--text);
    cursor: pointer; transition: background 0.12s ease, border-color 0.12s ease;
  }
  .conv-row:hover { background: var(--card-2); }
  .conv-row.active { background: var(--brand-soft); border-color: var(--brand-border); }
  .conv-meta { flex: 1; min-width: 0; }
  .conv-top { display: flex; justify-content: space-between; align-items: center; gap: 6px; font-size: 13px; }
  .conv-preview {
    font-size: 12px; color: var(--muted); overflow: hidden;
    text-overflow: ellipsis; white-space: nowrap; margin-top: 3px;
  }
  .status-dot {
    width: 7px; height: 7px; border-radius: 50%; display: inline-block; flex-shrink: 0; margin-right: 5px;
  }
  .status-dot.ok { background: var(--brand); }
  .status-dot.paused { background: var(--danger); }

  .thread-pane { display: none; flex-direction: column; height: 100%; min-height: 0; }
  .thread-pane.active { display: flex; }
  .thread-head {
    padding: 11px 14px; border-bottom: 1px solid var(--border);
    display: flex; justify-content: space-between; align-items: center;
    gap: 8px; flex-wrap: wrap; background: var(--card);
  }
  .thread-head-left { display: flex; align-items: center; gap: 10px; min-width: 0; flex: 1; }
  .mobile-thread-btn { display: none; }
  .thread-msgs {
    flex: 1; overflow-y: auto; padding: 14px;
    display: flex; flex-direction: column; gap: 10px;
    background: var(--bg);
  }
  .bubble-wrap { display: flex; flex-direction: column; max-width: 82%; }
  .bubble-wrap.in { align-self: flex-start; }
  .bubble-wrap.out { align-self: flex-end; align-items: flex-end; }
  .bubble-meta { font-size: 10.5px; color: var(--muted); margin-bottom: 3px; }
  .bubble {
    padding: 9px 13px; border-radius: 12px; font-size: 13.5px;
    white-space: pre-wrap; word-break: break-word;
  }
  .bubble-wrap.in .bubble {
    background: var(--card); border: 1px solid var(--border); color: var(--text);
    border-bottom-left-radius: 4px;
  }
  .bubble-wrap.out .bubble {
    background: var(--brand); color: #ffffff;
    border-bottom-right-radius: 4px;
  }
  [data-theme="dark"] .bubble-wrap.out .bubble { color: #041913; font-weight: 500; }
  .composer {
    padding: 10px 12px; border-top: 1px solid var(--border);
    display: flex; gap: 8px; background: var(--card);
  }

  .ctx-pane { display: none; flex-direction: column; gap: 10px; padding: 12px; overflow-y: auto; height: 100%; }
  .ctx-pane.active { display: flex; }
  .ctx-mobile-head {
    display: none; padding: 12px 14px; border-bottom: 1px solid var(--border);
    align-items: center; justify-content: space-between; background: var(--card);
  }
  .ctx-backdrop {
    display: none; position: fixed; inset: 0; z-index: 840; background: rgba(7, 11, 22, 0.55);
  }
  .ctx-backdrop.open { display: block; }
  .ctx-box {
    background: var(--card-2); border: 1px solid var(--border);
    border-radius: 10px; padding: 12px; font-size: 12.5px;
  }
  .ctx-title {
    font-size: 10.5px; font-weight: 700; text-transform: uppercase;
    letter-spacing: 0.06em; color: var(--muted); margin-bottom: 8px;
  }

  /* Lead Cards & Pills */
  .lead-card {
    display: block; width: 100%; text-align: left; font-family: inherit; color: var(--text);
    background: var(--card); border: 1px solid var(--border); border-radius: 9px;
    padding: 9px 10px; margin-bottom: 7px; cursor: pointer;
    transition: border-color 0.14s ease, background 0.14s ease;
  }
  .lead-card:last-child { margin-bottom: 0; }
  .lead-card:hover { border-color: var(--brand); background: var(--brand-soft); }
  .lead-card-top { display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 3px; }
  .lead-meta-row { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; margin-top: 6px; }
  .lead-pill {
    display: inline-flex; align-items: center; gap: 4px;
    padding: 2px 8px; border-radius: 999px; font-size: 10.5px; font-weight: 700;
  }
  .lead-pill-ai { background: var(--brand-soft); color: var(--brand); }
  .lead-pill-human { background: var(--info-soft); color: var(--info); }
  .lead-pill-escalated { background: var(--danger-soft); color: var(--danger); }
  .lead-pill-status { background: var(--card-2); color: var(--text); border: 1px solid var(--border); }
  .attr-chip {
    display: inline-flex; align-items: center; gap: 4px;
    padding: 2px 7px; border-radius: 6px; font-size: 10px; font-weight: 600;
    background: var(--info-soft); color: var(--info); border: 1px solid rgba(37, 99, 235, 0.2);
  }

  /* Drawers & Modals */
  .crm-drawer-backdrop {
    position: fixed; inset: 0; z-index: 900; background: rgba(7, 11, 22, 0.55);
    display: none; justify-content: flex-end;
  }
  .crm-drawer-backdrop.open { display: flex; }
  .crm-drawer {
    width: 100%; max-width: 460px; height: 100%; background: var(--card);
    border-left: 1px solid var(--border); box-shadow: var(--shadow-md);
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
    background: var(--card-2); border: 1px solid var(--border); border-radius: 10px; padding: 13px 14px;
  }
  .crm-sec-lbl {
    font-size: 10.5px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.06em;
    color: var(--muted); margin-bottom: 6px;
  }

  /* CRM Pipeline */
  .view-switch {
    display: inline-flex; gap: 4px; padding: 3px; border-radius: 9px;
    background: var(--card-2); border: 1px solid var(--border);
  }
  .view-btn {
    display: inline-flex; align-items: center; gap: 6px;
    background: transparent; border: none; color: var(--muted);
    padding: 6px 12px; border-radius: 7px; font-size: 12.5px; font-weight: 600; cursor: pointer;
    font-family: inherit; transition: background 0.14s ease, color 0.14s ease;
  }
  .view-btn.active { background: var(--card); color: var(--heading); box-shadow: var(--shadow); }

  .crm-mobile-stages {
    display: none; gap: 6px; overflow-x: auto; padding-bottom: 8px; margin-bottom: 10px;
    -webkit-overflow-scrolling: touch; scrollbar-width: none;
  }
  .crm-mobile-stages::-webkit-scrollbar { display: none; }
  .stage-pill {
    flex-shrink: 0; background: var(--card); border: 1px solid var(--border);
    color: var(--muted); padding: 8px 13px; border-radius: 999px;
    font-size: 12.5px; font-weight: 600; cursor: pointer; min-height: 40px;
  }
  .stage-pill.active { background: var(--brand); border-color: var(--brand); color: #ffffff; }
  [data-theme="dark"] .stage-pill.active { color: #041913; }

  .kanban-board {
    display: grid; grid-template-columns: repeat(6, minmax(232px, 1fr));
    gap: 12px; overflow-x: auto; padding-bottom: 10px; align-items: start;
  }
  .kanban-col {
    background: var(--card); border: 1px solid var(--border); border-radius: var(--radius);
    display: flex; flex-direction: column; min-height: 420px; max-height: calc(100vh - 300px);
    transition: border-color 0.14s ease, background 0.14s ease;
  }
  .kanban-col.drag-over { border-color: var(--brand); background: var(--brand-soft); }
  .kanban-col-head {
    padding: 11px 13px; border-bottom: 1px solid var(--border);
    display: flex; justify-content: space-between; align-items: center; gap: 8px;
    background: var(--card-2); border-radius: var(--radius) var(--radius) 0 0;
  }
  .kanban-col-body {
    flex: 1; overflow-y: auto; padding: 10px; display: flex; flex-direction: column; gap: 9px;
  }
  .kanban-card {
    background: var(--card); border: 1px solid var(--border); border-radius: 10px;
    padding: 11px; cursor: grab; box-shadow: var(--shadow);
    transition: border-color 0.14s ease;
  }
  [data-theme="dark"] .kanban-card { background: var(--card-2); }
  .kanban-card:hover { border-color: var(--brand); }
  .kanban-card.dragging { opacity: 0.45; cursor: grabbing; }
  .kanban-quick-sel {
    background: var(--card-2); color: var(--text); border: 1px solid var(--border);
    border-radius: 7px; padding: 6px 8px; font-size: 11.5px; font-family: inherit;
    width: 100%; margin-top: 9px; cursor: pointer; min-height: 34px;
  }
  .kanban-quick-sel:hover { border-color: var(--brand); }
  .crm-table-row { cursor: pointer; transition: background 0.12s; }
  .crm-table-row:hover { background: var(--card-2); }

  .crm-modal-backdrop {
    position: fixed; inset: 0; z-index: 950; background: rgba(7, 11, 22, 0.58);
    display: none; align-items: center; justify-content: center; padding: 16px;
  }
  .crm-modal-backdrop.open { display: flex; }
  .crm-modal {
    width: 100%; max-width: 520px; max-height: 90dvh; background: var(--card);
    border: 1px solid var(--border); border-radius: 14px; box-shadow: var(--shadow-md);
    display: flex; flex-direction: column; overflow: hidden;
  }
  .crm-modal-head {
    padding: 14px 18px; border-bottom: 1px solid var(--border); background: var(--card-2);
    display: flex; justify-content: space-between; align-items: center; flex-shrink: 0;
  }
  .crm-modal-body {
    padding: 18px; display: flex; flex-direction: column; gap: 11px; overflow-y: auto;
  }

  /* Tables & Plans */
  .table-wrap {
    width: 100%; max-width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch;
    border: 1px solid var(--border); border-radius: 10px;
  }
  table.clean { width: 100%; border-collapse: collapse; min-width: 560px; font-size: 13px; }
  table.clean th, table.clean td { padding: 11px 14px; border-bottom: 1px solid var(--border); text-align: left; }
  table.clean th {
    font-size: 11px; font-weight: 700; text-transform: uppercase;
    letter-spacing: 0.05em; color: var(--muted); background: var(--card-2);
  }
  table.clean tr:last-child td { border-bottom: none; }

  .plan-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; }
  .plan-box {
    background: var(--card-2); border: 1px solid var(--border); border-radius: 12px;
    padding: 18px; display: flex; flex-direction: column; gap: 8px;
  }
  .plan-box.current { border-color: var(--brand); background: var(--brand-soft); }

  /* Split-screen Corporate Auth (aligned with panel.algorithmsoluciones.com) */
  .auth-split {
    min-height: 100dvh; display: grid;
    grid-template-columns: minmax(0, 1.08fr) minmax(420px, 0.92fr);
    background: var(--bg);
  }
  .auth-visual {
    background: linear-gradient(145deg, #081524 0%, #102e31 100%);
    color: #f4f7fb;
    padding: clamp(32px, 6vw, 72px);
    display: flex; flex-direction: column; justify-content: space-between; gap: 32px;
    border-right: 1px solid rgba(255, 255, 255, 0.08);
  }
  .auth-brand-row { display: flex; align-items: center; gap: 14px; }
  .auth-brand-row img { height: 38px; width: auto; object-fit: contain; display: block; }
  .auth-brand-tag {
    padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700;
    background: rgba(39, 183, 141, 0.16); color: #5ce6aa;
    border: 1px solid rgba(39, 183, 141, 0.3);
  }
  .auth-eyebrow {
    font-size: 11.5px; font-weight: 700; letter-spacing: 0.12em;
    text-transform: uppercase; color: #5ce6aa; margin-bottom: 12px;
  }
  .auth-copy h1 {
    margin: 0; font-family: var(--font-display); color: #ffffff;
    font-size: clamp(2rem, 3.6vw, 3.25rem); line-height: 1.06; letter-spacing: -0.04em;
    max-width: 540px;
  }
  .auth-copy p {
    margin: 16px 0 0; color: #b7c5d6; font-size: 15px; max-width: 490px; line-height: 1.6;
  }
  .auth-benefits {
    list-style: none; padding: 0; margin: 26px 0 0; display: grid; gap: 11px;
  }
  .auth-benefits li {
    display: flex; align-items: center; gap: 10px; font-size: 13.5px; color: #dce7f5;
  }
  .auth-benefits .b-ico {
    width: 22px; height: 22px; border-radius: 6px; flex-shrink: 0;
    background: rgba(39, 183, 141, 0.18); color: #5ce6aa;
    display: inline-flex; align-items: center; justify-content: center;
  }
  .auth-foot { font-size: 12px; color: #8da2b8; }

  .auth-form-wrap {
    display: flex; align-items: center; justify-content: center;
    padding: 28px 24px; background: var(--bg);
  }
  .auth-card {
    width: 100%; max-width: 430px; background: var(--card);
    border: 1px solid var(--border); border-radius: 16px;
    padding: 30px; box-shadow: var(--shadow);
  }
  .auth-google-btn {
    width: 100%; min-height: 44px; background: #ffffff; color: #0b1020;
    border: 1px solid #cfd8e6; font-weight: 700;
  }
  .auth-google-btn:hover { background: #f8fafc; border-color: #9fb0c8; }
  .auth-divider {
    display: flex; align-items: center; gap: 10px; margin: 16px 0;
    color: var(--muted); font-size: 12px;
  }
  .auth-divider span:first-child, .auth-divider span:last-child {
    flex: 1; height: 1px; background: var(--border);
  }

  /* Responsive Breakpoints */
  @media (max-width: 1240px) {
    .kpi-grid-6 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
    .plan-grid { grid-template-columns: 1fr; }
  }

  @media (max-width: 1023px) {
    .mobile-topbar { display: flex; }
    .app-shell { display: block; min-height: calc(100dvh - 56px); }
    .sidebar {
      position: fixed; inset: 0 auto 0 0; z-index: 80;
      width: min(290px, 86vw); height: 100dvh;
      transform: translateX(-100%);
      transition: transform 0.22s ease;
      box-shadow: var(--shadow-md);
    }
    .sidebar.open { transform: translateX(0); }
    .sb-close-btn { display: inline-flex; }
    .main-pane { padding: 16px 14px 28px; max-width: 100%; }

    /* iOS Safari anti-zoom & touch targets */
    .input, .select, .textarea, .kanban-quick-sel {
      font-size: 16px !important;
      min-height: 44px;
    }
    .btn, .sb-link, .fpill, .stage-pill, .view-btn {
      min-height: 44px;
    }

    .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
    .kpi-grid-6 { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
    .kpi-card { padding: 12px 13px; }
    .kpi-val { font-size: 21px; }
    .card { padding: 15px; }

    /* Mobile Messaging Pattern for /inbox */
    .inbox-shell {
      display: block; height: auto; min-height: 0;
    }
    .inbox-shell .ibx-list-col {
      display: flex; min-height: 60dvh; max-height: calc(100dvh - 190px);
    }
    .inbox-shell #ibxThreadsCol { display: none; }
    .inbox-shell .ibx-ctx-col { display: none; }

    .inbox-shell[data-mobile-view="chat"] .ibx-list-col { display: none; }
    .inbox-shell[data-mobile-view="chat"] #ibxThreadsCol {
      display: flex;
      position: fixed;
      inset: 56px 0 0 0;
      z-index: 55;
      height: calc(100dvh - 56px);
      border-radius: 0;
      border-left: none;
      border-right: none;
      border-bottom: none;
    }
    .inbox-shell[data-mobile-view="chat"] .thread-head {
      padding: 10px 12px;
      flex-direction: column;
      align-items: stretch;
      gap: 8px;
    }
    .inbox-shell[data-mobile-view="chat"] .thread-head-left {
      width: 100%;
      flex: none;
      gap: 8px;
    }
    .inbox-shell[data-mobile-view="chat"] .thread-head-actions {
      width: 100%;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      padding-top: 8px;
      border-top: 1px solid var(--border);
    }
    .mobile-thread-btn {
      display: inline-flex; align-items: center; justify-content: center; gap: 5px;
      min-width: 44px; min-height: 44px; padding: 0 10px;
      background: var(--card-2); border: 1px solid var(--border); border-radius: 9px;
      color: var(--text); font-size: 12.5px; font-weight: 600; cursor: pointer; flex-shrink: 0;
    }
    .inbox-shell .ibx-ctx-col.mobile-open {
      display: flex;
      position: fixed;
      inset: auto 0 0 0;
      top: 12dvh;
      z-index: 860;
      border-radius: 18px 18px 0 0;
      box-shadow: var(--shadow-md);
      max-height: 88dvh;
    }
    .inbox-shell .ibx-ctx-col.mobile-open .ctx-mobile-head { display: flex; }

    /* Mobile CRM stage pills + horizontal snap */
    .crm-mobile-stages { display: flex; }
    .kanban-board {
      display: flex; overflow-x: auto; scroll-snap-type: x mandatory;
      gap: 12px; padding-bottom: 12px; -webkit-overflow-scrolling: touch;
    }
    .kanban-col {
      flex: 0 0 88vw; max-width: 380px; min-height: 360px; max-height: none;
      scroll-snap-align: start;
    }
    .kanban-board.single-stage { display: block; overflow-x: visible; }
    .kanban-board.single-stage .kanban-col {
      display: none; width: 100%; max-width: 100%; flex: none;
    }
    .kanban-board.single-stage .kanban-col.stage-selected { display: flex; }

    /* Compact mobile Auth so Google + form sit above the fold */
    .auth-split {
      grid-template-columns: 1fr;
      grid-template-rows: auto 1fr;
    }
    .auth-visual {
      padding: 16px 18px;
      gap: 0;
      border-right: none;
      border-bottom: 1px solid rgba(255, 255, 255, 0.08);
    }
    .auth-brand-row img { height: 28px; }
    .auth-copy, .auth-foot { display: none; }
    .auth-form-wrap { padding: 16px 14px 28px; align-items: flex-start; }
    .auth-card { padding: 20px 18px; }

    .crm-drawer { max-width: 100%; }
  }
</style>
"""


def _avatar_html(name: str, avatar_url: str, css_extra: str = "") -> str:
    safe_src = safe_avatar_src(avatar_url)
    if safe_src:
        return f'<img class="avatar-img {css_extra}" src="{html.escape(safe_src, quote=True)}" alt="Avatar">'
    initial = html.escape((name[:1] or "U").upper())
    return f'<div class="avatar {css_extra}">{initial}</div>'


def brand_logo_html(height: int = 30) -> str:
    return (
        f'<span class="alg-logo-pair">'
        f'<img class="alg-logo-light" src="/static/brand/logo-light.png" alt="Algorithm Soluciones" style="height:{height}px;">'
        f'<img class="alg-logo-dark" src="/static/brand/logo-dark.png" alt="Algorithm Soluciones" style="height:{height}px;">'
        f'</span>'
    )


def password_input_html(
    name: str,
    placeholder: str = "••••••••",
    autocomplete: str = "",
    required: bool = True,
    minlength: int | None = None,
    pw_check_id: str = "",
    input_id: str = "",
) -> str:
    attrs = [
        'class="input"',
        'type="password"',
        f'name="{html.escape(name, quote=True)}"',
        f'placeholder="{html.escape(placeholder, quote=True)}"',
    ]
    if input_id:
        attrs.append(f'id="{html.escape(input_id, quote=True)}"')
    if autocomplete:
        attrs.append(f'autocomplete="{html.escape(autocomplete, quote=True)}"')
    if pw_check_id:
        attrs.append(f'data-pw-check="{html.escape(pw_check_id, quote=True)}"')
    if minlength is not None:
        attrs.append(f'minlength="{int(minlength)}"')
    if required:
        attrs.append("required")
    return (
        '<div class="pw-field">'
        f'<input {" ".join(attrs)}>'
        '<button type="button" class="pw-toggle-btn" data-pw-toggle '
        'aria-label="Mostrar contraseña" aria-pressed="false">'
        f'{UI_ICONS["eye"]}'
        "</button>"
        "</div>"
    )


AUTH_PAGE_GUARD_SCRIPT = """
<script>
  (function() {
    var CHANNEL_NAME = "alg_auth_sync";
    var STORAGE_KEY = "alg_auth_event";

    function clearClientSessionState() {
      try { sessionStorage.removeItem("inbox_active_key"); } catch (e) {}
      try { sessionStorage.clear(); } catch (e) {}
    }

    function broadcastLogoutEvent() {
      var payload = { type: "logout", ts: Date.now() };
      try {
        if (typeof BroadcastChannel !== "undefined") {
          var bc = new BroadcastChannel(CHANNEL_NAME);
          bc.postMessage(payload);
          bc.close();
        }
      } catch (e) {}
      try {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(payload));
      } catch (e) {}
    }

    try {
      var params = new URLSearchParams(window.location.search || "");
      if (params.get("logged_out") === "1") {
        clearClientSessionState();
        broadcastLogoutEvent();
        if (window.history && typeof window.history.replaceState === "function") {
          params.delete("logged_out");
          var qs = params.toString();
          var cleanUrl = window.location.pathname + (qs ? ("?" + qs) : "");
          window.history.replaceState(null, "", cleanUrl);
        }
      }
    } catch (e) {}

    window.addEventListener("pageshow", function(ev) {
      var navEntries = (window.performance && window.performance.getEntriesByType)
        ? window.performance.getEntriesByType("navigation")
        : [];
      var isBf = !!(ev && ev.persisted) || (navEntries.length > 0 && navEntries[0].type === "back_forward");
      if (!isBf) return;
      if (window.location.pathname !== "/login" && window.location.pathname !== "/signup") return;
      fetch("/api/v1/auth/session", { method: "GET", cache: "no-store", credentials: "same-origin" })
        .then(function(r) { return r.ok ? r.json() : null; })
        .then(function(data) {
          if (data && data.authenticated) {
            window.location.replace(data.onboarding_completed ? "/inbox" : "/onboarding");
          }
        })
        .catch(function() {});
    });
  })();
</script>
"""


def build_session_guard_script(user_id: int | str = "", tenant_id: str = "") -> str:
    uid_js = json.dumps(str(user_id or ""))
    tid_js = json.dumps(str(tenant_id or ""))
    return f"""
<script>
  (function() {{
    var EXPECTED_UID = {uid_js};
    var EXPECTED_TID = {tid_js};
    var CHANNEL_NAME = "alg_auth_sync";
    var STORAGE_KEY = "alg_auth_event";
    var sockets = [];
    var timers = [];
    var logoutCallbacks = [];
    var redirecting = false;
    var bc = null;

    function clearClientSessionState() {{
      try {{ sessionStorage.removeItem("inbox_active_key"); }} catch (e) {{}}
      try {{ sessionStorage.clear(); }} catch (e) {{}}
    }}

    function stopAll() {{
      authApi.isLoggingOut = true;
      for (var i = 0; i < logoutCallbacks.length; i++) {{
        try {{ logoutCallbacks[i](); }} catch (e) {{}}
      }}
      for (var j = 0; j < timers.length; j++) {{
        try {{ clearInterval(timers[j]); clearTimeout(timers[j]); }} catch (e) {{}}
      }}
      timers = [];
      for (var k = 0; k < sockets.length; k++) {{
        try {{
          if (sockets[k] && sockets[k].readyState <= 1) {{
            sockets[k].close(1000, "client_logout");
          }}
        }} catch (e) {{}}
      }}
      sockets = [];
      clearClientSessionState();
    }}

    function redirectToLogin(targetUrl) {{
      if (redirecting) return;
      redirecting = true;
      try {{ document.documentElement.style.visibility = "hidden"; }} catch (e) {{}}
      stopAll();
      window.location.replace(targetUrl || "/login");
    }}

    function postSync(payload) {{
      try {{
        if (bc) bc.postMessage(payload);
      }} catch (e) {{}}
      try {{
        localStorage.setItem(STORAGE_KEY, JSON.stringify(payload));
      }} catch (e) {{}}
    }}

    function broadcastLogout() {{
      postSync({{ type: "logout", ts: Date.now() }});
    }}

    function handleSyncMessage(msg) {{
      if (!msg || typeof msg !== "object") return;
      if (msg.type === "logout") {{
        redirectToLogin("/login");
      }} else if (msg.type === "session_switched") {{
        if (EXPECTED_UID && (String(msg.uid || "") !== EXPECTED_UID || String(msg.tid || "") !== EXPECTED_TID)) {{
          try {{ document.documentElement.style.visibility = "hidden"; }} catch (e) {{}}
          stopAll();
          window.location.replace("/inbox");
        }}
      }}
    }}

    try {{
      if (typeof BroadcastChannel !== "undefined") {{
        bc = new BroadcastChannel(CHANNEL_NAME);
        bc.onmessage = function(ev) {{ handleSyncMessage(ev && ev.data); }};
      }}
    }} catch (e) {{}}

    window.addEventListener("storage", function(ev) {{
      if (!ev || ev.key !== STORAGE_KEY || !ev.newValue) return;
      try {{
        handleSyncMessage(JSON.parse(ev.newValue));
      }} catch (e) {{}}
    }});

    var authApi = {{
      isLoggingOut: false,
      expectedUid: EXPECTED_UID,
      expectedTid: EXPECTED_TID,
      registerWs: function(ws) {{
        if (ws && sockets.indexOf(ws) === -1) sockets.push(ws);
      }},
      unregisterWs: function(ws) {{
        var idx = sockets.indexOf(ws);
        if (idx !== -1) sockets.splice(idx, 1);
      }},
      registerTimer: function(id) {{
        if (id != null) timers.push(id);
      }},
      onLogout: function(fn) {{
        if (typeof fn === "function") logoutCallbacks.push(fn);
      }},
      stopAll: stopAll,
      broadcastLogout: broadcastLogout,
      redirectToLogin: redirectToLogin
    }};
    window.__algAuth = authApi;

    // Notify sibling tabs if account switched in this browser
    if (EXPECTED_UID) {{
      postSync({{ type: "session_switched", uid: EXPECTED_UID, tid: EXPECTED_TID, ts: Date.now() }});
    }}

    // Global fetch() 401 guard for all private /api/v1/* calls
    if (typeof window.fetch === "function") {{
      var origFetch = window.fetch.bind(window);
      window.fetch = function(input, init) {{
        var urlStr = typeof input === "string" ? input : ((input && input.url) || "");
        var isPrivateApi = urlStr.indexOf("/api/v1/") !== -1 && urlStr.indexOf("/api/v1/auth/login") === -1;
        return origFetch(input, init).then(function(res) {{
          if (isPrivateApi && res && res.status === 401 && !authApi.isLoggingOut) {{
            redirectToLogin("/login");
          }}
          return res;
        }});
      }};
    }}

    function verifyLiveSession(hideDuringCheck) {{
      if (redirecting) return;
      if (hideDuringCheck) {{
        try {{ document.documentElement.style.visibility = "hidden"; }} catch (e) {{}}
      }}
      fetch("/api/v1/auth/session", {{ method: "GET", cache: "no-store", credentials: "same-origin" }})
        .then(function(res) {{
          if (res.status === 401) {{
            redirectToLogin("/login");
            return null;
          }}
          return res.ok ? res.json() : null;
        }})
        .then(function(data) {{
          if (redirecting) return;
          if (!data || !data.authenticated) {{
            redirectToLogin("/login");
            return;
          }}
          if (EXPECTED_UID && (String(data.user_id || "") !== EXPECTED_UID || String(data.tenant_id || "") !== EXPECTED_TID)) {{
            stopAll();
            window.location.replace(data.onboarding_completed ? "/inbox" : "/onboarding");
            return;
          }}
          if (hideDuringCheck) {{
            try {{ document.documentElement.style.visibility = ""; }} catch (e) {{}}
          }}
        }})
        .catch(function() {{
          if (!redirecting && hideDuringCheck) {{
            try {{ document.documentElement.style.visibility = ""; }} catch (e) {{}}
          }}
        }});
    }}

    // Anti-bfcache & back/forward navigation guard
    window.addEventListener("pageshow", function(ev) {{
      var navEntries = (window.performance && window.performance.getEntriesByType)
        ? window.performance.getEntriesByType("navigation")
        : [];
      var isBackForward = !!(ev && ev.persisted) || (navEntries.length > 0 && navEntries[0].type === "back_forward");
      if (isBackForward) {{
        verifyLiveSession(true);
      }}
    }});

    // Intercept logout forms to close WS, wipe sessionStorage, and sync all open tabs
    document.addEventListener("submit", function(ev) {{
      var form = ev.target;
      if (!form || !form.getAttribute) return;
      var act = (form.getAttribute("action") || "").trim();
      if (act === "/logout" || act === "/account/logout-all") {{
        stopAll();
        broadcastLogout();
      }}
    }}, true);
  }})();
</script>
"""


def render_auth_shell(title: str, form_card_html: str, extra_scripts: str = "") -> str:
    chk = UI_ICONS["check"]
    return f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
      <meta charset="UTF-8">
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
      <title>{html.escape(title)} — Algorithm Soluciones</title>
      {BRAND_HEAD_ASSETS}
      {THEME_INIT_SCRIPT}
      {SAAS_CSS}
    </head>
    <body>
      <main class="auth-split">
        <section class="auth-visual">
          <div class="auth-brand-row">
            <img src="/static/brand/logo-dark.png" alt="Algorithm Soluciones">
            <span class="auth-brand-tag">Growth OS</span>
          </div>
          <div class="auth-copy">
            <div class="auth-eyebrow">Tu operación comercial, en un solo lugar</div>
            <h1>Convierte procesos en crecimiento.</h1>
            <p>
              Centraliza WhatsApp, Instagram, Messenger, Google Ads, CRM, embudos de seguimiento, inventario y órdenes con trazabilidad real para todo tu equipo.
            </p>
            <ul class="auth-benefits">
              <li><span class="b-ico">{chk}</span><span>Inbox omnicanal con control humano en un toque</span></li>
              <li><span class="b-ico">{chk}</span><span>CRM visual con atribución directa de campañas</span></li>
              <li><span class="b-ico">{chk}</span><span>Seguimientos automáticos, stock y permisos por rol</span></li>
            </ul>
          </div>
          <div class="auth-foot">© 2026 Algorithm Soluciones</div>
        </section>
        <section class="auth-form-wrap">
          <div class="auth-card">
            {form_card_html}
          </div>
        </section>
      </main>
      {PASSWORD_TOGGLE_SCRIPT}
      {AUTH_PAGE_GUARD_SCRIPT}
      {extra_scripts}
    </body>
    </html>
    """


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
    is_superadmin: bool = False,
    has_active_plan: bool = True,
    plan_label: str = "",
    vip_setup_status: str = "none",
    user_id: int | str = "",
    tenant_id: str = "",
    csrf_token: str = "",
) -> str:
    role = normalize_role(user_role)
    display_name = (user_name or user_email.split("@")[0].title())[:40]
    role_badges = {
        "owner": '<span class="role-pill role-owner">Dueño</span>',
        "admin": '<span class="role-pill role-admin">Admin</span>',
        "agent": '<span class="role-pill role-agent">Agente</span>',
    }
    role_badge = role_badges[role]
    if is_superadmin:
        role_badge += ' <span class="role-pill role-super">Superadmin</span>'

    safe_logo = safe_avatar_src(company_logo)
    logo_html = (
        f'<img src="{html.escape(safe_logo, quote=True)}" alt="Logo">'
        if safe_logo
        else html.escape((company[:2] or "AS").upper())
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
        operacion_links += _link("funnels", "/funnels", "Embudos Comerciales")
    if has_permission(role, "agents.manage"):
        operacion_links += _link("agents", "/agents", "Canales y Asistentes")
        operacion_links += _link("templates", "/templates", "Plantillas WhatsApp")
    operacion_links += _link("knowledge", "/knowledge", "Base de Conocimiento")

    admin_links = ""
    if has_permission(role, "team.manage_agents"):
        admin_links += _link("team", "/team", "Equipo y Accesos")
    if has_permission(role, "billing.manage"):
        admin_links += _link("billing", "/billing", "Pagos y Suscripción")
    if has_permission(role, "settings.manage"):
        admin_links += _link("settings", "/settings", "Configuración e Integraciones")
    if is_superadmin:
        admin_links += _link("superadmin", "/superadmin", "Control Superadmin")

    admin_section = (
        f'<div class="sb-sec">Empresa</div><nav class="sb-nav">{admin_links}</nav>'
        if admin_links
        else ""
    )
    cuenta_section = (
        '<div class="sb-sec">Cuenta</div>'
        '<nav class="sb-nav">' + _link("account", "/account", "Mi Perfil") + "</nav>"
    )

    plan_banner_html = ""
    paywall_modal_html = ""
    if not has_active_plan and active_tab != "billing":
        plan_banner_html = f"""
        <div class="plan-banner" role="status">
          <div class="plan-banner-copy">
            <span class="lock-chip">{UI_ICONS["lock"]}<span>Modo Exploración</span></span>
            <div style="font-size:13px;color:var(--text);">
              <strong>Tu cuenta aún no tiene un plan activo.</strong> Recorre el panel libremente y activa una suscripción para conectar WhatsApp/IG/FB y encender las respuestas con IA.
            </div>
          </div>
          <div class="plan-banner-actions">
            <a href="/billing" class="btn btn-primary" style="padding:7px 14px;min-height:36px;font-size:12.5px;">Activar plan</a>
            <a href="/billing#vip-setup" class="btn btn-ghost" style="padding:7px 14px;min-height:36px;font-size:12.5px;">Configuración Llave en Mano</a>
          </div>
        </div>
        """

    if not has_active_plan:
        paywall_modal_html = f"""
        <div id="paywallModalBackdrop" class="pw-modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="pwModalTitle">
          <div class="pw-modal">
            <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:10px;">
              <div class="lock-chip">{UI_ICONS["lock"]}<span>Función de plan activo</span></div>
              <button type="button" id="pwModalClose" class="btn btn-ghost" style="padding:4px 9px;min-height:34px;" aria-label="Cerrar">{UI_ICONS["x"]}</button>
            </div>
            <h2 id="pwModalTitle" style="margin:4px 0 8px;font-size:21px;">Activa tu plan para usar esta herramienta</h2>
            <p id="pwModalDesc" style="margin:0 0 18px;font-size:13.5px;color:var(--muted);line-height:1.55;">
              En Modo Exploración puedes recorrer todo el panel. Para conectar canales oficiales, usar la IA en vivo, disparar embudos o invitar a tu equipo, elige tu plan mensual o contrata la Configuración Inicial Llave en Mano por Especialistas.
            </p>
            <div style="display:flex;flex-direction:column;gap:8px;">
              <a href="/billing" class="btn btn-primary" style="width:100%;min-height:42px;">Ver planes y activar ahora</a>
              <a href="/billing#vip-setup" class="btn btn-ghost" style="width:100%;min-height:40px;">Implementación por especialistas (3 niveles desde $1,000 USD)</a>
            </div>
          </div>
        </div>
        <script>
          (function() {{
            var bd = document.getElementById("paywallModalBackdrop");
            var closeBtn = document.getElementById("pwModalClose");
            var descEl = document.getElementById("pwModalDesc");
            if (!bd) return;
            function openModal(featureName) {{
              if (descEl && featureName) {{
                descEl.textContent = "Para habilitar " + featureName + " necesitas un plan activo. Activa tu suscripción en Pagos y Suscripción o solicita nuestra Configuración Inicial Llave en Mano.";
              }}
              bd.classList.add("open");
            }}
            function closeModal() {{ bd.classList.remove("open"); }}
            document.addEventListener("click", function(ev) {{
              var el = ev.target && ev.target.closest ? ev.target.closest("[data-paywall-lock]") : null;
              if (!el) return;
              ev.preventDefault();
              ev.stopPropagation();
              openModal(el.getAttribute("data-paywall-lock") || "");
            }});
            if (closeBtn) closeBtn.addEventListener("click", closeModal);
            bd.addEventListener("click", function(ev) {{ if (ev.target === bd) closeModal(); }});
            document.addEventListener("keydown", function(ev) {{ if (ev.key === "Escape") closeModal(); }});
          }})();
        </script>
        """

    sb_sub_label = "Superadmin · Acceso total" if is_superadmin else (plan_label or "Modo Exploración")

    return f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
      <meta charset="UTF-8">
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
      <title>{html.escape(title)} — {html.escape(company)}</title>
      {BRAND_HEAD_ASSETS}
      {THEME_INIT_SCRIPT}
      {SAAS_CSS}
      {build_session_guard_script(user_id=user_id, tenant_id=tenant_id)}
    </head>
    <body>
      <header class="mobile-topbar">
        <div class="mobile-topbar-left">
          <button type="button" id="mobileNavToggle" class="mobile-menu-btn" aria-label="Abrir navegación" aria-expanded="false">{UI_ICONS["menu"]}</button>
          <a href="/inbox" style="text-decoration:none;display:inline-flex;align-items:center;">{brand_logo_html(24)}</a>
        </div>
        <div class="mobile-topbar-title">{html.escape(title)}</div>
      </header>
      <div id="sidebarScrim" class="sidebar-scrim" aria-hidden="true"></div>
      <div class="app-shell">
        <aside id="appSidebar" class="sidebar">
          <div class="sb-head-row">
            <a href="/inbox" class="sb-brand-link">
              {brand_logo_html(28)}
              <div class="sb-workspace-row">
                <div class="sb-logo">{logo_html}</div>
                <div style="min-width:0;">
                  <div class="sb-company" title="{html.escape(company, quote=True)}">{html.escape(company)}</div>
                  <div class="sb-sub">{html.escape(sb_sub_label)}</div>
                </div>
              </div>
            </a>
            <button type="button" id="sidebarCloseBtn" class="sb-close-btn" aria-label="Cerrar menú">{UI_ICONS["x"]}</button>
          </div>

          <div class="sb-sec">Operación</div>
          <nav class="sb-nav">{operacion_links}</nav>

          {admin_section}
          {cuenta_section}

          <div class="sb-foot">
            <a href="/account" class="sb-profile">
              {_avatar_html(display_name, user_avatar)}
              <div style="min-width:0;">
                <div style="font-size:12.5px;font-weight:700;color:var(--heading);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">{html.escape(display_name)}</div>
                <div style="font-size:10.5px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">{html.escape(user_email)}</div>
                {role_badge}
              </div>
            </a>
            <a href="/" class="sb-link" style="font-size:12px;padding:7px 10px;">
              {UI_ICONS["globe"]}<span>Sitio principal</span>
            </a>
            <button type="button" id="themeToggleBtn" class="btn btn-ghost" style="width:100%;font-size:12px;">{UI_ICONS["moon"]}<span>Modo oscuro</span></button>
            <form method="post" action="/logout" style="margin:0;">
              <input type="hidden" name="csrf_token" value="{html.escape(csrf_token, quote=True)}">
              <button type="submit" class="btn btn-ghost" style="width:100%;font-size:12px;color:var(--danger);">{UI_ICONS["logout"]}<span>Cerrar sesión</span></button>
            </form>
          </div>
        </aside>
        <main class="main-pane">{plan_banner_html}{body}</main>
      </div>
      {paywall_modal_html}
      {THEME_TOGGLE_SCRIPT}
      {PASSWORD_TOGGLE_SCRIPT}
    </body>
    </html>
    """


def render_landing_page() -> str:
    cta_label = f"Probar {FREE_TRIAL_DAYS} días" if FREE_TRIAL_DAYS > 0 else "Crear cuenta empresarial"
    return f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
      <meta charset="UTF-8">
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
      <title>Algorithm Soluciones — Growth OS | Operación Comercial y CRM</title>
      {BRAND_HEAD_ASSETS}
      {THEME_INIT_SCRIPT}
      {SAAS_CSS}
    </head>
    <body style="display:flex;justify-content:center;align-items:center;min-height:100dvh;padding:24px;">
      <div class="card" style="max-width:640px;width:100%;text-align:center;padding:42px 32px;">
        <div style="display:flex;justify-content:center;margin-bottom:20px;">{brand_logo_html(38)}</div>
        <div class="badge" style="background:var(--brand-soft);color:var(--brand);border-color:var(--brand-border);margin-bottom:14px;">Algorithm · Growth OS</div>
        <h1 style="margin:0 0 12px;font-size:32px;letter-spacing:-0.03em;">Tu operación comercial, en un solo lugar</h1>
        <p style="color:var(--muted);font-size:15px;margin:0 0 26px;">
          Atiende WhatsApp, Instagram, Messenger y formularios de Google Ads desde un solo panel, gestiona tu CRM visual, controla inventario y coordina a todo tu equipo con seguridad empresarial.
        </p>
        <div style="display:flex;gap:12px;justify-content:center;flex-wrap:wrap;">
          <a href="/signup" class="btn btn-primary" style="padding:11px 22px;">{cta_label}</a>
          <a href="/login" class="btn btn-ghost" style="padding:11px 22px;">Iniciar sesión</a>
        </div>
      </div>
    </body>
    </html>
    """
