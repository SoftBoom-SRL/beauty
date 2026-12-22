"""La forma delle risposte del negozio: impostazioni, vetrina, ordini (dashboard e web app)."""

from django.utils import timezone

from . import services
from .models import ShopListing, ShopOrder, ShopSettings
from .orders import checkout_open, refund_due, refunded_amount


def _image_url(listing: ShopListing):
    return listing.image.url if listing.image else None


def settings_out(salon, shop_settings: ShopSettings) -> dict:
    ready = services.payments_ready(salon)
    return {
        "enabled": shop_settings.enabled,
        "pickup_enabled": shop_settings.pickup_enabled,
        "shipping_enabled": shop_settings.shipping_enabled,
        "shipping_cost": shop_settings.shipping_cost,
        "free_shipping_over": shop_settings.free_shipping_over,
        "terms_it": shop_settings.terms_it,
        "terms_en": shop_settings.terms_en,
        "notify_email": shop_settings.notify_email,
        "payments_ready": ready,
        "open": bool(shop_settings.enabled) and ready,
    }


def listing_out(listing: ShopListing) -> dict:
    product = listing.product
    return {
        "id": listing.id,
        "product_id": product.id,
        "product_name": product.name,
        "brand": product.brand,
        "sku": product.sku,
        "product_active": product.active,
        "usage": product.usage,
        "sale_price": product.sale_price,
        # Quella che vende il negozio (con le giacenze per sede, della sede
        # dell'ordine online), non il totale del salone: `services.shop_stock`.
        "stock_qty": services.shop_stock(product),
        "title_it": listing.title_it,
        "title_en": listing.title_en,
        "description_it": listing.description_it,
        "description_en": listing.description_en,
        "image_url": _image_url(listing),
        "online_price": listing.online_price,
        "price": listing.price,
        "active": listing.active,
        "order": listing.order,
    }


def public_listing_out(listing: ShopListing, reserved: dict) -> dict:
    product = listing.product
    left = services.available_qty(product, reserved)
    return {
        "id": listing.id,
        "title_it": listing.title_it or product.name,
        "title_en": listing.title_en or listing.title_it or product.name,
        "description_it": listing.description_it,
        "description_en": listing.description_en or listing.description_it,
        "brand": product.brand,
        "image_url": _image_url(listing),
        "price": listing.price,
        "in_stock": left > 0,
        # Quanti se ne possono mettere nel carrello: non la giacenza vera.
        "max_qty": min(left, services.MAX_LINE_QTY),
    }


def public_shop_out(salon, shop_settings: ShopSettings) -> dict:
    from apps.core.services import default_location

    location = default_location(salon)
    return {
        "pickup_enabled": shop_settings.pickup_enabled,
        "shipping_enabled": shop_settings.shipping_enabled,
        "shipping_cost": shop_settings.shipping_cost,
        "free_shipping_over": shop_settings.free_shipping_over,
        "terms_it": shop_settings.terms_it,
        "terms_en": shop_settings.terms_en or shop_settings.terms_it,
        "pickup_address": location.address if location else "",
        "max_line_qty": services.MAX_LINE_QTY,
    }


def _line_out(line) -> dict:
    return {
        "id": line.id,
        "listing_id": line.listing_id,
        "product_id": line.product_id,
        "name": line.name,
        "qty": line.qty,
        "unit_price": line.unit_price,
        "amount": line.amount,
    }


def order_out(order: ShopOrder, *, now=None) -> dict:
    """L'ordine per la dashboard: tutto, cliente e vendita compresi."""
    now = now or timezone.now()
    client = order.client
    return {
        **client_order_out(order, now=now),
        "client_id": order.client_id,
        "client_name": client.full_name if client else "",
        "client_phone": client.contact_phone if client else "",
        "client_email": client.email if client else "",
        "sale_id": order.sale_id,
        "refund_status": order.refund_status,
        "refund_due": refund_due(order),
        "refunded_amount": refunded_amount(order),
        "shipping_phone": order.shipping_phone,
        "ready_at": order.ready_at,
        "shipped_at": order.shipped_at,
        "completed_at": order.completed_at,
        "cancelled_at": order.cancelled_at,
        "refunded_at": order.refunded_at,
    }


def client_order_out(order: ShopOrder, *, now=None) -> dict:
    """L'ordine come lo vede la cliente nella web app (il link per pagare solo se è ancora aperto)."""
    usable = checkout_open(order, now)
    return {
        "id": order.id,
        "code": order.code,
        "status": order.status,
        "fulfilment": order.fulfilment,
        "shipping_name": order.shipping_name,
        "shipping_address": order.shipping_address,
        "shipping_zip": order.shipping_zip,
        "shipping_city": order.shipping_city,
        "shipping_province": order.shipping_province,
        "notes": order.notes,
        "tracking": order.tracking,
        "subtotal": order.subtotal,
        "shipping_cost": order.shipping_cost,
        "total": order.total,
        "cancel_reason": order.cancel_reason,
        "created_at": order.created_at,
        "paid_at": order.paid_at,
        "checkout_url": order.checkout_url if usable else "",
        "checkout_expires_at": order.checkout_expires_at if usable else None,
        "lines": [_line_out(line) for line in order.lines.all()],
    }
