"""python -m companion: a co-pilot for Path of Exile 1 that listens, looks and speaks while you play."""

from __future__ import annotations

import asyncio
import sys

from gateway import config

COMMANDS = ("check", "report")


def main() -> None:
    arguments = sys.argv[1:]
    command = arguments.pop(0) if arguments[:1] and arguments[0] in COMMANDS else ""
    # The modules below read the settings as they are imported.
    config.settings = settings = config.from_command_line(
        arguments,
        program="python -m companion",
        usage="%(prog)s [check | report] [--config FILE] [options]",
        description="Start the Path of Exile co-pilot; check what works on this Mac; "
        "or report the last session. API keys stay in environment variables.",
    )
    from companion.app import DATABASE, names, run
    from companion.journal import Journal
    from companion.log import find_log
    from companion.report import report

    if command == "report":
        journal = Journal(DATABASE, names(settings.companion_character))
        if path := find_log(settings.companion_log):
            journal.read_log(path)
        else:
            print("找不到 Client.txt，下面只有以前读过的")
        print(report(journal))
        return
    if sys.platform != "darwin":
        sys.exit(
            "The companion runs on macOS 14 or later; only report works elsewhere."
        )
    if command == "check":
        from companion.check import check as run
    try:
        asyncio.run(run(settings))
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    except RuntimeError as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
