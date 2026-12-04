"""MCP tool definitions and DB-backed implementations with strict idempotency enforcement."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from src.crm_db.database import DatabaseManager
from src.crm_db.models import (
    AccountCredit,
    Customer,
    IdempotencyKey,
    Order,
    Refund,
    RefundPolicy,
    Ticket,
)
from src.mcp_server.fault_injector import FaultInjector
from src.mcp_server.protocol import (
    IdempotencyConflictError,
    MCPToolDefinition,
    ToolExecutionError,
)


def compute_request_hash(tool_name: str, arguments: dict[str, Any]) -> str:
    """Compute canonical SHA-256 hash of a mutating request excluding idempotency_key."""
    canonical_payload = {
        "tool_name": tool_name,
        "args": {k: v for k, v in sorted(arguments.items()) if k != "idempotency_key"},
    }
    encoded = json.dumps(canonical_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.isoformat()


TOOL_DEFINITIONS: list[MCPToolDefinition] = [
    MCPToolDefinition(
        name="get_customer_profile",
        description="Fetch enterprise CRM customer profile by customer_id or email address.",
        mutating=False,
        requires_idempotency_key=False,
        inputSchema={
            "type": "object",
            "properties": {
                "customer_id": {"type": "string", "description": "CRM customer ID (e.g. CUST-1001)"},
                "email": {"type": "string", "description": "Customer email address"},
            },
        },
    ),
    MCPToolDefinition(
        name="list_customer_orders",
        description="List recent orders and line items for a verified customer_id.",
        mutating=False,
        requires_idempotency_key=False,
        inputSchema={
            "type": "object",
            "properties": {
                "customer_id": {"type": "string"},
                "limit": {"type": "integer", "default": 10},
            },
            "required": ["customer_id"],
        },
    ),
    MCPToolDefinition(
        name="get_order_details",
        description="Retrieve full order metadata, line items, billing delta, and existing refunds.",
        mutating=False,
        requires_idempotency_key=False,
        inputSchema={
            "type": "object",
            "properties": {
                "order_id": {"type": "string", "description": "Order identifier (e.g. ORD-5001)"},
            },
            "required": ["order_id"],
        },
    ),
    MCPToolDefinition(
        name="lookup_tier_policy",
        description="Look up the active versioned refund & escalation policy for a customer tier.",
        mutating=False,
        requires_idempotency_key=False,
        inputSchema={
            "type": "object",
            "properties": {
                "tier": {
                    "type": "string",
                    "enum": ["standard", "gold", "enterprise"],
                },
            },
            "required": ["tier"],
        },
    ),
    MCPToolDefinition(
        name="get_ticket_history",
        description="Retrieve historical contact-center tickets and credits for a customer.",
        mutating=False,
        requires_idempotency_key=False,
        inputSchema={
            "type": "object",
            "properties": {
                "customer_id": {"type": "string"},
                "limit": {"type": "integer", "default": 10},
            },
            "required": ["customer_id"],
        },
    ),
    MCPToolDefinition(
        name="issue_refund",
        description="Issue a refund for an order. Requires a unique idempotency_key to prevent duplicate payouts.",
        mutating=True,
        requires_idempotency_key=True,
        inputSchema={
            "type": "object",
            "properties": {
                "order_id": {"type": "string"},
                "customer_id": {"type": "string"},
                "amount_usd": {"type": "number", "exclusiveMinimum": 0},
                "reason": {"type": "string"},
                "idempotency_key": {"type": "string", "minLength": 4},
            },
            "required": ["order_id", "customer_id", "amount_usd", "reason", "idempotency_key"],
        },
    ),
    MCPToolDefinition(
        name="apply_account_credit",
        description="Apply goodwill or billing-adjustment credit to a customer account. Requires idempotency_key.",
        mutating=True,
        requires_idempotency_key=True,
        inputSchema={
            "type": "object",
            "properties": {
                "customer_id": {"type": "string"},
                "amount_usd": {"type": "number", "exclusiveMinimum": 0},
                "reason": {"type": "string"},
                "order_id": {"type": ["string", "null"]},
                "idempotency_key": {"type": "string", "minLength": 4},
            },
            "required": ["customer_id", "amount_usd", "reason", "idempotency_key"],
        },
    ),
    MCPToolDefinition(
        name="update_ticket_status",
        description="Update or create a support ticket status and resolution summary. Requires idempotency_key.",
        mutating=True,
        requires_idempotency_key=True,
        inputSchema={
            "type": "object",
            "properties": {
                "ticket_id": {"type": "string"},
                "status": {
                    "type": "string",
                    "enum": ["open", "in_progress", "waiting_customer", "resolved", "escalated_tier2"],
                },
                "resolution_summary": {"type": "string"},
                "customer_id": {"type": ["string", "null"]},
                "order_id": {"type": ["string", "null"]},
                "priority": {"type": "string", "enum": ["low", "medium", "high", "urgent"]},
                "idempotency_key": {"type": "string", "minLength": 4},
            },
            "required": ["ticket_id", "status", "resolution_summary", "idempotency_key"],
        },
    ),
    MCPToolDefinition(
        name="escalate_to_human_tier2",
        description="Escalate a ticket to human Tier-2 specialists or VIP concierge. Requires idempotency_key.",
        mutating=True,
        requires_idempotency_key=True,
        inputSchema={
            "type": "object",
            "properties": {
                "ticket_id": {"type": "string"},
                "customer_id": {"type": ["string", "null"]},
                "order_id": {"type": ["string", "null"]},
                "escalation_reason": {"type": "string"},
                "priority": {"type": "string", "enum": ["medium", "high", "urgent"]},
                "summary": {"type": "string"},
                "queue": {"type": "string"},
                "idempotency_key": {"type": "string", "minLength": 4},
            },
            "required": [
                "ticket_id",
                "escalation_reason",
                "priority",
                "summary",
                "idempotency_key",
            ],
        },
    ),
]


class CRMToolRegistry:
    """Executes MCP CRM tools against SQLAlchemy with DB-backed idempotency and fault injection."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        fault_injector: FaultInjector | None = None,
    ) -> None:
        self.db = db_manager
        self.fault_injector = fault_injector or FaultInjector(timeout_rate=0.0)
        self._definitions = {tool.name: tool for tool in TOOL_DEFINITIONS}

    def list_tools(self) -> list[MCPToolDefinition]:
        return list(self._definitions.values())

    def get_definition(self, name: str) -> MCPToolDefinition | None:
        return self._definitions.get(name)

    def execute_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatch an MCP tool invocation by name."""
        handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "get_customer_profile": self.get_customer_profile,
            "list_customer_orders": self.list_customer_orders,
            "get_order_details": self.get_order_details,
            "lookup_tier_policy": self.lookup_tier_policy,
            "get_ticket_history": self.get_ticket_history,
            "issue_refund": self.issue_refund,
            "apply_account_credit": self.apply_account_credit,
            "update_ticket_status": self.update_ticket_status,
            "escalate_to_human_tier2": self.escalate_to_human_tier2,
        }
        handler = handlers.get(name)
        if handler is None:
            raise ToolExecutionError(f"Unknown MCP tool: {name}")
        return handler(arguments)

    # ------------------------------------------------------------------
    # Read Tools
    # ------------------------------------------------------------------
    def get_customer_profile(self, args: dict[str, Any]) -> dict[str, Any]:
        customer_id = args.get("customer_id")
        email = args.get("email")
        if not customer_id and not email:
            return {"found": False, "error": "Either customer_id or email is required."}

        with self.db.session() as session:
            stmt = select(Customer)
            if customer_id:
                stmt = stmt.where(Customer.customer_id == customer_id)
            else:
                stmt = stmt.where(Customer.email == str(email).lower())
            customer = session.scalar(stmt)
            if customer is None:
                return {"found": False, "customer": None}
            return {
                "found": True,
                "customer": {
                    "customer_id": customer.customer_id,
                    "email": customer.email,
                    "full_name": customer.full_name,
                    "company_name": customer.company_name,
                    "tier": customer.tier,
                    "lifetime_value_usd": customer.lifetime_value_usd,
                    "account_tenure_months": customer.account_tenure_months,
                    "prior_refunds_90d": customer.prior_refunds_90d,
                    "vip_flag": customer.vip_flag,
                },
            }

    def list_customer_orders(self, args: dict[str, Any]) -> dict[str, Any]:
        customer_id = args.get("customer_id")
        limit = int(args.get("limit", 10))
        if not customer_id:
            raise ToolExecutionError("customer_id is required for list_customer_orders")

        with self.db.session() as session:
            stmt = (
                select(Order)
                .options(selectinload(Order.line_items), selectinload(Order.refunds))
                .where(Order.customer_id == customer_id)
                .order_by(Order.order_date.desc())
                .limit(limit)
            )
            orders = list(session.scalars(stmt))
            return {
                "customer_id": customer_id,
                "order_count": len(orders),
                "orders": [self._serialize_order(o) for o in orders],
            }

    def get_order_details(self, args: dict[str, Any]) -> dict[str, Any]:
        order_id = args.get("order_id")
        if not order_id:
            raise ToolExecutionError("order_id is required for get_order_details")

        with self.db.session() as session:
            stmt = (
                select(Order)
                .options(selectinload(Order.line_items), selectinload(Order.refunds))
                .where(Order.order_id == order_id)
            )
            order = session.scalar(stmt)
            if order is None:
                return {"found": False, "order": None}
            return {"found": True, "order": self._serialize_order(order)}

    def lookup_tier_policy(self, args: dict[str, Any]) -> dict[str, Any]:
        tier = str(args.get("tier", "")).lower()
        if tier not in {"standard", "gold", "enterprise"}:
            raise ToolExecutionError(f"Invalid customer tier: '{tier}'")

        with self.db.session() as session:
            stmt = (
                select(RefundPolicy)
                .where(RefundPolicy.tier == tier, RefundPolicy.is_active.is_(True))
                .order_by(RefundPolicy.effective_from.desc())
                .limit(1)
            )
            policy = session.scalar(stmt)
            if policy is None:
                return {"found": False, "policy": None}
            return {
                "found": True,
                "policy": {
                    "policy_id": policy.policy_id,
                    "version": policy.version,
                    "tier": policy.tier,
                    "return_window_days": policy.return_window_days,
                    "damaged_item_bonus_days": policy.damaged_item_bonus_days,
                    "auto_refund_max_usd": policy.auto_refund_max_usd,
                    "max_goodwill_credit_usd": policy.max_goodwill_credit_usd,
                    "max_refunds_90d_auto": policy.max_refunds_90d_auto,
                    "final_sale_refundable": policy.final_sale_refundable,
                    "vip_auto_escalate_on_angry": policy.vip_auto_escalate_on_angry,
                    "policy_summary": policy.policy_summary,
                },
            }

    def get_ticket_history(self, args: dict[str, Any]) -> dict[str, Any]:
        customer_id = args.get("customer_id")
        limit = int(args.get("limit", 10))
        if not customer_id:
            raise ToolExecutionError("customer_id is required for get_ticket_history")

        with self.db.session() as session:
            t_stmt = (
                select(Ticket)
                .where(Ticket.customer_id == customer_id)
                .order_by(Ticket.created_at.desc())
                .limit(limit)
            )
            c_stmt = (
                select(AccountCredit)
                .where(AccountCredit.customer_id == customer_id)
                .order_by(AccountCredit.created_at.desc())
                .limit(limit)
            )
            tickets = list(session.scalars(t_stmt))
            credits = list(session.scalars(c_stmt))
            return {
                "customer_id": customer_id,
                "ticket_count": len(tickets),
                "tickets": [
                    {
                        "ticket_id": t.ticket_id,
                        "order_id": t.order_id,
                        "subject": t.subject,
                        "status": t.status,
                        "priority": t.priority,
                        "assigned_queue": t.assigned_queue,
                        "resolution_summary": t.resolution_summary,
                        "escalation_reason": t.escalation_reason,
                    }
                    for t in tickets
                ],
                "credits": [
                    {
                        "credit_id": c.credit_id,
                        "order_id": c.order_id,
                        "amount_usd": c.amount_usd,
                        "reason": c.reason,
                        "status": c.status,
                    }
                    for c in credits
                ],
            }

    # ------------------------------------------------------------------
    # Mutating Tools (Strict Idempotency + Fault Injection)
    # ------------------------------------------------------------------
    def _run_idempotent_mutation(
        self,
        tool_name: str,
        args: dict[str, Any],
        mutate_fn: Callable[[Session], dict[str, Any]],
    ) -> dict[str, Any]:
        idempotency_key = args.get("idempotency_key")
        if not idempotency_key or not isinstance(idempotency_key, str) or len(idempotency_key) < 4:
            raise ToolExecutionError(
                f"Mutating tool '{tool_name}' requires a valid idempotency_key (len >= 4)."
            )

        request_hash = compute_request_hash(tool_name, args)
        fault_phase = self.fault_injector.decide_fault_phase(tool_name, idempotency_key)

        if fault_phase == "pre_commit":
            self.fault_injector.trigger_timeout(tool_name, "pre_commit", idempotency_key)

        replayed = False
        result_payload: dict[str, Any]

        with self.db.session() as session:
            existing_key = session.get(IdempotencyKey, idempotency_key)
            if existing_key is not None:
                if existing_key.request_hash != request_hash or existing_key.tool_name != tool_name:
                    raise IdempotencyConflictError(idempotency_key, tool_name)
                result_payload = json.loads(existing_key.response_json)
                result_payload["idempotent_replay"] = True
                replayed = True
            else:
                result_payload = mutate_fn(session)
                result_payload["idempotent_replay"] = False
                result_payload["idempotency_key"] = idempotency_key
                session.add(
                    IdempotencyKey(
                        key=idempotency_key,
                        tool_name=tool_name,
                        request_hash=request_hash,
                        response_json=json.dumps(result_payload, sort_keys=True),
                        status="committed",
                    )
                )
            # Transaction commits on exit of context manager

        if replayed:
            self.fault_injector.record_idempotent_replay(tool_name, idempotency_key)

        # Post-commit timeout: DB mutation & idempotency key ARE ALREADY COMMITTED.
        # Caller sees a timeout and retries with the same idempotency_key -> zero duplicates!
        if fault_phase == "post_commit":
            self.fault_injector.trigger_timeout(tool_name, "post_commit", idempotency_key)

        return result_payload

    def issue_refund(self, args: dict[str, Any]) -> dict[str, Any]:
        order_id = str(args.get("order_id", ""))
        customer_id = str(args.get("customer_id", ""))
        amount_usd = round(float(args.get("amount_usd", 0.0)), 2)
        reason = str(args.get("reason", "Customer refund"))
        idempotency_key = str(args.get("idempotency_key", ""))

        if amount_usd <= 0:
            raise ToolExecutionError("Refund amount_usd must be positive.")

        def _mutate(session: Session) -> dict[str, Any]:
            order = session.get(Order, order_id)
            if order is None:
                raise ToolExecutionError(f"Order '{order_id}' not found.")
            if order.customer_id != customer_id:
                raise ToolExecutionError(
                    f"Order '{order_id}' does not belong to customer '{customer_id}'."
                )

            existing_refunded = sum(
                r.amount_usd
                for r in session.scalars(select(Refund).where(Refund.order_id == order_id))
            )
            max_refundable = round(max(order.billed_amount_usd, order.total_amount_usd) - existing_refunded, 2)
            if amount_usd > max_refundable + 0.01:
                raise ToolExecutionError(
                    f"Requested refund ${amount_usd:.2f} exceeds remaining refundable balance ${max_refundable:.2f}."
                )

            refund_id = f"REF-{uuid.uuid4().hex[:10].upper()}"
            refund = Refund(
                refund_id=refund_id,
                order_id=order_id,
                customer_id=customer_id,
                amount_usd=amount_usd,
                reason=reason,
                status="completed",
                idempotency_key=idempotency_key,
            )
            session.add(refund)

            new_total_refunded = existing_refunded + amount_usd
            order.status = (
                "refunded" if new_total_refunded >= order.total_amount_usd - 0.01 else "partially_refunded"
            )
            customer = session.get(Customer, customer_id)
            if customer is not None:
                customer.prior_refunds_90d += 1

            return {
                "refund_id": refund_id,
                "order_id": order_id,
                "customer_id": customer_id,
                "amount_usd": amount_usd,
                "status": "completed",
                "order_status": order.status,
            }

        return self._run_idempotent_mutation("issue_refund", args, _mutate)

    def apply_account_credit(self, args: dict[str, Any]) -> dict[str, Any]:
        customer_id = str(args.get("customer_id", ""))
        order_id = args.get("order_id")
        amount_usd = round(float(args.get("amount_usd", 0.0)), 2)
        reason = str(args.get("reason", "Account credit"))
        idempotency_key = str(args.get("idempotency_key", ""))

        if amount_usd <= 0:
            raise ToolExecutionError("Credit amount_usd must be positive.")

        def _mutate(session: Session) -> dict[str, Any]:
            customer = session.get(Customer, customer_id)
            if customer is None:
                raise ToolExecutionError(f"Customer '{customer_id}' not found.")

            credit_id = f"CRD-{uuid.uuid4().hex[:10].upper()}"
            credit = AccountCredit(
                credit_id=credit_id,
                customer_id=customer_id,
                order_id=order_id,
                amount_usd=amount_usd,
                reason=reason,
                status="applied",
                idempotency_key=idempotency_key,
            )
            session.add(credit)
            return {
                "credit_id": credit_id,
                "customer_id": customer_id,
                "order_id": order_id,
                "amount_usd": amount_usd,
                "status": "applied",
            }

        return self._run_idempotent_mutation("apply_account_credit", args, _mutate)

    def update_ticket_status(self, args: dict[str, Any]) -> dict[str, Any]:
        ticket_id = str(args.get("ticket_id", ""))
        status = str(args.get("status", "resolved"))
        resolution_summary = str(args.get("resolution_summary", ""))
        customer_id = args.get("customer_id")
        order_id = args.get("order_id")
        priority = str(args.get("priority", "medium"))

        if not ticket_id:
            raise ToolExecutionError("ticket_id is required.")

        def _mutate(session: Session) -> dict[str, Any]:
            ticket = session.get(Ticket, ticket_id)
            now = datetime.now(UTC)
            if ticket is None:
                # Verify customer_id exists before linking FK
                valid_cid = (
                    customer_id
                    if customer_id and session.get(Customer, customer_id) is not None
                    else None
                )
                ticket = Ticket(
                    ticket_id=ticket_id,
                    customer_id=valid_cid,
                    order_id=order_id,
                    subject=f"Ticket {ticket_id}",
                    status=status,
                    priority=priority,
                    assigned_queue="tier1_automated",
                    resolution_summary=resolution_summary,
                    created_at=now,
                    updated_at=now,
                )
                session.add(ticket)
            else:
                ticket.status = status
                ticket.resolution_summary = resolution_summary
                ticket.priority = priority
                if order_id:
                    ticket.order_id = order_id
                ticket.updated_at = now

            return {
                "ticket_id": ticket_id,
                "status": ticket.status,
                "priority": ticket.priority,
                "assigned_queue": ticket.assigned_queue,
                "resolution_summary": resolution_summary,
            }

        return self._run_idempotent_mutation("update_ticket_status", args, _mutate)

    def escalate_to_human_tier2(self, args: dict[str, Any]) -> dict[str, Any]:
        ticket_id = str(args.get("ticket_id", ""))
        customer_id = args.get("customer_id")
        order_id = args.get("order_id")
        escalation_reason = str(args.get("escalation_reason", "Policy exception"))
        priority = str(args.get("priority", "high"))
        summary = str(args.get("summary", ""))
        queue = str(args.get("queue", "tier2_specialists"))

        if not ticket_id:
            raise ToolExecutionError("ticket_id is required.")

        def _mutate(session: Session) -> dict[str, Any]:
            ticket = session.get(Ticket, ticket_id)
            now = datetime.now(UTC)
            valid_cid = (
                customer_id
                if customer_id and session.get(Customer, customer_id) is not None
                else None
            )
            if ticket is None:
                ticket = Ticket(
                    ticket_id=ticket_id,
                    customer_id=valid_cid,
                    order_id=order_id,
                    subject=f"Escalated Ticket {ticket_id}",
                    status="escalated_tier2",
                    priority=priority,
                    assigned_queue=queue,
                    resolution_summary=summary,
                    escalation_reason=escalation_reason,
                    created_at=now,
                    updated_at=now,
                )
                session.add(ticket)
            else:
                ticket.status = "escalated_tier2"
                ticket.priority = priority
                ticket.assigned_queue = queue
                ticket.resolution_summary = summary
                ticket.escalation_reason = escalation_reason
                ticket.updated_at = now

            escalation_id = f"ESC-{uuid.uuid4().hex[:8].upper()}"
            return {
                "escalation_id": escalation_id,
                "ticket_id": ticket_id,
                "status": "escalated_tier2",
                "assigned_queue": queue,
                "priority": priority,
                "escalation_reason": escalation_reason,
            }

        return self._run_idempotent_mutation("escalate_to_human_tier2", args, _mutate)

    @staticmethod
    def _serialize_order(order: Order) -> dict[str, Any]:
        refunded_total = round(sum(r.amount_usd for r in order.refunds), 2)
        billing_overcharge = round(max(0.0, order.billed_amount_usd - order.total_amount_usd), 2)
        return {
            "order_id": order.order_id,
            "customer_id": order.customer_id,
            "status": order.status,
            "total_amount_usd": order.total_amount_usd,
            "billed_amount_usd": order.billed_amount_usd,
            "billing_overcharge_usd": billing_overcharge,
            "currency": order.currency,
            "order_date": _iso(order.order_date),
            "delivered_at": _iso(order.delivered_at),
            "shipping_carrier": order.shipping_carrier,
            "tracking_number": order.tracking_number,
            "notes": order.notes,
            "refunded_amount_usd": refunded_total,
            "existing_refund_ids": [r.refund_id for r in order.refunds],
            "line_items": [
                {
                    "sku": li.sku,
                    "product_name": li.product_name,
                    "category": li.category,
                    "quantity": li.quantity,
                    "unit_price_usd": li.unit_price_usd,
                    "is_final_sale": li.is_final_sale,
                    "wrong_item_flag": li.wrong_item_flag,
                }
                for li in order.line_items
            ],
        }
