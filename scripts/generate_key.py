"""Generate a cryptographically secure MEETMAKER_API_KEY."""

import argparse
from pathlib import Path
import secrets


def generate_api_key(nbytes: int = 32) -> str:
    """Return a URL-safe random API key."""
    return secrets.token_urlsafe(nbytes)


def write_key_to_env(env_path: Path, key: str) -> None:
    """Insert or update MEETMAKER_API_KEY in an env file."""
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()
    else:
        lines = []

    updated = False
    new_lines: list[str] = []
    for line in lines:
        if line.startswith("MEETMAKER_API_KEY="):
            new_lines.append(f"MEETMAKER_API_KEY={key}")
            updated = True
        else:
            new_lines.append(line)

    if not updated:
        new_lines.append(f"MEETMAKER_API_KEY={key}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a MeetMaker API key.")
    parser.add_argument(
        "--write",
        action="store_true",
        help="Write or update MEETMAKER_API_KEY in .env",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=Path(".env"),
        help="Target env file when using --write (default: .env)",
    )
    args = parser.parse_args()

    key = generate_api_key()
    if args.write:
        write_key_to_env(args.env_file, key)
        print(f"Updated MEETMAKER_API_KEY in {args.env_file}")
    print(f"MEETMAKER_API_KEY={key}")


if __name__ == "__main__":
    main()
