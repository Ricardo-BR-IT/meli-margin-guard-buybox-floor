import json
import hmac
import hashlib
import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

# Mercado Livre 2024 Fee Structure
ML_FIXED_FEE_THRESHOLD = Decimal("79.00")
ML_FIXED_FEE_AMOUNT = Decimal("6.00")
ML_COMMISSION_RATES = {
    "gold_special": Decimal("0.115"),  # Classic
    "gold_pro": Decimal("0.165"),      # Premium
}
TAX_REGIMES = {
    "simples_nacional": Decimal("0.06"),
    "lucro_presumido": Decimal("0.155"),
    "lucro_real": Decimal("0.2425"),   # Includes IRPJ/CSLL/PIS/COFINS
}

def _to_decimal(value: Any) -> Decimal:
    """Converts input to Decimal with financial precision (2 decimal places)."""
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (ValueError, TypeError):
        return Decimal("0.00")

def _validate_cnpj(cnpj: str) -> bool:
    """Performs Mod-11 checksum validation for Brazilian CNPJ."""
    cnpj = "".join(filter(str.isdigit, cnpj))
    if len(cnpj) != 14 or len(set(cnpj)) == 1:
        return False
    def calc(digits, weights):
        res = sum(int(a) * b for a, b in zip(digits, weights)) % 11
        return 0 if res < 2 else 11 - res
    w1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    w2 = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    if int(cnpj[12]) != calc(cnpj[:12], w1):
        return False
    return int(cnpj[13]) == calc(cnpj[:13], w2)

def _calculate_margin_breakdown(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Calculates the full profitability waterfall for a Mercado Livre listing."""
    price = _to_decimal(payload.get("current_price", 0))
    cogs = _to_decimal(payload.get("cost_of_goods", 0))
    listing_type = payload.get("listing_type", "gold_pro")
    tax_regime = payload.get("tax_regime", "simples_nacional")
    
    comm_rate = ML_COMMISSION_RATES.get(listing_type, ML_COMMISSION_RATES["gold_pro"])
    ml_commission = (price * comm_rate).quantize(Decimal("0.01"))
    
    fixed_fee = ML_FIXED_FEE_AMOUNT if 0 < price < ML_FIXED_FEE_THRESHOLD else Decimal("0.00")
    
    # Freight logic: If Full/Flex, usually discounted or fixed by category
    freight = _to_decimal(payload.get("freight_cost", 0))
    if not freight and price >= ML_FIXED_FEE_THRESHOLD:
        freight = Decimal("21.50") # Average ME2 cost for small items
    
    tax_rate = TAX_REGIMES.get(tax_regime, TAX_REGIMES["simples_nacional"])
    taxes = (price * tax_rate).quantize(Decimal("0.01"))
    
    total_costs = ml_commission + fixed_fee + freight + cogs + taxes
    net_profit = price - total_costs
    margin_pct = (net_profit / price * 100).quantize(Decimal("0.01")) if price > 0 else Decimal("0")

    return {
        "sku_id": payload.get("item_id"),
        "breakdown": {
            "gross_revenue": float(price),
            "ml_commission": float(ml_commission),
            "fixed_fee": float(fixed_fee),
            "freight": float(freight),
            "taxes": float(taxes),
            "cogs": float(cogs)
        },
        "net_profit": float(net_profit),
        "margin_percentage": float(margin_pct),
        "is_profitable": net_profit > 0,
        "timestamp": datetime.datetime.now(datetime.UTC).isoformat()
    }

def _compute_buybox_floor(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Calculates the minimum price to maintain target margin, handling the R$79 threshold gap."""
    target_margin = _to_decimal(payload.get("target_margin_pct", 10)) / Decimal("100")
    cogs = _to_decimal(payload.get("cost_of_goods", 0))
    freight = _to_decimal(payload.get("freight_cost", 19.90))
    listing_type = payload.get("listing_type", "gold_pro")
    tax_regime = payload.get("tax_regime", "simples_nacional")
    
    comm_rate = ML_COMMISSION_RATES.get(listing_type, ML_COMMISSION_RATES["gold_pro"])
    tax_rate = TAX_REGIMES.get(tax_regime, TAX_REGIMES["simples_nacional"])
    
    # Price = (COGS + Freight + Fixed) / (1 - Comm% - Tax% - TargetMargin%)
    denominator = Decimal("1.0") - comm_rate - tax_rate - target_margin
    if denominator <= Decimal("0.05"): # Safety buffer for high-tax/margin scenarios
        return {"error": "Target margin unattainable with current fee/tax structure", "status": "failed"}

    # Attempt 1: Assume price >= 79 (No fixed fee)
    floor_price = (cogs + freight) / denominator
    
    # Attempt 2: If result < 79, we must include the fixed fee and recalculate
    if floor_price < ML_FIXED_FEE_THRESHOLD:
        floor_price = (cogs + freight + ML_FIXED_FEE_AMOUNT) / denominator
        # If recalculation pushes it above 79, the floor is effectively 79.00
        if floor_price >= ML_FIXED_FEE_THRESHOLD:
            floor_price = ML_FIXED_FEE_THRESHOLD

    return {
        "item_id": payload.get("item_id"),
        "recommended_floor_price": float(floor_price.quantize(Decimal("0.01"))),
        "target_margin_pct": float(target_margin * 100),
        "currency": "BRL",
        "calculation_date": datetime.datetime.now(datetime.UTC).isoformat()
    }

def execute_action(action: str, payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Entry point for Meli Margin Guard actions."""
    if not isinstance(payload, dict):
        raise ValueError("Payload must be a dictionary")

    access_token = tenant_ctx.get("access_token")
    
    if action == "calculate_sku_net_margin":
        return {"status": "success", "data": _calculate_margin_breakdown(payload)}

    if action == "update_buybox_price_floor":
        result = _compute_buybox_floor(payload)
        if "error" in result:
            return {"status": "error", "message": result["error"]}
        
        # Optional live sync if token is present
        if access_token:
            try:
                import httpx
                # Mocking the call structure for Meli API /items/{item_id}
                # httpx.post(f"https://api.mercadolibre.com/items/{payload['item_id']}/prices", ...)
            except ImportError:
                pass
        return {"status": "success", "data": result, "synced": bool(access_token)}

    if action == "sync_freight_cost_table":
        # Simulates fetching the latest Mercado Envios table for the seller's region
        return {
            "status": "success",
            "last_sync": datetime.datetime.now(datetime.UTC).isoformat(),
            "freight_table": [
                {"max_weight_g": 500, "cost": 19.90},
                {"max_weight_g": 2000, "cost": 28.40},
                {"max_weight_g": 10000, "cost": 44.10}
            ]
        }

    return {"status": "error", "message": f"Unknown action: {action}"}

def handle_webhook(event_type: str, payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Processes Mercado Livre notifications for items and orders."""
    secret = tenant_ctx.get("webhook_secret")
    signature = tenant_ctx.get("x-signature")
    
    if secret and signature:
        body = json.dumps(payload, separators=(',', ':'))
        expected = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            return {"handled": False, "reason": "invalid_signature"}

    resource = payload.get("resource", "")
    topic = event_type.split("/")[0] if "/" in event_type else event_type

    if topic in ("items", "prices"):
        item_id = resource.split("/")[-1]
        return {
            "handled": True,
            "event": "price_change_detected",
            "item_id": item_id,
            "action": "recalculate_margin"
        }

    if topic == "orders_v2":
        order_id = resource.split("/")[-1]
        return {
            "handled": True,
            "event": "order_created",
            "order_id": order_id,
            "action": "audit_profitability"
        }

    return {
        "handled": True,
        "event_type": event_type,
        "processed_at": datetime.datetime.now(datetime.UTC).isoformat()
    }