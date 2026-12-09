"""Monitor group control commands and reported signal-group states over NATS.

Run from the repository root, for example:
    python tools/oc_monitor.py --controller-id 266 --params-file models/JS_266_DEMO/contr/JS1_266_DEMO_042026E3_logical_groups_test.yaml

When a parameter file is supplied, the monitor reads the signal-group order,
intergreen matrix, and min_amber_red values. The matrix row is the commanded
group and the column is a potentially blocking group.
"""

import argparse
import asyncio
import json
import math
import time
from dataclasses import dataclass, field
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
GREEN_START_SUBSTATES = {"0", "1"}
TRANSITION_SUBSTATES = {"<", "N", "Y", "y", "u"}
AMBER_SUBSTATES = {"<", "N", "Y", "y"}
BLOCKING_SUBSTATES = {"g", "0", "1", "4", "5", "<"}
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
    warned: bool = False
    intergreen_blockers: dict[int, float] = field(default_factory=dict)


@dataclass
class ControllerParameters:
    group_ids: list[int]
    intergreens: dict[int, dict[int, float]]
    min_amber_red: dict[int, float]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Monitor NATS group.control commands and group.status reports.",
    )
    parser.add_argument("--controller-id", default="266")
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
        help="Seconds before an unfulfilled command is reported as delayed",
    )
    parser.add_argument(
        "--conf-time",
        action="store_true",
        help="At green start, report the closest observed conflict-group clearance time",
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
    options, owner = _find_parameter_block(data, controller_id)
    raw_ids = options["group_list"]
    group_ids = [parse_group_id(group_id) for group_id in raw_ids]
    matrix = options["intergreens"]
    if len(matrix) != len(group_ids) or any(
        not isinstance(row, list) or len(row) != len(group_ids) for row in matrix
    ):
        raise ValueError("Intergreen matrix dimensions must match group_list")

    intergreens: dict[int, dict[int, float]] = {}
    for row_index, target_id in enumerate(group_ids):
        intergreens[target_id] = {}
        for col_index, blocker_id in enumerate(group_ids):
            delay = float(matrix[row_index][col_index])
            if not math.isfinite(delay) or delay < 0:
                raise ValueError("Intergreen matrix values must be finite and non-negative")
            if delay > 0:
                intergreens[target_id][blocker_id] = delay

    signal_groups = options.get("signal_groups", {})
    if not isinstance(signal_groups, dict):
        signal_groups = {}
    min_amber_red: dict[int, float] = {}
    for group_name, group_options in signal_groups.items():
        try:
            group_id = parse_group_id(group_name)
            value = float(group_options.get("min_amber_red", 1.0))
        except (AttributeError, TypeError, ValueError):
            continue
        if math.isfinite(value) and value >= 0:
            min_amber_red[group_id] = value

    # Some flat parameter files place signal_groups beside controller.
    if not min_amber_red and isinstance(owner, dict):
        controller_block = owner.get("controller", owner)
        raw_groups = controller_block.get("signal_groups", {})
        if isinstance(raw_groups, dict):
            for group_name, group_options in raw_groups.items():
                try:
                    group_id = parse_group_id(group_name)
                    value = float(group_options.get("min_amber_red", 1.0))
                except (AttributeError, TypeError, ValueError):
                    continue
                if math.isfinite(value) and value >= 0:
                    min_amber_red[group_id] = value

    return ControllerParameters(group_ids, intergreens, min_amber_red)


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
    if isinstance(raw_green, bool):
        green: bool | None = raw_green
    elif substate in {"0", "1", "3", "4", "5", "7", "8"}:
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


def active_intergreen_blockers(
    target_group: int,
    statuses: dict[int, GroupStatus],
    params: ControllerParameters | None,
) -> dict[int, float]:
    if params is None:
        return {}
    possible: dict[int, float] = {}
    for blocker_id, delay in params.intergreens.get(target_group, {}).items():
        state = statuses.get(blocker_id)
        if state is None:
            continue
        if state.green is True or state.substate in BLOCKING_SUBSTATES:
            possible[blocker_id] = delay
    return possible


def intergreen_explanation(
    target_group: int,
    blockers: dict[int, float],
    statuses: dict[int, GroupStatus],
    params: ControllerParameters | None,
    now: float,
    amber_started_at: dict[int, float],
) -> str:
    if params is None:
        return "intergreen cause not checked (no parameter file loaded)"
    if not blockers:
        return "no active intergreen blocker identified from current statuses"

    amber_red = params.min_amber_red.get(target_group, 1.0)
    details = []
    for blocker_id, matrix_time in sorted(blockers.items()):
        blocker_status = statuses.get(blocker_id)
        required_after_amber = max(0.0, matrix_time - amber_red)
        detail = f"group {blocker_id:>2}: matrix {matrix_time:g}s"
        if blocker_status and blocker_id in amber_started_at:
            elapsed_amber = max(0.0, now - amber_started_at[blocker_id])
            remaining = max(0.0, required_after_amber - elapsed_amber)
            detail += f", about {remaining:.1f}s intergreen remaining after amber"
        details.append(detail)
    return "possible intergreen wait: " + "; ".join(details)


def closest_conflict_clearance(
    target_group: int,
    green_started_at: float,
    green_ended_at: dict[int, float],
    params: ControllerParameters | None,
) -> tuple[int, float, float] | None:
    """Return blocker, elapsed-after-intergreen, and matrix intergreen seconds."""
    if params is None:
        return None
    candidates = []
    for blocker_id, intergreen in params.intergreens.get(target_group, {}).items():
        ended_at = green_ended_at.get(blocker_id)
        if ended_at is None:
            continue
        difference = green_started_at - (ended_at + intergreen)
        candidates.append((difference, blocker_id, intergreen))
    if not candidates:
        return None
    difference, blocker_id, intergreen = min(candidates)
    return blocker_id, difference, intergreen


async def run() -> None:
    args = parse_args()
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
    amber_started_at: dict[int, float] = {}
    green_ended_at: dict[int, float] = {}
    pending: dict[int, PendingCommand] = {}
    last_command_target: dict[int, bool] = {}
    observed_controller_ids: set[str] = set()
    matched_messages = 0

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
        if args.raw_messages:
            print(f"RX RAW {msg.subject}: {msg.data.decode('utf-8', errors='replace')}", flush=True)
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
        blockers = active_intergreen_blockers(group_id, statuses, params) if target else {}
        pending[group_id] = PendingCommand(target, now, intergreen_blockers=blockers)

    async def status_handler(msg: Any) -> None:
        nonlocal matched_messages
        matched_messages += 1
        if args.raw_messages:
            print(f"RX RAW {msg.subject}: {msg.data.decode('utf-8', errors='replace')}", flush=True)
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
        started_green = (
            previous is not None
            and substate in GREEN_START_SUBSTATES
            and previous.substate not in GREEN_START_SUBSTATES
        )
        started_amber = (
            previous is not None
            and substate in AMBER_SUBSTATES
            and previous.substate not in AMBER_SUBSTATES
        )
        if started_green or started_amber:
            target = started_green
            show_event = started_green or args.show_red
            conf_suffix = ""
            if started_green and args.conf_time:
                closest = closest_conflict_clearance(
                    group_id,
                    now,
                    green_ended_at,
                    params,
                )
                if closest is None:
                    conf_suffix = "; conf-time unavailable (no observed conflict green end)"
                else:
                    blocker_id, difference, intergreen = closest
                    conf_suffix = (
                        f"; conf group {blocker_id:>2} diff {difference:.2f} sec, "
                        f"intergreen {intergreen:.2f} sec"
                    )
            if show_event and pending_command is not None and pending_command.desired_green == target:
                delay = now - pending_command.started_at
                if (
                    delay >= args.delay_threshold and not pending_command.warned
                ) or (started_green and args.conf_time):
                    action = "GO_GREEN" if target else "GO_RED"
                    intergreen = " INT" if started_green and previous.substate == "G" else ""
                    print(
                        f"{action_group_label(action, group_id)} delay {delay:.2f} sec"
                        f"{intergreen}{conf_suffix}.",
                        flush=True,
                    )
            elif show_event:
                action = "GO_GREEN" if target else "GO_RED"
                print(
                    f"{action_group_label(action, group_id)} "
                    f"(no matching command){conf_suffix}.",
                    flush=True,
                )

        if substate in AMBER_SUBSTATES and not state_unchanged:
            amber_started_at[group_id] = now
        if started_amber:
            green_ended_at[group_id] = now

        for target_group, pending_command in pending.items():
            matrix_delay = (
                params.intergreens.get(target_group, {}).get(group_id)
                if params
                else None
            )
            if (
                pending_command.desired_green
                and matrix_delay is not None
                and (green is True or substate in BLOCKING_SUBSTATES)
            ):
                pending_command.intergreen_blockers[group_id] = matrix_delay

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
    monitor_started_at = time.monotonic()
    print(
        f"Monitoring controller {args.controller_id}; delay threshold "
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
            for group_id, command in list(pending.items()):
                delay = now - command.started_at
                if delay >= args.delay_threshold and not command.warned:
                    action = "GO_GREEN" if command.desired_green else "GO_RED"
                    if command.desired_green:
                        current = statuses.get(group_id)
                        actual = (
                            f"substate {current.substate!r} ({current.color})"
                            if current
                            else "no status received yet"
                        )
                        explanation = intergreen_explanation(
                            group_id,
                            command.intergreen_blockers,
                            statuses,
                            params,
                            now,
                            amber_started_at,
                        )
                        print(
                            f"{action_group_label(action, group_id)} delay {delay:.2f} sec "
                            f"(pending; current {actual}; {explanation}).",
                            flush=True,
                        )
                    elif args.show_red:
                        print(
                            f"{action_group_label(action, group_id)} delay {delay:.2f} sec.",
                            flush=True,
                        )
                    command.warned = True
    finally:
        await nc.drain()


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, KeyError, yaml.YAMLError, NoServersError) as exc:
        raise SystemExit(f"Error: {exc}") from exc
