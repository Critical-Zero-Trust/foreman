"""Command line. Exit 0 done, 1 selftest failed, 2 refused or bad usage."""

import argparse
import os
import sys
import unittest

from . import VERSION, gitcheck, install, source

TOOL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def parser():
    top = argparse.ArgumentParser(prog="claude-render", allow_abbrev=False,
                                  description="Render a profile into a folder laid out like ~/.claude.")
    top.add_argument("--version", action="version", version=VERSION)
    commands = top.add_subparsers(dest="command", required=True)
    for name, text in (("plan", "show what apply would do; write nothing"), ("apply", "write the rendered files"),
                       ("uninstall", "restore or remove what apply wrote")):
        command = commands.add_parser(name, help=text, allow_abbrev=False)
        if name != "uninstall":
            command.add_argument("--profile", required=True, help="profile folder")
        command.add_argument("--target", required=True, help="output folder; there is no default")
        if name == "apply":
            command.add_argument("--require-main", action="store_true",
                                 help="refuse unless the checkout is clean and equal to origin/main")
    commands.add_parser("selftest", help="run the tool's tests")
    return top


def selftest():
    tests = unittest.defaultTestLoader.discover(os.path.join(TOOL_DIR, "tests"), top_level_dir=TOOL_DIR)
    return 0 if unittest.TextTestRunner(verbosity=1).run(tests).wasSuccessful() else 1


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "selftest":
            return selftest()
        if not args.target:
            raise source.Refused("--target is empty")
        if args.command == "uninstall":
            lines = install.uninstall(args.target)
        else:
            outputs, sources = source.render(args.profile)
            if getattr(args, "require_main", False):
                gitcheck.require_main(args.profile, sources, TOOL_DIR)
            lines = getattr(install, args.command)(args.target, outputs)
        print("\n".join(lines))
        return 0
    except source.Refused as exc:
        sys.stderr.write("claude-render: refused, nothing was written:\n")
        for reason in exc.reasons:
            sys.stderr.write(f"  - {reason}\n")
        return 2
    except OSError as exc:
        sys.stderr.write(f"claude-render: stopped on a file error: {exc}\n")
        sys.stderr.write("claude-render: run plan to see what is in place; apply may be run again.\n")
        return 2
