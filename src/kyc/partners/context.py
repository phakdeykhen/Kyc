"""Transaction-local PostgreSQL context for partner row-level security."""

from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.session import set_tenant


def _set(db: Session, name: str, value: str) -> None:
    if db.get_bind().dialect.name == "postgresql":
        db.execute(sa.text("SELECT set_config(:name, :value, true)"), {"name": name, "value": value})


def set_partner(db: Session, partner_id: UUID) -> None:
    """Partner-scoped work: only this partner's rows are visible."""
    _set(db, "app.partner_scope", "")
    _set(db, "app.partner_id", str(partner_id))


def set_platform(db: Session) -> None:
    """Platform work (registration, sign-in lookup, superadmin). Callers must filter explicitly."""
    _set(db, "app.partner_scope", "platform")


def clear_platform(db: Session) -> None:
    _set(db, "app.partner_scope", "")


def enter_environment(db: Session, organization_id: UUID) -> None:
    """Switch the tenant context to one partner environment's organization."""
    set_tenant(db, organization_id)
