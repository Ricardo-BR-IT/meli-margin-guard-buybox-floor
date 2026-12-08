import pytest
import json
import hmac
import hashlib
from datetime import datetime, UTC
from decimal import Decimal
from handler import execute_action, handle_webhook

@pytest.fixture
def tenant_ctx():
    """Standard tenant context for testing."""
    return {
        "tenant_id": "tenant_99",
        "access_token": "v1.mock_token_xyz",
        "webhook_secret": "super-secret-key",
        "region": "BR"
    }

def test_calculate_sku_net_margin_standard_payload(tenant_ctx):
    """
    Requirement 1: Test primary action with specific sample payload.
    Verifies the R$79.00 threshold logic (fixed fee applied) and rounding.
    """
    payload = {
        "item_id": "MLB349281002",
        "listing_type": "gold_pro",
        "current_price": 78.90,
        "cost_of_goods": 32.50,
        "tax_regime": "simples_nacional",
        "shipping_method": "mercado_envios_full"
    }
    
    response = execute_action("calculate_sku_net_margin", payload, tenant_ctx)
    
    assert response["status"] == "success"
    data = response["data"]
    assert data["sku_id"] == "MLB349281002"
    
    # Calculations:
    # Price: 78.90 (< 79.00 threshold)
    # ML Commission (gold_pro: 16.5%): 78.90 * 0.165 = 13.0185 -> 13.02
    # Fixed Fee: 6.00 (applied because price < 79)
    # Freight: 0.00 (not provided and price < 79)
    # Taxes (simples: 6%): 78.90 * 0.06 = 4.734 -> 4.73
    # COGS: 32.50
    # Total Costs: 13.02 + 6.00 + 0.00 + 4.73 + 32.50 = 56.25
    # Net Profit: 78.90 - 56.25 = 22.65
    # Margin %: (22.65 / 78.90) * 100 = 28.707... -> 28.71
    
    breakdown = data["breakdown"]
    assert breakdown["ml_commission"] == 13.02
    assert breakdown["fixed_fee"] == 6.00
    assert breakdown["taxes"] == 4.73
    assert data["net_profit"] == 22.65
    assert data["margin_percentage"] == 28.71
    assert data["is_profitable"] is True
    assert "timestamp" in data

def test_secondary_actions_and_edge_cases(tenant_ctx):
    """
    Requirement 2: Test sync_freight_cost_table and update_buybox_price_floor.
    Includes realistic B2B scenarios like high-tax regimes.
    """
    # Test Freight Sync
    sync_res = execute_action("sync_freight_cost_table", {}, tenant_ctx)
    assert sync_res["status"] == "success"
    assert len(sync_res["freight_table"]) == 3
    assert sync_res["freight_table"][0]["cost"] == 19.90

    # Test Buybox Floor Calculation (Lucro Real regime - high tax)
    buybox_payload = {
        "item_id": "MLB999",
        "target_margin_pct": 12.5,
        "cost_of_goods": 150.00,
        "freight_cost": 25.00,
        "listing_type": "gold_special", # 11.5%
        "tax_regime": "lucro_real"      # 24.25%
    }
    
    # Denominator = 1 - 0.115 - 0.2425 - 0.125 = 0.5175
    # Floor = (150 + 25) / 0.5175 = 338.164... -> 338.16
    
    response = execute_action("update_buybox_price_floor", buybox_payload, tenant_ctx)
    assert response["status"] == "success"
    assert response["data"]["recommended_floor_price"] == 338.16
    assert response["synced"] is True

def test_handle_webhook_valid_signature(tenant_ctx):
    """
    Requirement 3: Test handle_webhook with realistic payload and signature verification.
    """
    payload = {
        "resource": "/items/MLB12345678",
        "user_id": 12345,
        "topic": "items",
        "sent": "2024-01-01T10:00:00Z"
    }
    
    # Generate valid signature
    body = json.dumps(payload, separators=(',', ':'))
    signature = hmac.new(
        tenant_ctx["webhook_secret"].encode(),
        body.encode(),
        hashlib.sha256
    ).hexdigest()
    
    tenant_ctx["x-signature"] = signature
    
    # Test Item Update
    res = handle_webhook("items/update", payload, tenant_ctx)
    assert res["handled"] is True
    assert res["event"] == "price_change_detected"
    assert res["item_id"] == "MLB12345678"

    # Test Order Update
    order_payload = {"resource": "/orders/2000001"}
    # Update signature for new payload
    body_order = json.dumps(order_payload, separators=(',', ':'))
    tenant_ctx["x-signature"] = hmac.new(
        tenant_ctx["webhook_secret"].encode(),
        body_order.encode(),
        hashlib.sha256
    ).hexdigest()
    
    res_order = handle_webhook("orders_v2", order_payload, tenant_ctx)
    assert res_order["event"] == "order_created"
    assert res_order["order_id"] == "2000001"

def test_boundary_and_invalid_values(tenant_ctx):
    """
    Requirement 4: Test zero values, invalid types, and unknown actions.
    """
    # Zero Price
    zero_payload = {"current_price": 0, "item_id": "ZERO-1"}
    res_zero = execute_action("calculate_sku_net_margin", zero_payload, tenant_ctx)
    assert res_zero["data"]["margin_percentage"] == 0.0
    assert res_zero["data"]["is_profitable"] is False

    # Invalid Payload Type
    with pytest.raises(ValueError, match="Payload must be a dictionary"):
        execute_action("calculate_sku_net_margin", ["not", "a", "dict"], tenant_ctx)

    # Unknown Action
    res_unknown = execute_action("delete_everything", {}, tenant_ctx)
    assert res_unknown["status"] == "error"
    assert "Unknown action" in res_unknown["message"]

    # Unattainable Margin
    impossible_payload = {
        "target_margin_pct": 80,
        "listing_type": "gold_pro", # 16.5%
        "tax_regime": "lucro_real"   # 24.25%
    }
    # 1 - 0.80 - 0.165 - 0.2425 = -0.2075 (Impossible)
    res_impossible = execute_action("update_buybox_price_floor", impossible_payload, tenant_ctx)
    assert res_impossible["status"] == "error"
    assert "unattainable" in res_impossible["message"]

def test_webhook_invalid_signature(tenant_ctx):
    """Verifies security rejection on signature mismatch."""
    payload = {"resource": "/items/1"}
    tenant_ctx["x-signature"] = "wrong-signature"
    
    res = handle_webhook("items", payload, tenant_ctx)
    assert res["handled"] is False
    assert res["reason"] == "invalid_signature"

def test_buybox_threshold_gap_logic(tenant_ctx):
    """
    Tests the specific logic where a price floor might jump to the R$79 threshold
    to avoid the fixed fee penalty.
    """
    # COGS + Freight = 45.00. 
    # Target Margin 10%, Comm 16.5%, Tax 6% -> Denom 0.675
    # Attempt 1 (No fixed fee): 45 / 0.675 = 66.66
    # Since 66.66 < 79, Attempt 2 (With fixed fee): (45 + 6) / 0.675 = 75.55
    # Since 75.55 is still < 79, the floor is 75.55.
    
    payload = {
        "cost_of_goods": 30.00,
        "freight_cost": 15.00,
        "target_margin_pct": 10.0,
        "listing_type": "gold_pro",
        "tax_regime": "simples_nacional"
    }
    res = execute_action("update_buybox_price_floor", payload, tenant_ctx)
    assert res["data"]["recommended_floor_price"] == 75.56 # Rounded from 75.555...

    # Case where recalculation pushes it above 79, so it caps at 79
    # COGS + Freight = 50.00.
    # Attempt 1: 50 / 0.675 = 74.07 (< 79)
    # Attempt 2: (50 + 6) / 0.675 = 82.96 (> 79)
    # Result should be 79.00
    payload["cost_of_goods"] = 35.00
    res_cap = execute_action("update_buybox_price_floor", payload, tenant_ctx)
    assert res_cap["data"]["recommended_floor_price"] == 79.00