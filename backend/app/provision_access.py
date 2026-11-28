"""Local administrator token provisioning for operators and marshals.

Run on the trusted backend host. Tokens are printed once to stdout and expire.
This command does not expose a public registration or privilege escalation API.
"""

import argparse
import asyncio
from datetime import datetime, timedelta, timezone

import jwt
from sqlalchemy import select

from app.core.config import get_settings
from app.database.database import dispose_database, get_session_factory
from app.models import Property, PropertyMembership, User
from app.models.operations import MarshalProfile


def issue_access_token(subject, property_ids, role, minutes=60):
    settings = get_settings()
    if not settings.auth_enabled or len(settings.jwt_secret) < 32:
        raise ValueError(
            "Enable authentication and configure JWT_SECRET before issuing tokens."
        )
    if role not in {"operator", "marshal"} or not subject or not property_ids:
        raise ValueError("Subject, properties and a supported role are required.")
    now = datetime.now(timezone.utc)
    claims = {
        "sub": subject,
        "scope": "read write" if role == "operator" else "dispatch:respond",
        "property_ids": sorted(set(property_ids)),
        "iat": now,
        "exp": now + timedelta(minutes=minutes),
    }
    if settings.jwt_issuer:
        claims["iss"] = settings.jwt_issuer
    return jwt.encode(claims, settings.jwt_secret, algorithm=settings.jwt_algorithm)


async def provision(args):
    try:
        # Fail configuration checks before creating any records.
        token = issue_access_token(
            args.subject, args.property_id, args.role, args.minutes
        )
        async with get_session_factory()() as session, session.begin():
            for property_id in set(args.property_id):
                property_record = await session.get(Property, property_id)
                if not property_record or not property_record.active:
                    raise ValueError(
                        f"Property {property_id} does not exist or is inactive."
                    )
            if args.role == "marshal":
                if len(set(args.property_id)) != 1:
                    raise ValueError(
                        "A marshal profile belongs to exactly one property."
                    )
                property_id = args.property_id[0]
                user = await session.scalar(
                    select(User).where(User.subject == args.subject).with_for_update()
                )
                if user is None:
                    user = User(
                        subject=args.subject, display_name=args.subject, active=True
                    )
                    session.add(user)
                    await session.flush()
                if not user.active:
                    raise ValueError("This user is inactive.")
                membership = await session.scalar(
                    select(PropertyMembership).where(
                        PropertyMembership.user_id == user.id,
                        PropertyMembership.property_id == property_id,
                    )
                )
                if membership and (
                    membership.role != "marshal" or not membership.active
                ):
                    raise ValueError(
                        "Existing membership is not an active marshal; no changes made."
                    )
                if membership is None:
                    session.add(
                        PropertyMembership(
                            user_id=user.id, property_id=property_id, role="marshal"
                        )
                    )
                profile = await session.scalar(
                    select(MarshalProfile).where(MarshalProfile.user_id == user.id)
                )
                if profile and (
                    not profile.active or profile.property_id != property_id
                ):
                    raise ValueError(
                        "Existing marshal profile is inactive or belongs to another property."
                    )
                if profile is None:
                    session.add(
                        MarshalProfile(
                            user_id=user.id,
                            property_id=property_id,
                            active=True,
                            capacity=1,
                        )
                    )
        print(token)
    finally:
        await dispose_database()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--role", choices=["operator", "marshal"], required=True)
    parser.add_argument("--property-id", type=int, action="append", required=True)
    parser.add_argument("--minutes", type=int, default=60)
    args = parser.parse_args()
    if (
        not 1 <= len(args.subject) <= 255
        or not 1 <= args.minutes <= 60
        or any(id < 1 for id in args.property_id)
    ):
        parser.error(
            "Subject must be 1–255 characters, property IDs positive, and lifetime 1–60 minutes."
        )
    asyncio.run(provision(args))


if __name__ == "__main__":
    main()
