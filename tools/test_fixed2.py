"""Run a repeating signal schedule over NATS.

Run from the repository root, for example:
    python tools/test_fixed2.py --config tools/test_fixed_266B.json

Schedules may define per-group green_start_s and green_end_s windows or list
events as [cycle_time_s, group_number, "green" or "red"]. Startup always sends
ALL_RED before starting the cycle counter. Stop Clockwork before using this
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
        description="Run a repeating fixed signal-group schedule.",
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
) -> tuple[
    str,
    str,
    int,
    float,
    float,
    list[tuple[float, int, bool]],
    list[int],
    set[int],
]:
    with filename.resolve().open(encoding="utf-8") as config_file:
        config: dict[str, Any] = json.load(config_file)

    controller_id = str(config.get("controller_id", "266"))
    all_red_time = float(config["ALL_RED_TIME"])
    cycle_seconds = float(config["cycle_seconds"])
    if not math.isfinite(all_red_time) or all_red_time < 0:
        raise ValueError("ALL_RED_TIME must be a finite number, zero or greater")
    if not math.isfinite(cycle_seconds) or cycle_seconds <= 0:
        raise ValueError("cycle_seconds must be a finite number greater than zero")

    events: list[tuple[float, int, bool]] = []
    always_red_groups: set[int] = set()
    raw_windows = config.get("groups")
    raw_events = config.get("events")
    if raw_windows is not None and raw_events is not None:
        raise ValueError("Define either groups green windows or events, not both")

    if raw_windows is not None:
        if not isinstance(raw_windows, dict) or not raw_windows:
            raise ValueError("groups must be a non-empty object of green windows")
        group_ids = []
        for raw_id, window in raw_windows.items():
            try:
                group_id = int(raw_id)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid signal group ID: {raw_id!r}") from exc
            if group_id <= 0:
                raise ValueError(f"Signal group ID must be positive: {raw_id!r}")
            group_ids.append(group_id)
            if window is None:
                # Null window means the group remains red after startup ALL_RED.
                always_red_groups.add(group_id)
                continue
            if not isinstance(window, dict):
                raise ValueError(
                    f"Group {group_id}: expected an object with green_start_s and green_end_s, "
                    "or null for always red",
                )
            try:
                green_start = float(window["green_start_s"])
                green_end = float(window["green_end_s"])
            except (TypeError, KeyError, ValueError) as exc:
                raise ValueError(
                    f"Group {group_id}: expected numeric green_start_s and green_end_s",
                ) from exc
            if not math.isfinite(green_start) or not (0 <= green_start < cycle_seconds):
                raise ValueError(
                    f"Group {group_id}: green_start_s must be in [0, cycle_seconds)",
                )
            if not math.isfinite(green_end) or not (0 <= green_end <= cycle_seconds):
                raise ValueError(
                    f"Group {group_id}: green_end_s must be in [0, cycle_seconds]",
                )
            if green_start == green_end:
                raise ValueError(
                    f"Group {group_id}: green start and end cannot be equal; "
                    "use null for always red or 0 and cycle_seconds for always green",
                )
            if green_start == 0 and green_end == cycle_seconds:
                # This green command happens once after startup ALL_RED and remains on.
                events.append((0.0, group_id, True))
            else:
                events.append((green_start, group_id, True))
                # A cycle-end red transition is represented by cycle time zero in
                # the next cycle, so schedule it at the next cycle boundary.
                red_time = (
                    cycle_seconds
                    if green_end in {0, cycle_seconds}
                    else green_end
                )
                events.append((red_time, group_id, False))
        if len(set(group_ids)) != len(group_ids):
            raise ValueError("groups contains duplicate numeric group IDs")
    else:
        if not isinstance(raw_events, list) or not raw_events:
            raise ValueError(
                "events must be a non-empty list of [cycle_time, group, command]",
            )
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
        group_ids = sorted({group_id for _, group_id, _ in events})

    if not events and not group_ids:
        raise ValueError("schedule must define at least one signal group")

    nats_config = config.get("nats", {})
    server = str(nats_config.get("server", nats_config.get("url", "localhost")))
    port = int(nats_config.get("port", 4222))
    return (
        controller_id,
        server,
        port,
        all_red_time,
        cycle_seconds,
        events,
        sorted(group_ids),
        always_red_groups,
    )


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


def report_schedule_gaps(
    events: list[tuple[float, int, bool]],
    groups: list[int],
    always_red_groups: set[int],
) -> None:
    """List groups without both command colors configured in the cycle."""
    configured_commands: dict[int, set[bool]] = {}
    for _, group_id, green in events:
        configured_commands.setdefault(group_id, set()).add(green)

    missing = []
    for group_id in groups:
        if group_id in always_red_groups:
            continue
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
    elif all(group_id in always_red_groups for group_id in groups):
        print("Cycle configuration check: all groups remain red.", flush=True)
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
        groups,
        always_red_groups,
    ) = load_schedule(args.config)
    if not args.no_sort:
        events.sort(key=lambda event: (event[1], event[0]))
    report_schedule_gaps(events, groups, always_red_groups)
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
    activated_green_groups: set[int] = set()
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
                        if green:
                            await send_group(group_id, True, "0.00 s")
                            activated_green_groups.add(group_id)
                        elif group_id in activated_green_groups:
                            await send_group(group_id, False, "0.00 s")
                        # Before the first green, ALL_RED already establishes red.
                        next_due[index] = math.inf
                    else:
                        while now >= next_due[index]:
                            event_cycle_time = (
                                (next_due[index] - start_time) % cycle_seconds
                            )
                            if green:
                                await send_group(
                                    group_id,
                                    True,
                                    f"{event_cycle_time:.2f} s",
                                )
                                activated_green_groups.add(group_id)
                            elif group_id in activated_green_groups:
                                await send_group(
                                    group_id,
                                    False,
                                    f"{event_cycle_time:.2f} s",
                                )
                            next_due[index] += cycle_seconds
                for group_id in groups:
                    # Keep every group's current command alive, including RED
                    # while waiting for its first scheduled green transition.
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
