import os

from . import cli, startup

if __name__ == "__main__":
    folder = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    startup.check(os.path.join(folder, "requirements.txt"))
    raise SystemExit(cli.main())
