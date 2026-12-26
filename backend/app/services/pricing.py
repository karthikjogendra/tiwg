"""Server-authoritative India food-delivery bill breakdown (integer paise/rupees, zero floats)."""

FREE_DELIVERY_THRESHOLD_RS = 599
PACKAGING_FEE_RS = 15
PLATFORM_FEE_RS = 10
DELIVERY_BASE_RS = 20
DELIVERY_PER_KM_RS = 6


def compute_bill_breakdown(item_total_rs: int, distance_km: float) -> dict:
    """Compute itemized India GST bill following Section 9(5) CGST rules."""
    item_paise = int(item_total_rs) * 100
    packaging_paise = PACKAGING_FEE_RS * 100 if item_paise > 0 else 0
    platform_paise = PLATFORM_FEE_RS * 100 if item_paise > 0 else 0

    if item_paise == 0 or item_total_rs >= FREE_DELIVERY_THRESHOLD_RS:
        delivery_paise = 0
    else:
        delivery_rs = DELIVERY_BASE_RS + round(max(distance_km, 0.0) * DELIVERY_PER_KM_RS)
        delivery_paise = delivery_rs * 100

    # Integer rounding (nearest paisa): 5% GST on food+packaging, 18% GST on platform fee.
    gst_food_paise = ((item_paise + packaging_paise) * 5 + 50) // 100
    gst_platform_paise = (platform_paise * 18 + 50) // 100
    gst_total_paise = gst_food_paise + gst_platform_paise
    grand_total_paise = item_paise + packaging_paise + delivery_paise + platform_paise + gst_total_paise

    return {
        "currency": "INR",
        "item_total_rs": item_total_rs,
        "packaging_fee_rs": packaging_paise // 100,
        "delivery_fee_rs": delivery_paise // 100,
        "platform_fee_rs": platform_paise // 100,
        "taxable_food_rs": (item_paise + packaging_paise) // 100,
        "gst_food_5pct_paise": gst_food_paise,
        "gst_platform_18pct_paise": gst_platform_paise,
        "gst_food_5pct_rs": round(gst_food_paise / 100, 2),
        "gst_platform_18pct_rs": round(gst_platform_paise / 100, 2),
        "gst_total_rs": round(gst_total_paise / 100, 2),
        "grand_total_paise": grand_total_paise,
        "grand_total_rs": round(grand_total_paise / 100, 2),
        "free_delivery_applied": item_paise > 0 and delivery_paise == 0,
    }
