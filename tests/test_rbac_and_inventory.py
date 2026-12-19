from app.core.permissions import (
    assignable_roles_for,
    can_manage_target,
    has_permission,
)
from app.modules.orders.exports import build_accountant_csv


def test_three_tier_rbac_matrix():
    assert has_permission("owner", "billing.manage")
    assert has_permission("owner", "settings.manage")
    assert has_permission("owner", "team.manage_admins")
    assert has_permission("owner", "inventory.count_approve")
    assert has_permission("owner", "reports.export_csv")

    assert not has_permission("admin", "billing.manage")
    assert not has_permission("admin", "settings.manage")
    assert not has_permission("admin", "team.manage_admins")
    assert has_permission("admin", "team.manage_agents")
    assert has_permission("admin", "inventory.count_approve")
    assert has_permission("admin", "reports.export_csv")
    assert has_permission("admin", "agents.manage")

    assert has_permission("agent", "inbox.operate")
    assert has_permission("agent", "orders.create")
    assert has_permission("agent", "inventory.count_submit")
    assert not has_permission("agent", "inventory.count_approve")
    assert not has_permission("agent", "reports.export_csv")
    assert not has_permission("agent", "billing.manage")
    assert not has_permission("agent", "team.manage_agents")


def test_role_hierarchy_prevents_privilege_escalation():
    assert can_manage_target("owner", "admin")
    assert can_manage_target("owner", "agent")
    assert can_manage_target("admin", "agent")
    assert not can_manage_target("admin", "admin")
    assert not can_manage_target("admin", "owner")
    assert not can_manage_target("agent", "agent")

    admin_roles = {r for r, _ in assignable_roles_for("admin")}
    assert admin_roles == {"agent"}


def test_accountant_csv_bom_and_formula_injection_protection():
    sample = [
        {
            "order_number": "ORD-001",
            "order_date_utc": "2026-12-18 18:00",
            "paid_at_utc": "2026-12-18 18:05",
            "channel": "whatsapp",
            "customer_name": '=HYPERLINK("http://evil.com","Click")',
            "customer_email": "cliente@demo.com",
            "customer_phone": "+34600111222",
            "items_summary": "2x Camiseta Negra",
            "subtotal_cents": 5000,
            "shipping_cents": 500,
            "discount_cents": 0,
            "total_cents": 5500,
            "currency": "EUR",
            "payment_status": "paid",
            "payment_method": "stripe",
            "external_payment_id": "pi_3Qx123",
            "order_status": "shipped",
            "carrier": "DHL",
            "tracking_number": "DHL998877",
            "shipping_status": "in_transit",
            "handled_by": "Laura Pérez",
        }
    ]
    raw = build_accountant_csv(sample)
    text = raw.decode("utf-8")
    assert text.startswith("\ufeff")
    assert "'=HYPERLINK" in text
    assert "55.00" in text
    assert "pi_3Qx123" in text