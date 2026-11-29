from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone

from sqlalchemy import select

from api.app.config import Settings
from api.app.database import Base, make_engine, make_session_factory
from api.app.models import ApiKey
from api.app.security import ALLOWED_PERMISSIONS, generate_api_key, key_digest


def main(argv: list[str] | None = None, settings: Settings | None = None) -> int:
    parser = argparse.ArgumentParser(prog="manage_keys")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("--name", required=True)
    create.add_argument("--permissions", default="jobs:read")
    commands.add_parser("list")
    revoke = commands.add_parser("revoke")
    revoke.add_argument("key_id")
    args = parser.parse_args(argv)

    settings = settings or Settings.from_env()
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    try:
        with factory.begin() as session:
            if args.command == "create":
                permissions = sorted(set(args.permissions.split(",")))
                if not args.name.strip() or len(args.name) > 100 or not set(permissions) <= ALLOWED_PERMISSIONS:
                    parser.error("invalid name or permissions")
                secret, key_id = generate_api_key()
                session.add(ApiKey(id=key_id, name=args.name.strip(), digest=key_digest(secret, settings.key_pepper), permissions=json.dumps(permissions)))
                output = {"id": key_id, "name": args.name.strip(), "permissions": permissions, "secret": secret}
            elif args.command == "list":
                records = session.scalars(select(ApiKey).order_by(ApiKey.created_at)).all()
                output = [{"id": key.id, "name": key.name, "permissions": json.loads(key.permissions), "revoked": key.revoked_at is not None} for key in records]
            else:
                record = session.get(ApiKey, args.key_id)
                if record is None:
                    parser.error("API key not found")
                record.revoked_at = datetime.now(timezone.utc)
                output = {"id": record.id, "revoked": True}
        print(json.dumps(output))
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
