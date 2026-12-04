"""Manually toggle ITC signal groups using their reported NATS status.

Run from the repository root, for example:
    python tools/test_control.py --nats-server 10.8.0.36

Stop Clockwork before using this utility. Both tools publish to group.control.
"""

import argparse
import asyncio
import json
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import nats
import yaml
from nats.errors import NoServersError


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONF = (
    PROJECT_ROOT
    / "models"
    / "JS_266_DEMO"
    / "contr"
    / "JS1_266_DEMO_042026E3_logical_groups_test.yaml"
)
STATUS_PREFIX = "group.status"
CONTROL_PREFIX = "group.control"
TRANSITION_SUBSTATES = {"0", "<", "N"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Toggle 266 signal groups from their latest group.status reports. "
            "Enter a group number, a for all-red, or q to quit."
        ),
    )
    parser.add_argument(
        "--conf-file",
        type=Path,
        default=DEFAULT_CONF,
        help=f"Clockwork YAML configuration (default: {DEFAULT_CONF})",
    )
    parser.add_argument(
        "--controller-id",
        default="266",
        help="Controller ID from the configuration (default: 266)",
    )
    parser.add_argument(
        "--nats-server",
        help="NATS host, host:port, or nats:// URL; defaults to the config",
    )
    parser.add_argument(
        "--nats-port",
        type=int,
        help="NATS port override (default: config value or 4222)",
    )
    parser.add_argument(
        "--status-timeout",
        type=float,
        default=3.0,
        help="Maximum status age allowed before sending a command (seconds)",
    )
    parser.add_argument(
        "--ack-timeout",
        type=float,
        default=5.0,
        help="Seconds to wait for the requested state before warning",
    )
    parser.add_argument(
        "--heartbeat-interval",
        type=float,
        default=2.0,
        help="Repeat the latest group.control command after this much idle time",
    )
    parser.add_argument(
        "--shutdown-timeout",
        type=float,
        default=3.0,
        help="Wait this long for all groups to report red when quitting",
    )
    return parser.parse_args()


def load_configuration(
    filename: Path,
    controller_id: str,
) -> tuple[set[int], str, int]:
    conf_path = filename if filename.is_absolute() else PROJECT_ROOT / filename
    with conf_path.open(encoding="utf-8") as config_file:
        raw_conf: dict[str, Any] = yaml.safe_load(config_file)

    controllers = raw_conf.get("clockwork", {}).get("controllers", [])
    controller = next(
        (item for item in controllers if str(item.get("id")) == str(controller_id)),
        None,
    )
    if controller is None:
        configured_ids = ", ".join(str(item.get("id")) for item in controllers)
        raise ValueError(
            f"Controller {controller_id!r} was not found in {conf_path}. "
            f"Configured controller IDs: {configured_ids or '(none)'}.",
        )

    options = controller.get("options", {})
    configured_groups = options.get("group_list")
    if configured_groups is None:
        configured_groups = options.get("signal_groups", {}).keys()

    groups: set[int] = set()
    for group_id in configured_groups:
        match = re.fullmatch(r"group([1-9][0-9]*)", str(group_id))
        if match:
            groups.add(int(match.group(1)))
    if not groups:
        raise ValueError(
            f"No numbered signal groups were found for controller {controller_id}.",
        )

    nats_conf = raw_conf.get("nats", {})
    server = str(
        nats_conf.get("url")
        or nats_conf.get("server")
        or nats_conf.get("ip")
        or "localhost",
    )
    port = int(nats_conf.get("port") or 4222)
    return groups, server, port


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
    """Match Clockwork's UTC timestamp format, including 9 fractional digits."""
    now_ns = time.time_ns()
    seconds, nanoseconds = divmod(now_ns, 1_000_000_000)
    timestamp = datetime.fromtimestamp(seconds, tz=UTC)
    return f"{timestamp.strftime('%Y-%m-%dT%H:%M:%S')}.{nanoseconds:09d}"


def classify_status(message: dict[str, Any]) -> tuple[str, str]:
    substate = str(message.get("substate", "")).strip()
    if substate.upper() in TRANSITION_SUBSTATES:
        return "transition", substate

    if substate.isdigit():
        if int(substate) == 0:
            return "transition", substate
        return "green", substate
    if substate.isalpha():
        return "red", substate

    reported_green = message.get("green")
    if isinstance(reported_green, bool):
        return ("green" if reported_green else "red", substate)
    return "transition", substate


async def run() -> None:
    args = parse_args()
    if args.heartbeat_interval <= 0 or args.shutdown_timeout <= 0:
        raise ValueError("Heartbeat and shutdown timeouts must be positive.")
    groups, configured_server, configured_port = load_configuration(
        args.conf_file,
        str(args.controller_id),
    )
    server = args.nats_server or configured_server
    port = args.nats_port or configured_port
    nats_url = make_nats_url(server, port)
    controller_id = str(args.controller_id)

    latest_status: dict[int, dict[str, Any]] = {}
    pending: dict[int, tuple[str, float]] = {}
    last_command: tuple[str, dict[str, Any]] | None = None
    last_message_at: float | None = None
    shutdown_status_event = asyncio.Event()
    output_lock = asyncio.Lock()
    command_lock = asyncio.Lock()
    nc = await nats.connect(nats_url)

    async def report(message: str) -> None:
        async with output_lock:
            print(f"\n{message}", flush=True)

    async def send_control_message(
        subject: str,
        command: dict[str, Any],
        *,
        remember_as_latest: bool = True,
    ) -> float:
        nonlocal last_command, last_message_at
        async with command_lock:
            outgoing = {
                "id": command["id"],
                "tstamp": format_nats_timestamp(),
                "substate": command["substate"],
                "group": command["group"],
                "green": command["green"],
            }
            sent_at = time.monotonic()
            await nc.publish(subject, json.dumps(outgoing).encode("utf-8"))
            await nc.flush()
            last_message_at = time.monotonic()
            if remember_as_latest:
                outgoing.pop("tstamp", None)
                last_command = (subject, outgoing)
            return sent_at

    async def status_handler(msg: Any) -> None:
        try:
            data = json.loads(msg.data.decode("utf-8"))
            message_id = data.get("id", "")
            id_parts = message_id.split(".") if isinstance(message_id, str) else []
            if (
                len(id_parts) != 4
                or ".".join(id_parts[:2]) != STATUS_PREFIX
                or id_parts[2] != controller_id
            ):
                return
            group_id = int(id_parts[3])
            if group_id not in groups:
                return
            color, substate = classify_status(data)
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
            await report(f"Ignoring malformed status on {msg.subject}.")
            return

        received_at = time.monotonic()
        previous = latest_status.get(group_id)
        latest_status[group_id] = {
            "color": color,
            "substate": substate,
            "received_at": received_at,
        }
        shutdown_status_event.set()

        waiting = pending.get(group_id)
        if waiting and color == waiting[0]:
            del pending[group_id]
            await report(
                f"Group {group_id}: confirmed {color} (substate {substate!r}).",
            )
        elif previous is None or (previous["color"], previous["substate"]) != (
            color,
            substate,
        ):
            await report(
                f"Group {group_id}: {color}, substate {substate!r}.",
            )

    await nc.subscribe(
        f"{STATUS_PREFIX}.{controller_id}.*",
        cb=status_handler,
    )
    await nc.flush()

    async def monitor_acknowledgements() -> None:
        nonlocal last_message_at
        while True:
            await asyncio.sleep(0.25)
            now = time.monotonic()

            if (
                last_command is not None
                and last_message_at is not None
                and now - last_message_at >= args.heartbeat_interval
            ):
                subject, command = last_command
                try:
                    await send_control_message(
                        subject,
                        command,
                        remember_as_latest=False,
                    )
                    await report(f"Heartbeat: repeated the last command on {subject}.")
                except Exception as exc:
                    # Keep the monitor alive and retry at the normal interval.
                    last_message_at = time.monotonic()
                    await report(f"Heartbeat publish failed: {exc}")

            expired = [
                group_id
                for group_id, (_, sent_at) in pending.items()
                if now - sent_at >= args.ack_timeout
            ]
            for group_id in expired:
                target, _ = pending.pop(group_id)
                await report(
                    f"Warning: group {group_id} did not report {target} "
                    f"within {args.ack_timeout:g} s.",
                )

    async def send_all_red_on_shutdown() -> None:
        print("Stopping: sending red command to every configured group.")
        sent_at_by_group: dict[int, float] = {}
        for group_id in sorted(groups):
            subject = f"{CONTROL_PREFIX}.{controller_id}.{group_id}"
            command = {
                "id": subject,
                "substate": "a",
                "group": group_id,
                "green": False,
            }
            try:
                sent_at_by_group[group_id] = await send_control_message(
                    subject,
                    command,
                    remember_as_latest=False,
                )
            except Exception as exc:
                await report(
                    f"Warning: could not send shutdown red command to "
                    f"group {group_id}: {exc}",
                )

        if not sent_at_by_group:
            return

        def all_groups_confirmed_red() -> bool:
            return all(
                group_id in latest_status
                and latest_status[group_id]["color"] == "red"
                and latest_status[group_id]["received_at"] >= sent_at
                for group_id, sent_at in sent_at_by_group.items()
            )

        deadline = time.monotonic() + args.shutdown_timeout
        while not all_groups_confirmed_red():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            shutdown_status_event.clear()
            if all_groups_confirmed_red():
                break
            try:
                await asyncio.wait_for(
                    shutdown_status_event.wait(),
                    timeout=remaining,
                )
            except TimeoutError:
                break

        unconfirmed = [
            group_id
            for group_id, sent_at in sent_at_by_group.items()
            if not (
                group_id in latest_status
                and latest_status[group_id]["color"] == "red"
                and latest_status[group_id]["received_at"] >= sent_at
            )
        ]
        if unconfirmed:
            await report(
                "Warning: red status was not confirmed before shutdown for "
                f"groups {', '.join(map(str, unconfirmed))}.",
            )
        else:
            print("All configured groups confirmed red.")

    monitor_task = asyncio.create_task(monitor_acknowledgements())
    print(
        f"Connected to {nats_url}; listening on {STATUS_PREFIX}.{controller_id}.*.",
    )
    print(
        f"Configured groups: {', '.join(str(group) for group in sorted(groups))}.",
    )
    print("Stop Clockwork before using this utility; it also publishes group.control.")
    print("Enter a group number and press Enter; enter a for all-red or q to quit.")

    try:
        while True:
            print("Group> ", end="", flush=True)
            line = await asyncio.to_thread(sys.stdin.readline)
            if line == "":
                break
            selection = line.strip()
            if selection.lower() in {"q", "quit", "exit"}:
                break
            if selection.lower() == "a":
                print("Sending red command to every configured group.")
                for red_group_id in sorted(groups):
                    red_subject = (
                        f"{CONTROL_PREFIX}.{controller_id}.{red_group_id}"
                    )
                    red_command = {
                        "id": red_subject,
                        "substate": "a",
                        "group": red_group_id,
                        "green": False,
                    }
                    pending[red_group_id] = ("red", time.monotonic())
                    try:
                        await send_control_message(red_subject, red_command)
                    except Exception:
                        pending.pop(red_group_id, None)
                        raise
                print(
                    f"Sent red commands to {len(groups)} groups; "
                    "waiting for status confirmations."
                )
                continue
            if selection.lower() in {"h", "help", "?"}:
                print(
                    "Enter a group number (1–21), a for all-red, or q to quit."
                )
                continue
            try:
                group_id = int(selection)
            except ValueError:
                print("Enter a group number, then press Enter.")
                continue
            if group_id not in groups:
                print(
                    f"Group {group_id} is not configured for controller {controller_id}."
                )
                continue
            if group_id in pending:
                print(f"Group {group_id} is still waiting for its previous command.")
                continue

            status = latest_status.get(group_id)
            if status is None:
                print(f"No status received yet for group {group_id}; no command sent.")
                continue
            status_age = time.monotonic() - status["received_at"]
            if status_age > args.status_timeout:
                print(
                    f"Latest status for group {group_id} is stale "
                    f"({status_age:.1f} s old); no command sent.",
                )
                continue
            if status["color"] not in {"green", "red"}:
                print(
                    f"Group {group_id} is {status['color']} "
                    f"(substate {status['substate']!r}); no command sent.",
                )
                continue

            if status["color"] == "green":
                target_color = "red"
                command_substate = "a"
            else:
                target_color = "green"
                command_substate = "1"

            subject = f"{CONTROL_PREFIX}.{controller_id}.{group_id}"
            command = {
                "id": subject,
                "tstamp": datetime.now(UTC).isoformat(timespec="milliseconds"),
                "substate": command_substate,
                "group": group_id,
                "green": target_color == "green",
            }
            pending[group_id] = (target_color, time.monotonic())
            try:
                await send_control_message(subject, command)
            except Exception:
                pending.pop(group_id, None)
                raise
            print(
                f"Sent {target_color} command to group {group_id}; "
                f"waiting for group.status confirmation."
            )
    finally:
        monitor_task.cancel()
        await asyncio.gather(monitor_task, return_exceptions=True)
        try:
            await send_all_red_on_shutdown()
        finally:
            await nc.drain()


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("\nStopped.")
    except (OSError, ValueError, yaml.YAMLError, NoServersError) as exc:
        raise SystemExit(f"Error: {exc}") from exc
