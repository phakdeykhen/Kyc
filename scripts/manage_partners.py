"""Partner portal administration from the command line (uses the migration/owner connection).

  python scripts/manage_partners.py admin create admin@example.com "Platform Admin"
      → prompts for a password (twice); superadmins are never self-registered
  python scripts/manage_partners.py admin disable admin@example.com
  python scripts/manage_partners.py admin reset-2fa admin@example.com
  python scripts/manage_partners.py partners list [--status PENDING]
  python scripts/manage_partners.py logs purge [--days N]
      → deletes partner API request logs older than N days (default PARTNER_API_LOG_RETENTION_DAYS);
        run it daily from cron or a scheduled job

Approvals, rejections, quotas and Go Live decisions are made in the superadmin console
(/admin) so that every decision is attributed and audited.
"""

import argparse
import getpass
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import sqlalchemy as sa  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from kyc.core.config import get_settings  # noqa: E402
from kyc.db.partner_models import Partner, PartnerUser, PlatformAdmin  # noqa: E402
from kyc.partners.context import set_platform  # noqa: E402
from kyc.partners.usage import purge_logs  # noqa: E402
from kyc.partners.schemas import _email  # noqa: E402
from kyc.partners.security import hash_password, password_problem  # noqa: E402


def engine():
    settings = get_settings()
    url = settings.migration_database_url or settings.database_url
    return settings, sa.create_engine(url.get_secret_value())


def admin_create(email: str, name: str) -> None:
    settings, bound = engine()
    email = _email(email)
    password = getpass.getpass("New superadmin password: ")
    if password != getpass.getpass("Repeat password: "):
        raise SystemExit("Passwords differ.")
    problem = password_problem(password, email, name)
    if problem:
        raise SystemExit(problem)
    with Session(bound) as db, db.begin():
        set_platform(db)
        if db.scalar(sa.select(PlatformAdmin.id).where(PlatformAdmin.email == email)) or \
                db.scalar(sa.select(PartnerUser.id).where(PartnerUser.email == email)):
            raise SystemExit("An account with this email already exists.")
        db.add(PlatformAdmin(email=email, full_name=name, password_hash=hash_password(password, settings.portal_password_scrypt_n)))
    print(f"Superadmin {email} created. Sign in at /admin and turn on two-factor authentication.")


def admin_update(email: str, *, disable: bool = False, reset_2fa: bool = False) -> None:
    _, bound = engine()
    with Session(bound) as db, db.begin():
        set_platform(db)
        admin = db.scalar(sa.select(PlatformAdmin).where(PlatformAdmin.email == _email(email)))
        if admin is None:
            raise SystemExit("No such superadmin.")
        if disable:
            admin.active = False
        if reset_2fa:
            admin.totp_enabled, admin.totp_secret_ciphertext, admin.totp_key_version, admin.totp_last_step = False, None, None, None
    print("Updated.")


def partners_list(status: str | None) -> None:
    _, bound = engine()
    with Session(bound) as db, db.begin():
        set_platform(db)
        query = sa.select(Partner).order_by(Partner.created_at.desc())
        if status:
            query = query.where(Partner.status == status)
        for row in db.scalars(query):
            print(f"{row.id}  {row.status:<9} {row.production_status:<13} {row.country}  {row.company_name}")


def logs_purge(days: int | None) -> None:
    settings, bound = engine()
    days = days or settings.partner_api_log_retention_days
    if days < 1:
        raise SystemExit("--days must be at least 1.")
    deleted = purge_logs(lambda: Session(bound), days)
    print(f"Deleted {deleted} partner API log entries older than {days} days.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="group", required=True)
    admin = commands.add_parser("admin").add_subparsers(dest="action", required=True)
    create = admin.add_parser("create")
    create.add_argument("email")
    create.add_argument("name")
    for action in ("disable", "reset-2fa"):
        admin.add_parser(action).add_argument("email")
    partners = commands.add_parser("partners").add_subparsers(dest="action", required=True)
    listing = partners.add_parser("list")
    listing.add_argument("--status", choices=["PENDING", "ACTIVE", "REJECTED", "SUSPENDED"])
    logs = commands.add_parser("logs").add_subparsers(dest="action", required=True)
    logs.add_parser("purge").add_argument("--days", type=int)
    args = parser.parse_args()
    if args.group == "admin" and args.action == "create":
        admin_create(args.email, args.name)
    elif args.group == "admin":
        admin_update(args.email, disable=args.action == "disable", reset_2fa=args.action == "reset-2fa")
    elif args.group == "logs":
        logs_purge(args.days)
    else:
        partners_list(args.status)


if __name__ == "__main__":
    main()
