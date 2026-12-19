ROLE_RANK = {
    "owner": 3,
    "admin": 2,
    "agent": 1,
}

ROLE_LABELS = {
    "owner": "Dueño",
    "admin": "Administrador",
    "agent": "Agente",
}

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "owner": {
        "billing.manage",
        "settings.manage",
        "team.manage_admins",
        "team.manage_agents",
        "agents.manage",
        "funnels.manage",
        "knowledge.edit",
        "inventory.manage",
        "inventory.count_submit",
        "inventory.count_approve",
        "orders.view",
        "orders.create",
        "orders.manage",
        "reports.export_csv",
        "inbox.operate",
        "inbox.simulate",
    },
    "admin": {
        "team.manage_agents",
        "agents.manage",
        "funnels.manage",
        "knowledge.edit",
        "inventory.manage",
        "inventory.count_submit",
        "inventory.count_approve",
        "orders.view",
        "orders.create",
        "orders.manage",
        "reports.export_csv",
        "inbox.operate",
        "inbox.simulate",
    },
    "agent": {
        "inbox.operate",
        "orders.view",
        "orders.create",
        "inventory.count_submit",
    },
}


def normalize_role(role: str | None) -> str:
    clean = (role or "").strip().lower()
    return clean if clean in ROLE_RANK else "agent"


def has_permission(role: str | None, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(normalize_role(role), set())


def can_manage_target(actor_role: str | None, target_role: str | None) -> bool:
    a = normalize_role(actor_role)
    t = normalize_role(target_role)
    if a == "owner":
        return True
    return ROLE_RANK[a] > ROLE_RANK[t]


def assignable_roles_for(actor_role: str | None) -> list[tuple[str, str]]:
    a = normalize_role(actor_role)
    if a == "owner":
        return [
            ("agent", "🎧 Empleado / Agente (Operación diaria)"),
            ("admin", "🛡️ Administrador Empleado (Operación + Equipo + Stock, sin pagos SaaS)"),
            ("owner", "👑 Co-Dueño (Acceso total + Facturación y API Keys)"),
        ]
    if a == "admin":
        return [
            ("agent", "🎧 Empleado / Agente (Operación diaria)"),
        ]
    return []