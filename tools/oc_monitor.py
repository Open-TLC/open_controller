"""Monitor group control commands and reported signal-group states over NATS.

Run from the repository root, for example:
    python tools/oc_monitor.py --controller-id 266 --params-file models/JS_266_DEMO/contr/JS1_266_DEMO_042026E3_logical_groups_test.yaml

When a parameter file is supplied, the monitor reads the signal-group order
and intergreen matrix. Matrix rows are ending groups and columns are starting
groups.
"""

import argparse
import asyncio
import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import nats
import yaml
from jsmin import jsmin
from nats.errors import NoServersError


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PARAMS_FILE = (
    PROJECT_ROOT
    / "models"
    / "JS_266_DEMO"
    / "contr"
    / "JS1_266_DEMO_042026E3_logical_groups_test.yaml"
)
CONTROL_PREFIX = "group.control"
STATUS_PREFIX = "group.status"
INTERGREEN_SUBSTATE = "g"
TRANSITION_SUBSTATES = {"<", "N", "Y", "y", "u", "9"}
AMBER_SUBSTATES = {"<", "N", "Y", "y"}
POLL_INTERVAL = 0.1


@dataclass
class GroupStatus:
    green: bool | None
    color: str
    substate: str
    received_at: float


@dataclass
class PendingCommand:
    desired_green: bool
    started_at: float
    intergreen_started_at: float | None = None
    first_green_state: str | None = None
    first_green_state_at: float | None = None


@dataclass
class ControllerParameters:
    group_ids: list[int]
    # Intergreen seconds, indexed as ending group -> starting group.
    intergreens: dict[int, dict[int, float]]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Monitor NATS group.control commands and group.status reports.",
    )
    parser.add_argument("--controller-id", default="266")
    parser.add_argument(
        "--filter",
        type=int,
        metavar="GROUP",
        help="Print events only for this signal group number",
    )
    parser.add_argument(
        "--all-controllers",
        action="store_true",
        help="Subscribe across controller IDs (default subscribes only to --controller-id)",
    )
    parser.add_argument(
        "--params-file",
        type=Path,
        default=DEFAULT_PARAMS_FILE,
        help=f"Open Controller YAML/JSON parameter file (default: {DEFAULT_PARAMS_FILE})",
    )
    parser.add_argument("--nats-server", help="NATS host or nats:// URL override")
    parser.add_argument("--nats-port", type=int, help="NATS port override")
    parser.add_argument(
        "--raw-messages",
        action="store_true",
        help="Print every received NATS message (diagnostic output)",
    )
    parser.add_argument(
        "--show-red",
        action="store_true",
        help="Also print transitions to red/amber and their command delays",
    )
    parser.add_argument(
        "--delay-threshold",
        type=float,
        default=1.0,
        help="Minimum GO_RED command-to-status delay in seconds for printing",
    )
    parser.add_argument(
        "--conf-time",
        action="store_true",
        help="At green start, compare observed time with the latest configured conflict clearance time",
    )
    return parser.parse_args()


def load_parameter_data(path: Path) -> dict[str, Any]:
    with path.resolve().open(encoding="utf-8") as config_file:
        content = config_file.read()
    if path.suffix.lower() in {".yaml", ".yml"}:
        data = yaml.safe_load(content)
    else:
        try:
            data = json.loads(content)
        except json.JSONDecodeError:
            # Some Open Controller JSON parameter files contain JavaScript comments.
            data = json.loads(jsmin(content))
    if not isinstance(data, dict):
        raise ValueError(f"Parameter file {path} must contain a top-level object")
    return data


def _is_parameter_block(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and isinstance(value.get("group_list"), list)
        and isinstance(value.get("intergreens"), list)
    )


def parse_group_id(value: Any) -> int:
    text = str(value).strip()
    if text.lower().startswith("group"):
        text = text[5:]
    return int(text)


def action_group_label(action: str, group_id: int) -> str:
    return f"{action:<8} group {group_id:>2}"


def _find_parameter_block(
    data: dict[str, Any],
    controller_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return controller options and the owning controller/config object."""
    clockwork = data.get("clockwork")
    entries = clockwork.get("controllers", []) if isinstance(clockwork, dict) else []
    matching: list[tuple[dict[str, Any], dict[str, Any]]] = []
    if isinstance(entries, list):
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            options = entry.get("options", entry)
            if str(entry.get("id", "")) == controller_id and _is_parameter_block(options):
                matching.append((options, entry))
        if matching:
            return matching[0]

    direct = data.get("controller")
    if isinstance(direct, dict) and _is_parameter_block(direct):
        name = direct.get("id", direct.get("name", ""))
        if not name or str(name) == controller_id:
            return direct, data

    candidates: list[dict[str, Any]] = []

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            if _is_parameter_block(node):
                candidates.append(node)
            for child in node.values():
                visit(child)
        elif isinstance(node, list):
            for child in node:
                visit(child)

    visit(data)
    candidates = [
        candidate
        for candidate in candidates
        if str(candidate.get("id", candidate.get("name", controller_id))) == controller_id
    ]
    if len(candidates) == 1:
        return candidates[0], data
    if len(candidates) > 1:
        raise ValueError(f"Multiple parameter blocks found for controller {controller_id}")
    raise ValueError(
        f"No group_list/intergreens parameter block found for controller {controller_id}",
    )


def load_controller_parameters(path: Path, controller_id: str) -> ControllerParameters:
    data = load_parameter_data(path)
    options, _ = _find_parameter_block(data, controller_id)
    raw_ids = options["group_list"]
    group_ids = [parse_group_id(group_id) for group_id in raw_ids]
    matrix = options["intergreens"]
    if len(matrix) != len(group_ids) or any(
        not isinstance(row, list) or len(row) != len(group_ids) for row in matrix
    ):
        raise ValueError("Intergreen matrix dimensions must match group_list")

    intergreens: dict[int, dict[int, float]] = {}
    for row_index, ending_id in enumerate(group_ids):
        intergreens[ending_id] = {}
        for col_index, starting_id in enumerate(group_ids):
            delay = float(matrix[row_index][col_index])
            if not math.isfinite(delay) or delay < 0:
                raise ValueError("Intergreen matrix values must be finite and non-negative")
            if delay > 0:
                intergreens[ending_id][starting_id] = delay

    signal_groups = options.get("signal_groups", {})
    if not isinstance(signal_groups, dict):
        signal_groups = {}
    return ControllerParameters(group_ids, intergreens)


def config_nats_endpoint(data: dict[str, Any]) -> tuple[str, int]:
    conf = data.get("nats", {})
    if not isinstance(conf, dict):
        return "localhost", 4222
    server = str(conf.get("url") or conf.get("server") or conf.get("ip") or "localhost")
    port = int(conf.get("port") or 4222)
    return server, port


def make_nats_url(server: str, port: int) -> str:
    server = server.strip()
    if "://" in server:
        parsed = urlsplit(server)
        if parsed.scheme == "nats" and parsed.port is None:
            return f"{server.rstrip('/')}:{port}"
        return server
    if server.rsplit(":", maxsplit=1)[-1].isdigit():
        return f"nats://{server}"
    return f"nats://{server}:{port}"


def classify_status(data: dict[str, Any]) -> tuple[bool | None, str, str]:
    substate = str(data.get("substate", "")).strip()
    raw_green = data.get("green")
    # These states mark the end of full green. State 9 is pedestrian flashing
    # green; like vehicle amber, it is included in the green-to-green IG.
    if substate in TRANSITION_SUBSTATES or substate.lower() in {"0", "a", "b", "f", "g"}:
        green: bool | None = False
    elif isinstance(raw_green, bool):
        green: bool | None = raw_green
    elif substate in {"1", "3", "4", "5", "7", "8"}:
        green = True
    elif substate:
        green = False
    else:
        green = None

    if substate in TRANSITION_SUBSTATES:
        return green, "transition", substate
    if green is True:
        return green, "green", substate
    if substate.lower() in {"a", "b", "f", "g"} or (substate.isalpha() and raw_green is False):
        return green, "red", substate
    if green is False:
        return green, "red", substate
    return green, "unknown", substate


def command_target(data: dict[str, Any]) -> bool | None:
    value = data.get("green")
    if isinstance(value, bool):
        return value
    substate = str(data.get("substate", "")).strip().lower()
    if substate in {"1", "g", "green"}:
        return True
    if substate in {"a", "r", "red"}:
        return False
    return None


def status_matches(status: GroupStatus | None, target_green: bool) -> bool:
    if status is None:
        return False
    if target_green:
        return status.green is True
    return status.substate in AMBER_SUBSTATES


def conflict_clearance_at_green_start(
    target_group: int,
    green_started_at: float,
    green_ended_at: dict[int, float],
    params: ControllerParameters | None,
) -> tuple[float, int, float] | None:
    """Return actual minus the latest green-to-green conflict clearance time."""
    if params is None:
        return None
    candidates: list[tuple[float, int, float]] = []
    for blocker_id in params.group_ids:
        intergreen = params.intergreens.get(blocker_id, {}).get(target_group)
        if intergreen is None:
            continue
        ended_at = green_ended_at.get(blocker_id)
        if ended_at is None:
            continue
        candidates.append((ended_at + intergreen, blocker_id, intergreen))
    if not candidates:
        return None
    earliest_green_at, blocker_id, intergreen = max(candidates)
    return green_started_at - earliest_green_at, blocker_id, intergreen


async def run() -> None:
    args = parse_args()
    monitor_started_at = time.monotonic()
    if args.delay_threshold < 0:
        raise ValueError("delay threshold must be zero or greater")

    params = (
        load_controller_parameters(args.params_file, str(args.controller_id))
        if args.params_file
        else None
    )
    if args.params_file:
        param_data = load_parameter_data(args.params_file)
        configured_server, configured_port = config_nats_endpoint(param_data)
    else:
        configured_server, configured_port = "localhost", 4222
    nats_url = make_nats_url(
        args.nats_server or configured_server,
        args.nats_port or configured_port,
    )
    controller_subject = "*" if args.all_controllers else str(args.controller_id)
    print(
        f"Connecting to {nats_url}; monitoring "
        f"{CONTROL_PREFIX}.{controller_subject}.* and "
        f"{STATUS_PREFIX}.{controller_subject}.*.",
        flush=True,
    )
    async def nats_error(error: Exception) -> None:
        print(f"NATS client error: {error!r}", flush=True)

    async def nats_disconnected() -> None:
        print("NATS disconnected; waiting for reconnect.", flush=True)

    async def nats_reconnected() -> None:
        print(f"NATS reconnected to {nats_url}.", flush=True)

    async def nats_closed() -> None:
        print("NATS connection closed.", flush=True)

    nc = await nats.connect(
        nats_url,
        error_cb=nats_error,
        disconnected_cb=nats_disconnected,
        reconnected_cb=nats_reconnected,
        closed_cb=nats_closed,
    )
    print(f"Connected to {nats_url}; subscribing to command and status subjects.", flush=True)
    statuses: dict[int, GroupStatus] = {}
    green_ended_at: dict[int, float] = {}
    pending: dict[int, PendingCommand] = {}
    last_command_target: dict[int, bool] = {}
    observed_controller_ids: set[str] = set()
    matched_messages = 0

    def time_prefix(event_at: float) -> str:
        return f"{event_at - monitor_started_at:.1f}s "

    def should_print_group(group_id: int) -> bool:
        return args.filter is None or group_id == args.filter

    def report_controller_mismatch(kind: str, message_controller_id: str) -> None:
        if message_controller_id != str(args.controller_id) and message_controller_id not in observed_controller_ids:
            observed_controller_ids.add(message_controller_id)
            print(
                f"Received {kind} messages for controller {message_controller_id}; "
                f"monitor is filtering for {args.controller_id}.",
                flush=True,
            )

    async def control_handler(msg: Any) -> None:
        nonlocal matched_messages
        matched_messages += 1
        try:
            data = json.loads(msg.data.decode("utf-8"))
            subject_prefix = f"{CONTROL_PREFIX}."
            if not msg.subject.startswith(subject_prefix):
                return
            subject_parts = msg.subject[len(subject_prefix) :].split(".")
            if len(subject_parts) != 2:
                return
            message_controller_id, message_group_id = subject_parts
            report_controller_mismatch("control", message_controller_id)
            if message_controller_id != str(args.controller_id):
                return
            group_id = parse_group_id(message_group_id)
            if args.raw_messages and should_print_group(group_id):
                print(f"RX RAW {msg.subject}: {msg.data.decode('utf-8', errors='replace')}", flush=True)
            target = command_target(data)
            if target is None:
                print(f"Ignoring command with unknown target on {msg.subject}.")
                return
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
            print(f"Ignoring malformed control message on {msg.subject}.")
            return

        now = time.monotonic()
        if (
            last_command_target.get(group_id) == target
            and group_id not in pending
            and status_matches(statuses.get(group_id), target)
        ):
            return
        last_command_target[group_id] = target
        current = statuses.get(group_id)
        if status_matches(current, target):
            pending.pop(group_id, None)
            return

        existing = pending.get(group_id)
        if existing and existing.desired_green == target:
            # Repeated heartbeat/control messages do not reset the delay clock.
            return
        pending_command = PendingCommand(target, now)
        if (
            target
            and current is not None
            and current.substate.lower() == INTERGREEN_SUBSTATE
        ):
            pending_command.intergreen_started_at = current.received_at
        if target and current is not None and current.substate == "0":
            # The status may have reached state 0 just before its control
            # message was delivered; then the command-to-state-0 delay is 0.
            pending_command.first_green_state = "0"
            pending_command.first_green_state_at = now
        pending[group_id] = pending_command

    async def status_handler(msg: Any) -> None:
        nonlocal matched_messages
        matched_messages += 1
        try:
            data = json.loads(msg.data.decode("utf-8"))
            # The NATS subject is authoritative; some publishers reuse or omit
            # the payload ID while publishing a valid group.status subject.
            subject_prefix = f"{STATUS_PREFIX}."
            if not msg.subject.startswith(subject_prefix):
                return
            subject_parts = msg.subject[len(subject_prefix) :].split(".")
            if len(subject_parts) != 2:
                return
            message_controller_id, message_group_id = subject_parts
            report_controller_mismatch("status", message_controller_id)
            if message_controller_id != str(args.controller_id):
                return
            group_id = parse_group_id(message_group_id)
            if args.raw_messages and should_print_group(group_id):
                print(f"RX RAW {msg.subject}: {msg.data.decode('utf-8', errors='replace')}", flush=True)
            green, color, substate = classify_status(data)
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
            print(f"Ignoring malformed status message on {msg.subject}.")
            return

        now = time.monotonic()
        previous = statuses.get(group_id)
        state_unchanged = previous and (previous.color, previous.substate) == (
            color,
            substate,
        )
        state_since = previous.received_at if state_unchanged else now
        current = GroupStatus(green, color, substate, state_since)
        statuses[group_id] = current
        pending_command = pending.get(group_id)
        # The controller reports `g` while waiting for conflicts to clear,
        # `0` during amber-red, and `1` when green actually starts. Use the
        # published green flag for the start edge; state `0` is not green.
        started_green = (
            previous is not None and current.green is True and previous.green is not True
        )
        ended_green = (
            previous is not None and previous.green is True and current.green is not True
        )
        entered_intergreen = (
            previous is not None
            and substate.lower() == INTERGREEN_SUBSTATE
            and previous.substate.lower() != INTERGREEN_SUBSTATE
        )
        started_amber = (
            previous is not None
            and substate in AMBER_SUBSTATES
            and previous.substate not in AMBER_SUBSTATES
        )
        if entered_intergreen and pending_command and pending_command.desired_green:
            pending_command.intergreen_started_at = now

        started_green_stage = (
            previous is not None
            and substate in {"0", "1"}
            and previous.substate != substate
        )
        if started_green_stage and pending_command and pending_command.desired_green:
            if pending_command.first_green_state is None:
                pending_command.first_green_state = substate
                pending_command.first_green_state_at = now

        if started_green and pending_command and pending_command.desired_green:
            first_state_at = pending_command.first_green_state_at or now
            first_state = pending_command.first_green_state or substate
            delay = first_state_at - pending_command.started_at
            intergreen_duration = (
                now - pending_command.intergreen_started_at
                if pending_command.intergreen_started_at is not None
                else None
            )
            intergreen_text = (
                f"{intergreen_duration:.2f}s"
                if intergreen_duration is not None
                else "n/a"
            )
            if args.conf_time:
                clearance = conflict_clearance_at_green_start(
                    group_id,
                    now,
                    green_ended_at,
                    params,
                )
                if clearance is None:
                    ig_delta = "n/a"
                    limiting_group = "--"
                    intergreen_time = "n/a"
                    ig_note = "no_observed_conflict_end"
                else:
                    delta, blocker_id, configured_ig = clearance
                    ig_delta = f"{delta:+.2f}s"
                    limiting_group = str(blocker_id)
                    intergreen_time = f"{configured_ig:.2f}s"
                    ig_note = "ok"
            else:
                ig_delta = "n/a"
                limiting_group = "--"
                intergreen_time = "n/a"
                ig_note = "disabled"

            if should_print_group(group_id):
                print(
                    f"{time_prefix(now):>7}"
                    f"{action_group_label('GO_GREEN', group_id)} "
                    f"delay {delay:5.2f}s first_state={first_state} "
                    f"intergreen={intergreen_text:>6} "
                    f"IG_delta={ig_delta:>7} limiting_group={limiting_group:>2} "
                    f"IG={intergreen_time:>5} note={ig_note}.",
                    flush=True,
                )
        elif started_amber and args.show_red and pending_command and not pending_command.desired_green:
            delay = now - pending_command.started_at
            if should_print_group(group_id) and delay >= args.delay_threshold:
                print(
                    f"{time_prefix(now)}{action_group_label('GO_RED', group_id)} "
                    f"delay {delay:.2f} sec.",
                    flush=True,
                )

        if ended_green:
            green_ended_at[group_id] = now

        command = pending.get(group_id)
        if command and status_matches(current, command.desired_green):
            del pending[group_id]

    control_subscription = await nc.subscribe(
        f"{CONTROL_PREFIX}.{controller_subject}.*", cb=control_handler
    )
    status_subscription = await nc.subscribe(
        f"{STATUS_PREFIX}.{controller_subject}.*", cb=status_handler
    )
    await nc.flush()
    print(
        f"Subscriptions active: {control_subscription.subject} "
        f"and {status_subscription.subject}.",
        flush=True,
    )
    matrix_note = (
        f"intergreen matrix loaded for {len(params.group_ids)} groups"
        if params
        else "intergreen analysis unavailable; pass --params-file to enable it"
    )
    print(
        f"Monitoring controller {args.controller_id}; GO_RED delay threshold "
        f"{args.delay_threshold:g}s; {matrix_note}.",
        flush=True,
    )
    print("Waiting for control and status messages.", flush=True)

    try:
        no_traffic_reported = False
        while True:
            await asyncio.sleep(POLL_INTERVAL)
            now = time.monotonic()
            if now - monitor_started_at >= 5.0 and matched_messages == 0 and not no_traffic_reported:
                print(
                    "No group.control or group.status messages received in 5s. "
                    "NATS Core does not replay earlier messages; wait for a new state "
                    "change or check that a publisher is active.",
                    flush=True,
                )
                no_traffic_reported = True
    finally:
        await nc.drain()


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, KeyError, yaml.YAMLError, NoServersError) as exc:
        raise SystemExit(f"Error: {exc}") from exc
