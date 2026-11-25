"""
main.py — Start the Smart Lab Asset Management app
==================================================
Run from the project folder:   py main.py

1. Reads DATABASE_URL from the .env file (database.py does not read .env itself).
2. Opens the login window (ui_screens.py).
"""

from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))   # must run BEFORE the database is used

from ui_screens import SmartLabApp  # noqa: E402  (import after load_dotenv on purpose)


def main() -> None:
    app = SmartLabApp()
    app.mainloop()


if __name__ == "__main__":
    main()
