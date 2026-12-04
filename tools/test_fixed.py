"""Run fixed, repeating signal-group green windows over NATS.

Run from the repository root, for example:
    python tools/test_fixed.py --config tools/test_fixed.example.json

Stop Clockwork before using this utility. It publishes to group.control.
The cycle counter starts at zero when this program starts.
Press q to send RED to all configured groups and exit. Other exits send no
shutdown RED commands.
"""

import argparse
import asyncio
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import nats
from nats.errors import NoServersError


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = PROJECT_ROOT / "tools" / "test_fixed.example.json"
STATUS_PREFIX = "group.status"
CONTROL_PREFIX = "group.control"
POLL_INTERVAL = 0.05


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Cycle configured signal groups through fixed green windows.",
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
    return parser.parse_args()


def load_schedule(
    filename: Path,
) -> tuple[str, str, int, float, float, dict[int, tuple[float, float]]]:
    config_path = filename.resolve()
    with config_path.open(encoding="utf-8") as config_file:
        config: dict[str, Any] = json.load(config_file)

    controller_id = str(config.get("controller_id", "266"))
    all_red_time = float(config["ALL_RED_TIME"])
    cycle_seconds = float(config["cycle_seconds"])
    if all_red_time < 0:
        raise ValueError("ALL_RED_TIME must be zero or greater")
    if cycle_seconds <= 0:
        raise ValueError("cycle_seconds must be greater than zero")

    raw_groups = config.get("groups")
    if not isinstance(raw_groups, dict) or not raw_groups:
        raise ValueError("groups must be a non-empty JSON object")

    groups: dict[int, tuple[float, float]] = {}
    for raw_id, window in raw_groups.items():
        try:
            group_id = int(raw_id)
            green_start = float(window["green_start_s"])
            green_end = float(window["green_end_s"])
        except (TypeError, KeyError, ValueError) as exc:
            raise ValueError(
                f"Invalid schedule for group {raw_id!r}; expected green_start_s and green_end_s",
            ) from exc
        if group_id <= 0:
            raise ValueError(f"Group ID must be positive: {raw_id!r}")
        if not (0 <= green_start < cycle_seconds):
            raise ValueError(
                f"Group {group_id}: green_start_s must be in [0, cycle_seconds)",
            )
        if not (0 <= green_end <= cycle_seconds):
            raise ValueError(
                f"Group {group_id}: green_end_s must be in [0, cycle_seconds]",
            )
        if green_start == green_end:
            raise ValueError(f"Group {group_id}: green start and end cannot be equal")
        groups[group_id] = (green_start, green_end)

    nats_config = config.get("nats", {})
    server = str(nats_config.get("server", nats_config.get("url", "localhost")))
    port = int(nats_config.get("port", 4222))
    return controller_id, server, port, all_red_time, cycle_seconds, groups


def make_nats_url(server: str, port: int) -> str:
    server = server.strip()
    if "://" in server:
        if (
            server.startswith("nats://")
            and server.rsplit(":", maxsplit=1)[-1].isdigit()
        ):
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


def is_green(cycle_time: float, start: float, end: float) -> bool:
    if start < end:
        return start <= cycle_time < end
    # A start later than the end means the green interval crosses cycle time zero.
    return cycle_time >= start or cycle_time < end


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
        groups,
    ) = load_schedule(args.config)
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
        for group_id in sorted(groups):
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
            for group_id in sorted(groups):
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
            while True:
                if quit_task is not None and quit_task.done():
                    quit_requested = quit_task.result()
                    if quit_requested:
                        break
                    quit_task = None

                now = time.monotonic()
                elapsed = now - start_time
                cycle_time = elapsed % cycle_seconds
                for group_id, (green_start, green_end) in groups.items():
                    desired_green = is_green(cycle_time, green_start, green_end)
                    if last_sent.get(group_id) != desired_green:
                        await send_group(group_id, desired_green, f"{cycle_time:.2f} s")
                    elif now - last_sent_at[group_id] >= args.heartbeat_interval:
                        await send_group(
                            group_id,
                            desired_green,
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
            for group_id in sorted(groups):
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
