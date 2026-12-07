"""Run a repeating event-based signal schedule over NATS.

Run from the repository root, for example:
    python tools/test_fixed2.py --config tools/test_fixed_266B.json

Each event is [cycle_time_s, group_number, "green" or "red"]. Events repeat
every cycle. A green can therefore continue across cycle time zero when its
red event occurs later in the next cycle. Stop Clockwork before using this
utility. Press q to command every configured group red and exit; other exits
do not send shutdown red commands.
"""

import argparse
import asyncio
import json
import math
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import nats
from nats.errors import NoServersError


DEFAULT_CONFIG = Path(__file__).with_name("test_fixed_266B.json")
STATUS_PREFIX = "group.status"
CONTROL_PREFIX = "group.control"
POLL_INTERVAL = 0.05


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run a repeating event-based signal-group schedule.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help=f"JSON schedule file (default: {DEFAULT_CONFIG})",
    )
    parser.add_argument("--nats-server", help="NATS host or nats:// URL override")
    parser.add_argument("--nats-port", type=int, help="NATS port override")
    parser.add_argument(
        "--heartbeat-interval",
        type=float,
        default=2.0,
        help="Repeat each group's current command after this many seconds",
    )
    parser.add_argument(
        "--show-substate",
        action="store_true",
        help="Print received group.status messages, including substate",
    )
    parser.add_argument(
        "--no-sort",
        action="store_true",
        help="Keep the event order from the JSON file instead of sorting by group",
    )
    return parser.parse_args()


def load_schedule(
    filename: Path,
) -> tuple[str, str, int, float, float, list[tuple[float, int, bool]]]:
    with filename.resolve().open(encoding="utf-8") as config_file:
        config: dict[str, Any] = json.load(config_file)

    controller_id = str(config.get("controller_id", "266"))
    all_red_time = float(config["ALL_RED_TIME"])
    cycle_seconds = float(config["cycle_seconds"])
    if not math.isfinite(all_red_time) or all_red_time < 0:
        raise ValueError("ALL_RED_TIME must be a finite number, zero or greater")
    if not math.isfinite(cycle_seconds) or cycle_seconds <= 0:
        raise ValueError("cycle_seconds must be a finite number greater than zero")

    raw_events = config.get("events")
    if not isinstance(raw_events, list) or not raw_events:
        raise ValueError("events must be a non-empty list of [cycle_time, group, command]")

    events: list[tuple[float, int, bool]] = []
    for row_number, row in enumerate(raw_events, start=1):
        if not isinstance(row, list) or len(row) != 3:
            raise ValueError(
                f"Event row {row_number} must be [cycle_time_s, group_number, command]",
            )
        try:
            cycle_time = float(row[0])
            group_id = int(row[1])
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Event row {row_number} must start with a numeric time and group ID",
            ) from exc
        command = str(row[2]).strip().lower()
        if not math.isfinite(cycle_time) or not (0 <= cycle_time < cycle_seconds):
            raise ValueError(
                f"Event row {row_number}: cycle_time_s must be in [0, cycle_seconds)",
            )
        if group_id <= 0:
            raise ValueError(f"Event row {row_number}: group number must be positive")
        if command not in {"green", "red"}:
            raise ValueError(
                f"Event row {row_number}: command must be 'green' or 'red'",
            )
        events.append((cycle_time, group_id, command == "green"))

    nats_config = config.get("nats", {})
    server = str(nats_config.get("server", nats_config.get("url", "localhost")))
    port = int(nats_config.get("port", 4222))
    return controller_id, server, port, all_red_time, cycle_seconds, events


def make_nats_url(server: str, port: int) -> str:
    server = server.strip()
    if "://" in server:
        if server.startswith("nats://") and server.rsplit(":", maxsplit=1)[-1].isdigit():
            return server
        return f"{server}:{port}"
    if server.rsplit(":", maxsplit=1)[-1].isdigit():
        return f"nats://{server}"
    return f"nats://{server}:{port}"


def format_nats_timestamp() -> str:
    now_ns = time.time_ns()
    seconds, nanoseconds = divmod(now_ns, 1_000_000_000)
    timestamp = datetime.fromtimestamp(seconds, tz=UTC)
    return f"{timestamp.strftime('%Y-%m-%dT%H:%M:%S')}.{nanoseconds:09d}"


def report_schedule_gaps(events: list[tuple[float, int, bool]]) -> None:
    """List groups without both command colors configured in the cycle."""
    configured_commands: dict[int, set[bool]] = {}
    for _, group_id, green in events:
        configured_commands.setdefault(group_id, set()).add(green)

    groups = sorted({group_id for _, group_id, _ in events})
    missing = []
    for group_id in groups:
        commands = configured_commands.get(group_id, set())
        missing_commands = []
        if True not in commands:
            missing_commands.append("green")
        if False not in commands:
            missing_commands.append("red")
        if missing_commands:
            missing.append(
                f"group {group_id} (missing {', '.join(missing_commands)})",
            )

    if missing:
        print(
            "Cycle configuration warning: these groups do not have both "
            "green and red commands configured: "
            + "; ".join(missing),
            flush=True,
        )
    else:
        print(
            "Cycle configuration check: every group has green and red "
            "commands configured.",
            flush=True,
        )


async def wait_for_q() -> bool:
    """Wait for q; on Windows, detect the key without requiring Enter."""
    if sys.platform == "win32":
        import msvcrt

        while True:
            await asyncio.sleep(POLL_INTERVAL)
            while msvcrt.kbhit():
                if msvcrt.getwch().lower() == "q":
                    return True

    while True:
        line = await asyncio.to_thread(sys.stdin.readline)
        if line == "":
            return False
        if line.strip().lower() == "q":
            return True


async def run() -> None:
    program_started = time.monotonic()
    args = parse_args()
    if args.heartbeat_interval <= 0:
        raise ValueError("heartbeat interval must be greater than zero")

    (
        controller_id,
        configured_server,
        configured_port,
        all_red_time,
        cycle_seconds,
        events,
    ) = load_schedule(args.config)
    if not args.no_sort:
        events.sort(key=lambda event: (event[1], event[0]))
    groups = sorted({group_id for _, group_id, _ in events})
    report_schedule_gaps(events)
    server = args.nats_server or configured_server
    port = args.nats_port or configured_port
    nats_url = make_nats_url(server, port)
    nc = await nats.connect(nats_url)
    last_status_printed: dict[int, tuple[str, str]] = {}
    last_sent: dict[int, bool] = {}
    last_sent_at: dict[int, float] = {}

    async def status_handler(msg: Any) -> None:
        try:
            data = json.loads(msg.data.decode("utf-8"))
            parts = data.get("id", "").split(".")
            if len(parts) != 4 or ".".join(parts[:2]) != STATUS_PREFIX:
                return
            if parts[2] != controller_id:
                return
            group_id = int(parts[3])
            if group_id not in groups:
                return
            substate = str(data.get("substate", "")).strip()
            if substate.upper() in {"0", "<", "N"}:
                color = "transition"
            elif substate.isdigit():
                color = "green" if int(substate) else "transition"
            elif substate.isalpha():
                color = "red"
            else:
                green = data.get("green")
                color = (
                    "green"
                    if green is True
                    else "red"
                    if green is False
                    else "transition"
                )
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
            if args.show_substate:
                print(f"Ignoring malformed status on {msg.subject}.", flush=True)
            return

        current = (color, substate)
        if args.show_substate and last_status_printed.get(group_id) != current:
            last_status_printed[group_id] = current
            print(
                f"Group {group_id}: status {color}, substate {substate!r}.",
                flush=True,
            )

    await nc.subscribe(f"{STATUS_PREFIX}.{controller_id}.*", cb=status_handler)
    await nc.flush()

    async def send_group(
        group_id: int,
        green: bool,
        counter: str,
        *,
        announce: bool = True,
    ) -> None:
        subject = f"{CONTROL_PREFIX}.{controller_id}.{group_id}"
        payload = {
            "id": subject,
            "tstamp": format_nats_timestamp(),
            "substate": "1" if green else "a",
            "group": group_id,
            "green": green,
        }
        await nc.publish(subject, json.dumps(payload).encode("utf-8"))
        last_sent[group_id] = green
        last_sent_at[group_id] = time.monotonic()
        if announce:
            print(
                f"Cycle counter {counter}: sent {'green' if green else 'red'} "
                f"to group {group_id}.",
                flush=True,
            )

    start_time: float | None = None
    quit_task: asyncio.Task[bool] | None = None
    quit_requested = False
    try:
        quit_task = asyncio.create_task(wait_for_q())
        for group_id in groups:
            await send_group(group_id, False, f"ALL_RED ({all_red_time:g} s)")

        all_red_started = time.monotonic()
        all_red_ends = all_red_started + all_red_time
        while time.monotonic() < all_red_ends:
            if quit_task is not None and quit_task.done():
                quit_requested = quit_task.result()
                if quit_requested:
                    break
                quit_task = None
            now = time.monotonic()
            for group_id in groups:
                if now - last_sent_at[group_id] >= args.heartbeat_interval:
                    await send_group(
                        group_id,
                        False,
                        f"ALL_RED ({all_red_time:g} s)",
                        announce=False,
                    )
            await asyncio.sleep(
                min(POLL_INTERVAL, max(0.0, all_red_ends - time.monotonic())),
            )

        if not quit_requested:
            start_time = time.monotonic()
            print(
                "ALL_RED completed; elapsed since startup: "
                f"{start_time - program_started:.2f} s.",
                flush=True,
            )
            next_due = [start_time + event[0] for event in events]
            while True:
                if quit_task is not None and quit_task.done():
                    quit_requested = quit_task.result()
                    if quit_requested:
                        break
                    quit_task = None

                now = time.monotonic()
                cycle_time = (now - start_time) % cycle_seconds
                due_indices = [
                    index
                    for index, due_time in enumerate(next_due)
                    if now >= due_time
                ]
                due_indices.sort(
                    key=lambda index: (
                        next_due[index],
                        events[index][1] if not args.no_sort else index,
                    ),
                )
                for index in due_indices:
                    event_time, group_id, green = events[index]
                    if event_time == 0:
                        await send_group(group_id, green, "0.00 s")
                        next_due[index] = math.inf
                    else:
                        while now >= next_due[index]:
                            event_cycle_time = (
                                (next_due[index] - start_time) % cycle_seconds
                            )
                            await send_group(
                                group_id,
                                green,
                                f"{event_cycle_time:.2f} s",
                            )
                            next_due[index] += cycle_seconds
                for group_id in groups:
                    if now - last_sent_at[group_id] >= args.heartbeat_interval:
                        await send_group(
                            group_id,
                            last_sent[group_id],
                            f"{cycle_time:.2f} s",
                            announce=False,
                        )
                await asyncio.sleep(POLL_INTERVAL)
    finally:
        if quit_task is not None and not quit_task.done():
            quit_task.cancel()
            await asyncio.gather(quit_task, return_exceptions=True)
        if quit_requested:
            counter = (
                "ALL_RED"
                if start_time is None
                else f"{(time.monotonic() - start_time) % cycle_seconds:.2f} s"
            )
            for group_id in groups:
                try:
                    await send_group(group_id, False, counter)
                except Exception as exc:
                    print(
                        f"Warning: could not send red to group {group_id}: {exc}",
                        flush=True,
                    )
        await nc.drain()


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, KeyError, json.JSONDecodeError, NoServersError) as exc:
        raise SystemExit(f"Error: {exc}") from exc
