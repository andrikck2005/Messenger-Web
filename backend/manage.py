"""SSH-only account ban management.

Run from the repository root:
    python backend/manage.py ban "username" "reason"
"""
# fmt: off

import argparse
import os
import sys

import psycopg2


def connect():
    return psycopg2.connect(
        dbname=os.getenv("DB_NAME", "messenger_db"),
        user=os.getenv("DB_USER", "messenger_user"),
        password=os.getenv("DB_PASSWORD", "pass"),
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
    )


def normalize_username(raw):
    value = raw.strip().removeprefix("@")
    if not value or len(value) > 30 or any(
        not (char.isalnum() or char == "_") for char in value
    ):
        raise ValueError("Invalid username")
    return "@" + value


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)

    ban = commands.add_parser("ban")
    ban.add_argument("username")
    ban.add_argument("reason")

    unban = commands.add_parser("unban")
    unban.add_argument("username")
    commands.add_parser("bans")

    args = parser.parse_args()
    try:
        with connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_name='users' AND column_name='is_banned'"
                )
                if not cur.fetchone():
                    print(
                        "Ban migration is not applied; deploy the backend first.",
                        file=sys.stderr,
                    )
                    return 2

                if args.command == "bans":
                    cur.execute(
                        "SELECT username, ban_reason, banned_at "
                        "FROM users WHERE is_banned ORDER BY banned_at DESC"
                    )
                    rows = cur.fetchall()
                    for username, reason, banned_at in rows:
                        print(f"{username}\t{reason or 'No reason'}\t{banned_at}")
                    if not rows:
                        print("No banned accounts.")
                    return 0

                username = normalize_username(args.username)
                cur.execute(
                    "SELECT id FROM users WHERE username=%s AND deleted_at IS NULL",
                    (username,),
                )
                row = cur.fetchone()
                if row is None:
                    print(f"Account {username} not found.", file=sys.stderr)
                    return 3

                if args.command == "ban":
                    reason = args.reason.strip()
                    if not reason:
                        print("A ban reason is required.", file=sys.stderr)
                        return 2
                    cur.execute(
                        "UPDATE users SET is_banned=TRUE, ban_reason=%s, "
                        "banned_at=CURRENT_TIMESTAMP WHERE id=%s",
                        (reason, row[0]),
                    )
                    print(f"Account {username} banned.")
                else:
                    cur.execute(
                        "UPDATE users SET is_banned=FALSE, ban_reason=NULL, "
                        "banned_at=NULL WHERE id=%s",
                        (row[0],),
                    )
                    print(f"Account {username} unbanned.")
        return 0
    except (psycopg2.Error, ValueError) as error:
        print(f"Administration failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
# fmt: on
