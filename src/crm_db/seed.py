"""Seed realistic multi-tier enterprise CRM, Orders, LineItems, Tickets & RefundPolicies."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.config import REFERENCE_NOW
from src.crm_db.models import Customer, LineItem, Order, RefundPolicy, Ticket


def _days_ago(days: int):
    return REFERENCE_NOW - timedelta(days=days)


def seed_enterprise_data(session: Session, force: bool = False) -> dict[str, int]:
    """Populate realistic enterprise CRM data idempotently.

    Returns counts of inserted entities.
    """
    existing = session.scalar(select(Customer).limit(1))
    if existing is not None and not force:
        return {"customers": 0, "orders": 0, "policies": 0, "tickets": 0}

    policies = [
        # Historical inactive v2.2 policies (proves policy versioning)
        RefundPolicy(
            policy_id="POL-STD-2.2",
            version="2.2",
            tier="standard",
            return_window_days=14,
            damaged_item_bonus_days=5,
            auto_refund_max_usd=150.0,
            max_goodwill_credit_usd=25.0,
            max_refunds_90d_auto=2,
            final_sale_refundable=False,
            vip_auto_escalate_on_angry=False,
            effective_from=_days_ago(400),
            is_active=False,
            policy_summary="Legacy Standard tier policy v2.2 (superseded).",
        ),
        # Active v2.3 policies
        RefundPolicy(
            policy_id="POL-STD-2.3",
            version="2.3",
            tier="standard",
            return_window_days=30,
            damaged_item_bonus_days=10,
            auto_refund_max_usd=250.0,
            max_goodwill_credit_usd=50.0,
            max_refunds_90d_auto=2,
            final_sale_refundable=False,
            vip_auto_escalate_on_angry=False,
            effective_from=_days_ago(90),
            is_active=True,
            policy_summary=(
                "Standard tier v2.3: 30-day return window (+10 days damaged), "
                "auto-refund up to $250, max $50 goodwill credit, max 2 auto-refunds/90d, "
                "final-sale items non-refundable without Tier-2 approval."
            ),
        ),
        RefundPolicy(
            policy_id="POL-GOLD-2.3",
            version="2.3",
            tier="gold",
            return_window_days=60,
            damaged_item_bonus_days=15,
            auto_refund_max_usd=750.0,
            max_goodwill_credit_usd=150.0,
            max_refunds_90d_auto=4,
            final_sale_refundable=False,
            vip_auto_escalate_on_angry=True,
            effective_from=_days_ago(90),
            is_active=True,
            policy_summary=(
                "Gold VIP tier v2.3: 60-day return window (+15 days damaged), "
                "auto-refund up to $750, max $150 goodwill credit, max 4 auto-refunds/90d, "
                "angry Gold VIP customers auto-escalate to Tier-2 concierge."
            ),
        ),
        RefundPolicy(
            policy_id="POL-ENT-2.3",
            version="2.3",
            tier="enterprise",
            return_window_days=90,
            damaged_item_bonus_days=30,
            auto_refund_max_usd=2500.0,
            max_goodwill_credit_usd=500.0,
            max_refunds_90d_auto=8,
            final_sale_refundable=False,
            vip_auto_escalate_on_angry=True,
            effective_from=_days_ago(90),
            is_active=True,
            policy_summary=(
                "Enterprise tier v2.3: 90-day return window (+30 days damaged), "
                "auto-refund up to $2500, max $500 goodwill credit, max 8 auto-refunds/90d, "
                "angry/churn-risk Enterprise accounts auto-escalate to Tier-2 TAM."
            ),
        ),
    ]

    customers = [
        # Standard tier customers
        Customer(
            customer_id="CUST-1001",
            email="maya.patel@example.com",
            full_name="Maya Patel",
            tier="standard",
            lifetime_value_usd=640.0,
            account_tenure_months=11,
            prior_refunds_90d=0,
            vip_flag=False,
        ),
        Customer(
            customer_id="CUST-1002",
            email="david.chen@example.com",
            full_name="David Chen",
            tier="standard",
            lifetime_value_usd=1120.0,
            account_tenure_months=18,
            prior_refunds_90d=1,
            vip_flag=False,
        ),
        Customer(
            customer_id="CUST-1003",
            email="elena.rodriguez@example.com",
            full_name="Elena Rodriguez",
            tier="standard",
            lifetime_value_usd=490.0,
            account_tenure_months=6,
            prior_refunds_90d=3,  # Exceeds standard 90d auto-refund cap (2)
            vip_flag=False,
        ),
        Customer(
            customer_id="CUST-1004",
            email="marcus.johnson@example.com",
            full_name="Marcus Johnson",
            tier="standard",
            lifetime_value_usd=875.0,
            account_tenure_months=14,
            prior_refunds_90d=0,
            vip_flag=False,
        ),
        Customer(
            customer_id="CUST-1005",
            email="hannah.kim@example.com",
            full_name="Hannah Kim",
            tier="standard",
            lifetime_value_usd=530.0,
            account_tenure_months=9,
            prior_refunds_90d=1,
            vip_flag=False,
        ),
        Customer(
            customer_id="CUST-1006",
            email="carlos.mendez@example.com",
            full_name="Carlos Mendez",
            tier="standard",
            lifetime_value_usd=310.0,
            account_tenure_months=4,
            prior_refunds_90d=0,
            vip_flag=False,
        ),
        # Gold VIP customers
        Customer(
            customer_id="CUST-2001",
            email="rachel.morgan@northstar.io",
            full_name="Rachel Morgan",
            company_name="Northstar Analytics",
            tier="gold",
            lifetime_value_usd=9400.0,
            account_tenure_months=30,
            prior_refunds_90d=1,
            vip_flag=True,
        ),
        Customer(
            customer_id="CUST-2002",
            email="tariq.hassan@veridian.co",
            full_name="Tariq Hassan",
            company_name="Veridian Logistics",
            tier="gold",
            lifetime_value_usd=12800.0,
            account_tenure_months=36,
            prior_refunds_90d=0,
            vip_flag=True,
        ),
        Customer(
            customer_id="CUST-2003",
            email="claire.dubois@atelier-labs.com",
            full_name="Claire Dubois",
            company_name="Atelier Labs",
            tier="gold",
            lifetime_value_usd=7600.0,
            account_tenure_months=22,
            prior_refunds_90d=2,
            vip_flag=True,
        ),
        Customer(
            customer_id="CUST-2004",
            email="kevin.oconnor@summitmed.org",
            full_name="Kevin O'Connor",
            company_name="Summit Medical Group",
            tier="gold",
            lifetime_value_usd=15200.0,
            account_tenure_months=40,
            prior_refunds_90d=4,  # At Gold 90d auto-refund cap
            vip_flag=True,
        ),
        # Enterprise VIP customers
        Customer(
            customer_id="CUST-3001",
            email="priya.nair@apexglobal.com",
            full_name="Priya Nair",
            company_name="Apex Global Financial",
            tier="enterprise",
            lifetime_value_usd=185000.0,
            account_tenure_months=54,
            prior_refunds_90d=1,
            vip_flag=True,
        ),
        Customer(
            customer_id="CUST-3002",
            email="james.whitaker@meridianhealth.com",
            full_name="James Whitaker",
            company_name="Meridian Health Systems",
            tier="enterprise",
            lifetime_value_usd=310000.0,
            account_tenure_months=68,
            prior_refunds_90d=2,
            vip_flag=True,
        ),
        Customer(
            customer_id="CUST-3003",
            email="sofia.lindqvist@nordicgrid.eu",
            full_name="Sofia Lindqvist",
            company_name="NordicGrid Energy",
            tier="enterprise",
            lifetime_value_usd=245000.0,
            account_tenure_months=48,
            prior_refunds_90d=0,
            vip_flag=True,
        ),
        Customer(
            customer_id="CUST-3004",
            email="daniel.okafor@strata-aerospace.com",
            full_name="Daniel Okafor",
            company_name="Strata Aerospace",
            tier="enterprise",
            lifetime_value_usd=420000.0,
            account_tenure_months=72,
            prior_refunds_90d=1,
            vip_flag=True,
        ),
    ]

    orders = [
        # --- Standard tier orders ---
        # ORD-5001: Fresh eligible refund ($129, 8 days ago)
        Order(
            order_id="ORD-5001",
            customer_id="CUST-1001",
            status="delivered",
            total_amount_usd=129.0,
            billed_amount_usd=129.0,
            order_date=_days_ago(12),
            delivered_at=_days_ago(8),
            shipping_carrier="UPS",
            tracking_number="1Z999AA10123456784",
            line_items=[
                LineItem(
                    sku="HW-DOCK-01",
                    product_name="USB-C Pro Docking Station",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=129.0,
                )
            ],
        ),
        # ORD-5002: Standard expired return window (45 days > 30 days)
        Order(
            order_id="ORD-5002",
            customer_id="CUST-1001",
            status="delivered",
            total_amount_usd=185.0,
            billed_amount_usd=185.0,
            order_date=_days_ago(50),
            delivered_at=_days_ago(45),
            shipping_carrier="FedEx",
            tracking_number="789123456001",
            line_items=[
                LineItem(
                    sku="HW-KEY-02",
                    product_name="Mechanical Wireless Keyboard",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=185.0,
                )
            ],
        ),
        # ORD-5003: Standard damaged item within bonus window (35 days <= 30+10=40 days)
        Order(
            order_id="ORD-5003",
            customer_id="CUST-1002",
            status="delivered",
            total_amount_usd=199.0,
            billed_amount_usd=199.0,
            order_date=_days_ago(39),
            delivered_at=_days_ago(35),
            shipping_carrier="UPS",
            tracking_number="1Z999AA10998877665",
            line_items=[
                LineItem(
                    sku="HW-MON-24",
                    product_name="24-inch IPS Office Monitor",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=199.0,
                )
            ],
        ),
        # ORD-5004: Standard over auto-refund threshold ($380 > $250)
        Order(
            order_id="ORD-5004",
            customer_id="CUST-1002",
            status="delivered",
            total_amount_usd=380.0,
            billed_amount_usd=380.0,
            order_date=_days_ago(14),
            delivered_at=_days_ago(10),
            shipping_carrier="FedEx",
            tracking_number="789123456004",
            line_items=[
                LineItem(
                    sku="HW-MON-32",
                    product_name="32-inch 4K Creator Display",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=380.0,
                )
            ],
        ),
        # ORD-5005: Standard customer with 3 prior refunds in 90d (abuse cap > 2)
        Order(
            order_id="ORD-5005",
            customer_id="CUST-1003",
            status="delivered",
            total_amount_usd=95.0,
            billed_amount_usd=95.0,
            order_date=_days_ago(10),
            delivered_at=_days_ago(6),
            shipping_carrier="USPS",
            tracking_number="940011189922334455",
            line_items=[
                LineItem(
                    sku="ACC-HDST-03",
                    product_name="Noise-Cancelling USB Headset",
                    category="accessory",
                    quantity=1,
                    unit_price_usd=95.0,
                )
            ],
        ),
        # ORD-5006: Standard final-sale clearance item (non-refundable)
        Order(
            order_id="ORD-5006",
            customer_id="CUST-1004",
            status="delivered",
            total_amount_usd=79.0,
            billed_amount_usd=79.0,
            order_date=_days_ago(9),
            delivered_at=_days_ago(5),
            shipping_carrier="UPS",
            tracking_number="1Z999AA10555666777",
            line_items=[
                LineItem(
                    sku="CLR-BAG-09",
                    product_name="Clearance Laptop Backpack (Final Sale)",
                    category="final_sale",
                    quantity=1,
                    unit_price_usd=79.0,
                    is_final_sale=True,
                )
            ],
        ),
        # ORD-5007: Standard billing error overcharged by $35 ($115 billed vs $80 total)
        Order(
            order_id="ORD-5007",
            customer_id="CUST-1004",
            status="delivered",
            total_amount_usd=80.0,
            billed_amount_usd=115.0,
            order_date=_days_ago(11),
            delivered_at=_days_ago(7),
            shipping_carrier="UPS",
            tracking_number="1Z999AA10555666888",
            notes="Duplicate expedited shipping surcharge billed ($35 overcharge).",
            line_items=[
                LineItem(
                    sku="ACC-MSE-01",
                    product_name="Ergonomic Vertical Mouse",
                    category="accessory",
                    quantity=1,
                    unit_price_usd=80.0,
                )
            ],
        ),
        # ORD-5008 & ORD-5009: Standard multi-order dispute (wrong items shipped across 2 orders)
        Order(
            order_id="ORD-5008",
            customer_id="CUST-1005",
            status="delivered",
            total_amount_usd=110.0,
            billed_amount_usd=110.0,
            order_date=_days_ago(15),
            delivered_at=_days_ago(11),
            shipping_carrier="UPS",
            tracking_number="1Z999AA10111222333",
            notes="Warehouse pick swap reported on SKU ACC-CAM-04.",
            line_items=[
                LineItem(
                    sku="ACC-CAM-04",
                    product_name="4K Desk Webcam",
                    category="accessory",
                    quantity=1,
                    unit_price_usd=110.0,
                    wrong_item_flag=True,
                )
            ],
        ),
        Order(
            order_id="ORD-5009",
            customer_id="CUST-1005",
            status="delivered",
            total_amount_usd=90.0,
            billed_amount_usd=90.0,
            order_date=_days_ago(14),
            delivered_at=_days_ago(10),
            shipping_carrier="UPS",
            tracking_number="1Z999AA10111222444",
            notes="Warehouse pick swap reported on SKU ACC-MIC-02.",
            line_items=[
                LineItem(
                    sku="ACC-MIC-02",
                    product_name="USB Condenser Microphone",
                    category="accessory",
                    quantity=1,
                    unit_price_usd=90.0,
                    wrong_item_flag=True,
                )
            ],
        ),
        # ORD-5010: Standard currently in transit (tracking / account inquiry)
        Order(
            order_id="ORD-5010",
            customer_id="CUST-1006",
            status="shipped",
            total_amount_usd=145.0,
            billed_amount_usd=145.0,
            order_date=_days_ago(3),
            delivered_at=None,
            shipping_carrier="FedEx",
            tracking_number="789123459990",
            line_items=[
                LineItem(
                    sku="HW-HUB-08",
                    product_name="Thunderbolt 4 Hub",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=145.0,
                )
            ],
        ),
        # ORD-5011: Standard eligible refund ($220, 20 days ago)
        Order(
            order_id="ORD-5011",
            customer_id="CUST-1006",
            status="delivered",
            total_amount_usd=220.0,
            billed_amount_usd=220.0,
            order_date=_days_ago(24),
            delivered_at=_days_ago(20),
            shipping_carrier="UPS",
            tracking_number="1Z999AA10887766554",
            line_items=[
                LineItem(
                    sku="HW-SSD-2T",
                    product_name="2TB NVMe External SSD",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=220.0,
                )
            ],
        ),
        # ORD-5012: Standard minor delay credit eligible ($30 goodwill credit <= $50)
        Order(
            order_id="ORD-5012",
            customer_id="CUST-1001",
            status="delivered",
            total_amount_usd=160.0,
            billed_amount_usd=160.0,
            order_date=_days_ago(16),
            delivered_at=_days_ago(4),
            shipping_carrier="FedEx",
            tracking_number="789123456012",
            notes="Carrier delayed delivery by 6 business days.",
            line_items=[
                LineItem(
                    sku="ACC-STAND-01",
                    product_name="Dual Arm Monitor Stand",
                    category="accessory",
                    quantity=1,
                    unit_price_usd=160.0,
                )
            ],
        ),
        # --- Gold VIP tier orders ---
        # ORD-6001: Gold eligible at 48 days (would fail Standard 30d, passes Gold 60d!) and $620 (<= $750)
        Order(
            order_id="ORD-6001",
            customer_id="CUST-2001",
            status="delivered",
            total_amount_usd=620.0,
            billed_amount_usd=620.0,
            order_date=_days_ago(52),
            delivered_at=_days_ago(48),
            shipping_carrier="FedEx",
            tracking_number="789600100001",
            line_items=[
                LineItem(
                    sku="HW-CONF-01",
                    product_name="Conference Room Video Bar",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=620.0,
                )
            ],
        ),
        # ORD-6002: Gold over threshold ($980 > $750 -> escalate policy exception)
        Order(
            order_id="ORD-6002",
            customer_id="CUST-2001",
            status="delivered",
            total_amount_usd=980.0,
            billed_amount_usd=980.0,
            order_date=_days_ago(15),
            delivered_at=_days_ago(11),
            shipping_carrier="FedEx",
            tracking_number="789600100002",
            line_items=[
                LineItem(
                    sku="HW-WORK-02",
                    product_name="Compact Edge Workstation",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=980.0,
                )
            ],
        ),
        # ORD-6003 & ORD-6004: Gold multi-order dispute (2 orders totaling $540 <= $750)
        Order(
            order_id="ORD-6003",
            customer_id="CUST-2002",
            status="delivered",
            total_amount_usd=310.0,
            billed_amount_usd=310.0,
            order_date=_days_ago(20),
            delivered_at=_days_ago(16),
            shipping_carrier="UPS",
            tracking_number="1Z6002000003",
            notes="Wrong voltage power adapter shipped.",
            line_items=[
                LineItem(
                    sku="HW-UPS-1500",
                    product_name="1500VA Rack UPS",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=310.0,
                    wrong_item_flag=True,
                )
            ],
        ),
        Order(
            order_id="ORD-6004",
            customer_id="CUST-2002",
            status="delivered",
            total_amount_usd=230.0,
            billed_amount_usd=230.0,
            order_date=_days_ago(19),
            delivered_at=_days_ago(15),
            shipping_carrier="UPS",
            tracking_number="1Z6002000004",
            notes="Wrong rail kit bundled with order.",
            line_items=[
                LineItem(
                    sku="ACC-RAIL-2U",
                    product_name="2U Sliding Rack Rail Kit",
                    category="accessory",
                    quantity=2,
                    unit_price_usd=115.0,
                    wrong_item_flag=True,
                )
            ],
        ),
        # ORD-6005: Gold billing error overcharge $120 (within Gold $150 goodwill/billing credit cap)
        Order(
            order_id="ORD-6005",
            customer_id="CUST-2002",
            status="delivered",
            total_amount_usd=450.0,
            billed_amount_usd=570.0,
            order_date=_days_ago(14),
            delivered_at=_days_ago(10),
            shipping_carrier="FedEx",
            tracking_number="789600200005",
            notes="Invoice double-charged 2 add-on cables ($120 overcharge).",
            line_items=[
                LineItem(
                    sku="SW-TEAM-10",
                    product_name="Team Analytics License Pack (10 seats)",
                    category="software_license",
                    quantity=1,
                    unit_price_usd=450.0,
                )
            ],
        ),
        # ORD-6006: Gold expired window (85 days > 60d + 15d)
        Order(
            order_id="ORD-6006",
            customer_id="CUST-2003",
            status="delivered",
            total_amount_usd=410.0,
            billed_amount_usd=410.0,
            order_date=_days_ago(90),
            delivered_at=_days_ago(85),
            shipping_carrier="UPS",
            tracking_number="1Z6003000006",
            line_items=[
                LineItem(
                    sku="HW-TAB-11",
                    product_name="Field Inspection Tablet",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=410.0,
                )
            ],
        ),
        # ORD-6007: Gold damaged item at 70 days (<= 60+15=75 days, $510 <= $750) -> eligible!
        Order(
            order_id="ORD-6007",
            customer_id="CUST-2003",
            status="delivered",
            total_amount_usd=510.0,
            billed_amount_usd=510.0,
            order_date=_days_ago(74),
            delivered_at=_days_ago(70),
            shipping_carrier="FedEx",
            tracking_number="789600300007",
            line_items=[
                LineItem(
                    sku="HW-PRN-05",
                    product_name="Thermal Label Printer Pro",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=510.0,
                )
            ],
        ),
        # ORD-6008: Gold customer at 90d refund cap (prior_refunds_90d=4 >= 4 -> escalate)
        Order(
            order_id="ORD-6008",
            customer_id="CUST-2004",
            status="delivered",
            total_amount_usd=275.0,
            billed_amount_usd=275.0,
            order_date=_days_ago(12),
            delivered_at=_days_ago(9),
            shipping_carrier="UPS",
            tracking_number="1Z6004000008",
            line_items=[
                LineItem(
                    sku="HW-SCAN-09",
                    product_name="Handheld Barcode Scanner",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=275.0,
                )
            ],
        ),
        # ORD-6009: Gold angry VIP escalation order
        Order(
            order_id="ORD-6009",
            customer_id="CUST-2001",
            status="delivered",
            total_amount_usd=495.0,
            billed_amount_usd=495.0,
            order_date=_days_ago(10),
            delivered_at=_days_ago(6),
            shipping_carrier="FedEx",
            tracking_number="789600100009",
            line_items=[
                LineItem(
                    sku="HW-AP-WIFI7",
                    product_name="Enterprise Wi-Fi 7 Access Point",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=495.0,
                )
            ],
        ),
        # --- Enterprise VIP tier orders ---
        # ORD-7001: Enterprise eligible high-value refund ($1850 <= $2500, 75 days <= 90d)
        Order(
            order_id="ORD-7001",
            customer_id="CUST-3001",
            status="delivered",
            total_amount_usd=1850.0,
            billed_amount_usd=1850.0,
            order_date=_days_ago(80),
            delivered_at=_days_ago(75),
            shipping_carrier="FedEx Freight",
            tracking_number="FXF700100001",
            line_items=[
                LineItem(
                    sku="ENT-SW-25",
                    product_name="Enterprise Compliance Suite (25 Seats)",
                    category="enterprise_seat",
                    quantity=25,
                    unit_price_usd=74.0,
                )
            ],
        ),
        # ORD-7002: Enterprise over auto-refund threshold ($4200 > $2500 -> escalate Tier-2)
        Order(
            order_id="ORD-7002",
            customer_id="CUST-3001",
            status="delivered",
            total_amount_usd=4200.0,
            billed_amount_usd=4200.0,
            order_date=_days_ago(18),
            delivered_at=_days_ago(14),
            shipping_carrier="FedEx Freight",
            tracking_number="FXF700100002",
            line_items=[
                LineItem(
                    sku="ENT-NODE-04",
                    product_name="4U GPU Inference Blade",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=4200.0,
                )
            ],
        ),
        # ORD-7003 & ORD-7004: Enterprise multi-order dispute (one eligible $1100, one eligible $950 -> total $2050 <= $2500)
        Order(
            order_id="ORD-7003",
            customer_id="CUST-3002",
            status="delivered",
            total_amount_usd=1100.0,
            billed_amount_usd=1100.0,
            order_date=_days_ago(25),
            delivered_at=_days_ago(21),
            shipping_carrier="FedEx",
            tracking_number="FX700200003",
            notes="Wrong fiber transceiver modules shipped.",
            line_items=[
                LineItem(
                    sku="HW-SFP-100G",
                    product_name="100G QSFP28 Optical Transceiver (4-pack)",
                    category="hardware",
                    quantity=4,
                    unit_price_usd=275.0,
                    wrong_item_flag=True,
                )
            ],
        ),
        Order(
            order_id="ORD-7004",
            customer_id="CUST-3002",
            status="delivered",
            total_amount_usd=950.0,
            billed_amount_usd=950.0,
            order_date=_days_ago(24),
            delivered_at=_days_ago(20),
            shipping_carrier="FedEx",
            tracking_number="FX700200004",
            notes="Wrong patch panel form factor shipped.",
            line_items=[
                LineItem(
                    sku="HW-PATCH-48",
                    product_name="48-Port Fiber Patch Panel",
                    category="hardware",
                    quantity=2,
                    unit_price_usd=475.0,
                    wrong_item_flag=True,
                )
            ],
        ),
        # ORD-7005: Enterprise billing error overcharge $320 (<= $500 enterprise credit max)
        Order(
            order_id="ORD-7005",
            customer_id="CUST-3003",
            status="delivered",
            total_amount_usd=2100.0,
            billed_amount_usd=2420.0,
            order_date=_days_ago(20),
            delivered_at=_days_ago(15),
            shipping_carrier="DHL Express",
            tracking_number="DHL700300005",
            notes="Duplicate customs brokerage fee billed ($320 overcharge).",
            line_items=[
                LineItem(
                    sku="ENT-GATEWAY-01",
                    product_name="Industrial IoT Edge Gateway",
                    category="hardware",
                    quantity=3,
                    unit_price_usd=700.0,
                )
            ],
        ),
        # ORD-7006: Enterprise angry VIP churn/legal threat order
        Order(
            order_id="ORD-7006",
            customer_id="CUST-3003",
            status="delivered",
            total_amount_usd=1600.0,
            billed_amount_usd=1600.0,
            order_date=_days_ago(12),
            delivered_at=_days_ago(8),
            shipping_carrier="DHL Express",
            tracking_number="DHL700300006",
            line_items=[
                LineItem(
                    sku="ENT-SENS-10",
                    product_name="Grid Telemetry Sensor Array",
                    category="hardware",
                    quantity=2,
                    unit_price_usd=800.0,
                )
            ],
        ),
        # ORD-7007: Enterprise damaged item at 108 days (<= 90+30=120 days, $1400 <= $2500) -> eligible!
        Order(
            order_id="ORD-7007",
            customer_id="CUST-3004",
            status="delivered",
            total_amount_usd=1400.0,
            billed_amount_usd=1400.0,
            order_date=_days_ago(112),
            delivered_at=_days_ago(108),
            shipping_carrier="FedEx Freight",
            tracking_number="FXF700400007",
            line_items=[
                LineItem(
                    sku="HW-TELEM-04",
                    product_name="Avionics Diagnostic Analyzer",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=1400.0,
                )
            ],
        ),
        # ORD-7008: Enterprise expired window (135 days > 90+30) -> escalate policy exception
        Order(
            order_id="ORD-7008",
            customer_id="CUST-3004",
            status="delivered",
            total_amount_usd=1200.0,
            billed_amount_usd=1200.0,
            order_date=_days_ago(140),
            delivered_at=_days_ago(135),
            shipping_carrier="FedEx Freight",
            tracking_number="FXF700400008",
            line_items=[
                LineItem(
                    sku="HW-CALIB-02",
                    product_name="Precision Torque Calibration Kit",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=1200.0,
                )
            ],
        ),
        # ORD-7009: Enterprise multi-order dispute where combined exceeds $2500 ($1800 + $1500 = $3300 -> escalate!)
        Order(
            order_id="ORD-7009",
            customer_id="CUST-3004",
            status="delivered",
            total_amount_usd=1800.0,
            billed_amount_usd=1800.0,
            order_date=_days_ago(14),
            delivered_at=_days_ago(10),
            shipping_carrier="FedEx",
            tracking_number="FX700400009",
            line_items=[
                LineItem(
                    sku="HW-ENC-01",
                    product_name="Rugged Field Enclosure",
                    category="hardware",
                    quantity=2,
                    unit_price_usd=900.0,
                    wrong_item_flag=True,
                )
            ],
        ),
        Order(
            order_id="ORD-7010",
            customer_id="CUST-3004",
            status="delivered",
            total_amount_usd=1500.0,
            billed_amount_usd=1500.0,
            order_date=_days_ago(13),
            delivered_at=_days_ago(9),
            shipping_carrier="FedEx",
            tracking_number="FX700400010",
            line_items=[
                LineItem(
                    sku="HW-ANT-05",
                    product_name="Satellite Uplink Antenna Kit",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=1500.0,
                    wrong_item_flag=True,
                )
            ],
        ),
        # ORD-7011: Enterprise in-transit order for status inquiry
        Order(
            order_id="ORD-7011",
            customer_id="CUST-3002",
            status="shipped",
            total_amount_usd=2300.0,
            billed_amount_usd=2300.0,
            order_date=_days_ago(2),
            delivered_at=None,
            shipping_carrier="FedEx Priority",
            tracking_number="FXP700200011",
            line_items=[
                LineItem(
                    sku="ENT-FW-02",
                    product_name="Next-Gen Firewall Appliance",
                    category="hardware",
                    quantity=1,
                    unit_price_usd=2300.0,
                )
            ],
        ),
        # ORD-7012: Enterprise final-sale demo hardware (requires Tier-2 exception even for enterprise)
        Order(
            order_id="ORD-7012",
            customer_id="CUST-3001",
            status="delivered",
            total_amount_usd=890.0,
            billed_amount_usd=890.0,
            order_date=_days_ago(11),
            delivered_at=_days_ago(7),
            shipping_carrier="UPS",
            tracking_number="1Z7001000012",
            line_items=[
                LineItem(
                    sku="DEMO-SW-01",
                    product_name="Refurbished Demo Switch (Final Sale)",
                    category="final_sale",
                    quantity=1,
                    unit_price_usd=890.0,
                    is_final_sale=True,
                )
            ],
        ),
        # ORD-5013 & ORD-5014: Standard multi-order where one is expired (ORD-5014, 48d) and one valid (ORD-5013, 12d)
        Order(
            order_id="ORD-5013",
            customer_id="CUST-1004",
            status="delivered",
            total_amount_usd=120.0,
            billed_amount_usd=120.0,
            order_date=_days_ago(16),
            delivered_at=_days_ago(12),
            shipping_carrier="UPS",
            tracking_number="1Z5004000013",
            line_items=[
                LineItem(
                    sku="ACC-CHG-100W",
                    product_name="100W GaN Charger",
                    category="accessory",
                    quantity=2,
                    unit_price_usd=60.0,
                    wrong_item_flag=True,
                )
            ],
        ),
        Order(
            order_id="ORD-5014",
            customer_id="CUST-1004",
            status="delivered",
            total_amount_usd=115.0,
            billed_amount_usd=115.0,
            order_date=_days_ago(52),
            delivered_at=_days_ago(48),
            shipping_carrier="UPS",
            tracking_number="1Z5004000014",
            line_items=[
                LineItem(
                    sku="ACC-CBL-TB4",
                    product_name="Thunderbolt 4 Active Cable",
                    category="accessory",
                    quantity=1,
                    unit_price_usd=115.0,
                )
            ],
        ),
    ]

    historical_tickets = [
        Ticket(
            ticket_id="TKT-HIST-001",
            customer_id="CUST-1003",
            order_id="ORD-5005",
            subject="Prior refund request #1",
            channel="email",
            status="resolved",
            priority="medium",
            assigned_queue="tier1_automated",
            resolution_summary="Refund issued within standard window.",
            created_at=_days_ago(60),
            updated_at=_days_ago(59),
        ),
        Ticket(
            ticket_id="TKT-HIST-002",
            customer_id="CUST-2001",
            order_id="ORD-6001",
            subject="Account onboarding assistance",
            channel="chat",
            status="resolved",
            priority="low",
            assigned_queue="vip_concierge",
            resolution_summary="Provided onboarding checklist.",
            created_at=_days_ago(40),
            updated_at=_days_ago(40),
        ),
        Ticket(
            ticket_id="TKT-HIST-003",
            customer_id="CUST-3001",
            order_id="ORD-7001",
            subject="Enterprise seat provisioning check",
            channel="email",
            status="resolved",
            priority="high",
            assigned_queue="enterprise_tam",
            resolution_summary="Confirmed 25-seat license allocation.",
            created_at=_days_ago(30),
            updated_at=_days_ago(29),
        ),
    ]

    session.add_all(policies)
    session.add_all(customers)
    session.flush()
    session.add_all(orders)
    session.flush()
    session.add_all(historical_tickets)
    session.commit()

    return {
        "customers": len(customers),
        "orders": len(orders),
        "policies": len(policies),
        "tickets": len(historical_tickets),
    }
