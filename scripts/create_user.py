import argparse
import asyncio
import getpass
import sys

from app.application.errors.exceptions import AppException
from app.application.services.auth_service import AuthService
from app.infrastructure.storage.postgres import get_postgres, get_uow


async def create_user(email: str, password: str, username: str | None) -> None:
    postgres = get_postgres()
    try:
        await postgres.init()
        await AuthService(get_uow).register(email, password, username)
    finally:
        await postgres.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a Faber account without enabling public signup.")
    parser.add_argument("email")
    parser.add_argument("--name")
    args = parser.parse_args()
    if not sys.stdin.isatty():
        parser.error("Run in an interactive terminal to enter the password securely.")
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Confirm password: "):
        parser.error("Passwords do not match.")
    try:
        asyncio.run(create_user(args.email, password, args.name))
    except AppException as exc:
        parser.exit(1, f"{exc}\n")
    print("Faber account created.")


if __name__ == "__main__":
    main()
