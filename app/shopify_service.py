import base64
import hashlib
import hmac
import re
import httpx
from app.config import ALLOW_INSECURE_WEBHOOK, IS_PRODUCTION

_SHOPIFY_DOMAIN_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}\.myshopify\.com$")


def sanitize_shopify_domain(shop_domain: str) -> str:
    """Valida estrictamente que el dominio sea *.myshopify.com para prevenir SSRF y robo de token."""
    clean = (shop_domain or "").strip().lower()
    clean = re.sub(r"^https?://", "", clean).split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].strip()
    return clean if _SHOPIFY_DOMAIN_RE.fullmatch(clean) else ""


def verify_shopify_hmac(raw_body: bytes, hmac_header: str | None, shopify_secret: str) -> bool:
    """Strictly verifies Shopify X-Shopify-Hmac-Sha256 header. Never allows unsigned webhooks in production."""
    if not shopify_secret:
        return (not IS_PRODUCTION) and ALLOW_INSECURE_WEBHOOK
    if not hmac_header:
        return False
    digest = hmac.new(shopify_secret.encode("utf-8"), raw_body, hashlib.sha256).digest()
    computed = base64.b64encode(digest).decode("utf-8")
    return hmac.compare_digest(computed, hmac_header)


async def lookup_shopify_order(
    shop_domain: str, access_token: str, order_query: str
) -> str:
    safe_domain = sanitize_shopify_domain(shop_domain)
    if not safe_domain or not access_token:
        return "La tienda Shopify aún no está conectada con un dominio válido (*.myshopify.com)."

    clean_num = order_query.replace("#", "").strip()[:32]
    url = f"https://{safe_domain}/admin/api/2025-10/orders.json"
    headers = {"X-Shopify-Access-Token": access_token}
    params = {"name": clean_num, "status": "any", "limit": 1}

    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
        res = await client.get(url, headers=headers, params=params)
        if res.status_code >= 400:
            return f"No se pudo consultar Shopify ({res.status_code})."
        orders = res.json().get("orders", [])

    if not orders:
        return f"No encontramos ningún pedido con el número #{clean_num} en {safe_domain}."

    order = orders[0]
    fin_status = order.get("financial_status", "pending")
    fulfillment = order.get("fulfillment_status") or "En preparación"
    total = f"{order.get('total_price', '')} {order.get('currency', '')}"
    tracking_urls = [
        f["tracking_url"] for f in order.get("fulfillments", []) if f.get("tracking_url")
    ]
    track_txt = f" | Rastreo: {', '.join(tracking_urls)}" if tracking_urls else ""
    return f"Pedido {order.get('name')}: Pago={fin_status}, Envío={fulfillment}, Total={total}{track_txt}"


async def search_shopify_products(
    shop_domain: str, access_token: str, keyword: str
) -> str:
    safe_domain = sanitize_shopify_domain(shop_domain)
    if not safe_domain or not access_token:
        return "Catálogo Shopify no conectado todavía."

    url = f"https://{safe_domain}/admin/api/2025-10/products.json"
    headers = {"X-Shopify-Access-Token": access_token}
    params = {"title": keyword.strip()[:80], "status": "active", "limit": 5}

    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
        res = await client.get(url, headers=headers, params=params)
        if res.status_code >= 400:
            return f"Error consultando catálogo Shopify ({res.status_code})."
        products = res.json().get("products", [])

    if not products:
        return f"No se encontraron productos activos que coincidan con '{keyword}'."

    lines = []
    for p in products:
        variants = p.get("variants", [])
        price = variants[0].get("price", "N/A") if variants else "N/A"
        stock = sum(int(v.get("inventory_quantity") or 0) for v in variants)
        lines.append(f"- {p.get('title')}: ${price} (Stock disponible: {stock})")
    return "\n".join(lines)
