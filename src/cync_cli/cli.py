"""Human-friendly command line interface for local Cync BLE control."""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

from . import __version__, auth, backend, config, controls, outbox, style
from .colors import NAMED_COLORS, format_rgb, parse_percent, parse_rgb
from . import scenes as scene_store


class CLIError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


_ROOT_HELP = """\
cync: control your Cync lights from the terminal

Say what you want, in any order
  cync red                 a color by name, or '#33AAFF'
  cync 40                  brightness 0-100; 0 is off
  cync 40 red              both at once
  cync warm 40             warm, neutral, or cool white
  cync +10                 a bit brighter; -10 is dimmer
  cync on                  also: off, toggle

Add a time to fade
  cync red 40 5s           fade to 40% red over 5 seconds
  cync off 10m             fade out over 10 minutes (the maximum)
  cync fade on 1m          fade back to the previous brightness
  cync stop                stop fading and drop waiting commands

Save a look
  cync save evening        save how the light looks now
  cync scene evening       bring it back
  cync scenes              list saved looks

Your lights
  cync status              what the light reports right now
  cync lights              list your lights
  cync use 2               choose a light by number or name
  cync login               import lights from your Cync account

Options
  --wait                   wait until the light confirms the change
  --device NAME            use another light for this command only
  --json                   structured output for scripts

More commands
  Exact control            brightness, color, rgb, white, set, fade
  Look closer              info, scan, watch, devices, auth
  Fix problems             doctor, test, disconnect, shutdown

Commands return right away and finish in order. If one fails, the next says so.
See every color with `cync help colors`, or any command with `cync help fade`.
"""


class CLIArgumentParser(argparse.ArgumentParser):
    """Emit machine-readable parse errors when a caller requested JSON."""

    _json_requested_global = False

    def parse_args(self, args=None, namespace=None):
        values = list(sys.argv[1:] if args is None else args)
        self._json_requested = "--json" in values
        CLIArgumentParser._json_requested_global = self._json_requested
        return super().parse_args(_normalize_help(values), namespace)

    def error(self, message):
        if getattr(self, "_json_requested", False) or CLIArgumentParser._json_requested_global:
            command = self.prog.removeprefix("cync ")
            print(json.dumps({"schema_version": 1, "ok": False, "command": command,
                              "error": {"code": "invalid_input", "message": message}}, sort_keys=True))
            self.exit(2)
        if self.prog == "cync" and "invalid choice" in message:
            token = message.split("invalid choice:", 1)[1].split("(", 1)[0].strip()
            hint = controls.suggest(token.strip("'"), [*_COMMANDS, *_ALIASES])
            self.exit(2, f"cync: unknown command or color {token}{hint}\nTry `cync red`, `cync 35`, or `cync --help`.\n")
        super().error(message)

    def format_help(self):
        if getattr(self, "_concise_root_help", False):
            return _ROOT_HELP
        return super().format_help().replace("\n  COMMAND\n", "\n")

    def print_help(self, file=None):
        _print_help(self.format_help(), sys.stdout if file is None else file)


def _print_help(text: str, stream) -> None:
    if style.enabled(stream):
        text = style.paint(text, banner=text == _ROOT_HELP)
    print(text, end="", file=stream)


def _tidy_help(parser: argparse.ArgumentParser) -> None:
    """Give every command a description and the same plain headings."""
    parser.color = False  # Python 3.14 colors argparse output itself; style.py does that here.
    parser._positionals.title, parser._optionals.title = "Arguments", "Options"
    for action in parser._actions:
        if not isinstance(action, argparse._SubParsersAction):
            continue
        action.metavar = "COMMAND"
        parser._positionals.title = "Commands"
        summaries = {choice.dest: choice.help for choice in action._choices_actions}
        for name, child in action.choices.items():
            if not child.description and (summary := summaries.get(name)):
                child.description = summary[0].upper() + summary[1:] + "."
            _tidy_help(child)


_EXAMPLES = {
    "set": """Set any mix of power, brightness, and color. The word `set` is optional.

  cync 40 red          cync on warm 40       cync +10
  cync '#33AAFF' 80    cync red 40 5s        cync 40 red --wait

Without `set`, a color turns the light on. With it, `cync set red` leaves power alone.
See `cync help colors` for the names.""",
    "fade": """Fade brightness over time, optionally with a color (which changes at the start).

  cync fade 70         to 70% over 2 seconds
  cync fade 70 8       over 8 seconds; also 30s, 5m, 1.5m (0.2 seconds to 10 minutes)
  cync fade 40 red 5s  or just: cync red 40 5s
  cync fade on 1m      back to the previous brightness
  cync fade off 10m    or just: cync off 10m
  cync fade status     check on it
  cync stop            stop it where it is

The Mac must stay awake and in Bluetooth range.""",
    "white": """Set the white tone, from 0 (warmest) to 100 (coolest).

  cync white           tone 50, turning the light on
  cync white 20        tone 20; this number is tone, not brightness
  cync white 20 80     tone 20 at 80% brightness
  cync warm 80         warm white at 80% brightness; also neutral, cool""",
}


def build_parser() -> argparse.ArgumentParser:
    parser = CLIArgumentParser(
        prog="cync",
        description="Control paired Cync Bluetooth lights locally from your Mac.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--json", action="store_true", help="print a stable JSON result")
    parser.add_argument("--device", help="device id or configured name (defaults to selected device)")
    parser.add_argument("--version", action="version", version=f"cync {__version__}")
    parser._concise_root_help = True
    sub = parser.add_subparsers(dest="command", metavar="COMMAND", parser_class=CLIArgumentParser)

    for name in ("status", "info", "on", "off", "toggle", "doctor", "disconnect", "shutdown"):
        _add_output_options(sub.add_parser(name, help={"status": "show the fresh light state", "info": "show device identity and fresh state", "on": "turn the light on", "off": "turn the light off", "toggle": "toggle the light", "doctor": "check local setup, Bluetooth, and helper availability", "disconnect": "release the active light connection for another controller", "shutdown": "stop the background Bluetooth helper"}[name]))
    p = sub.add_parser("scan", help="discover nearby Cync Bluetooth devices")
    p.add_argument("--duration", type=_duration, default=8, metavar="SECONDS")
    _add_output_options(p)
    p = sub.add_parser("brightness", help="set brightness from 0 to 100 percent")
    p.add_argument("percent")
    _add_output_options(p)
    p = sub.add_parser("color", help="set a named or hexadecimal RGB color", description="Set an RGB color without turning the light on. Run `cync help colors` for the names.")
    p.add_argument("value", help="name, #RRGGBB, or R,G,B")
    p.add_argument("brightness", nargs="?", help="optional brightness from 0 to 100")
    _add_output_options(p)
    p = sub.add_parser("rgb", help="set red, green, and blue channels")
    p.add_argument("red"); p.add_argument("green"); p.add_argument("blue")
    p.add_argument("brightness", nargs="?", help="optional brightness from 0 to 100")
    _add_output_options(p)
    p = sub.add_parser("white", description=_EXAMPLES["white"], formatter_class=argparse.RawDescriptionHelpFormatter, help="set tunable-white tone from 0 (warm) to 100 (cool)")
    p.add_argument("percent", nargs="?", metavar="TONE", help="0 (warmest) to 100 (coolest); default 50, and turns on")
    p.add_argument("brightness", nargs="?", help="optional brightness from 0 to 100")
    _add_output_options(p)
    p = sub.add_parser("set", description=_EXAMPLES["set"], formatter_class=argparse.RawDescriptionHelpFormatter, help="change multiple light settings in one command")
    p.add_argument("settings", nargs="*", metavar="SETTING",
                   help="any order: on, off, 40, +10, a color, warm, neutral, or cool")
    power = p.add_mutually_exclusive_group()
    power.add_argument("--on", dest="on", action="store_true", default=None, help="turn the light on")
    power.add_argument("--off", dest="off", action="store_true", help="turn the light off")
    p.add_argument("--brightness", metavar="LEVEL", help="0 to 100")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--color", help="name, #RRGGBB, or R,G,B")
    group.add_argument("--white", metavar="TONE", help="0 (warmest) to 100 (coolest)")
    p.add_argument("--shortcut", action="store_true", help=argparse.SUPPRESS)
    _add_output_options(p)
    p = sub.add_parser("fade", description=_EXAMPLES["fade"], formatter_class=argparse.RawDescriptionHelpFormatter, help="fade to a brightness over time")
    p.add_argument("settings", nargs="+", metavar="TARGET",
                   help="brightness 0–100, +10, on (previous brightness), or off (0), with an optional color; "
                        "then an optional TIME of 0.2–600 seconds as 60, 60s, or 1m (default: 2 seconds). "
                        "Also: status, or cancel")
    p.add_argument("--duration", dest="duration_flag", type=_fade_duration, metavar="TIME",
                   help="same duration as TIME; specify only one")
    _add_output_options(p)
    p = sub.add_parser("watch", help="print fresh state changes until interrupted")
    p.add_argument("--interval", type=_watch_interval, default=2.0, metavar="SECONDS")
    p.add_argument("--count", type=_positive_count, metavar="POLL_COUNT", help="stop after this many polls (default: run until interrupted)")
    _add_output_options(p)
    p = sub.add_parser("help", help="show help for cync commands")
    p.add_argument("help_command", nargs="*", metavar="COMMAND", help="command path to describe, such as scene save")
    _add_output_options(p)
    p = sub.add_parser("test", help="run a bounded control check and restore the starting state")
    p.add_argument("--brightness", type=parse_percent, default=23)
    _add_output_options(p)

    for name in _CONTROLS:
        _add_wait_option(sub.choices[name])

    scenes = sub.add_parser("scene", help="save and recall named light setups")
    scene_sub = scenes.add_subparsers(dest="scene_command", required=True, parser_class=CLIArgumentParser)
    _add_output_options(scene_sub.add_parser("list", help="list saved scenes"))
    p = scene_sub.add_parser("save", help="save the currently reported light state")
    p.add_argument("name")
    _add_output_options(p)
    p = scene_sub.add_parser("show", help="show a saved scene")
    p.add_argument("name")
    _add_output_options(p)
    p = scene_sub.add_parser("apply", help="apply a saved scene and verify the result")
    p.add_argument("name")
    _add_output_options(p)
    _add_wait_option(p)
    p = scene_sub.add_parser("delete", help="delete a saved scene")
    p.add_argument("name")
    _add_output_options(p)

    devices = sub.add_parser("devices", help="manage configured light profiles")
    device_sub = devices.add_subparsers(dest="devices_command", required=True, parser_class=CLIArgumentParser)
    _add_output_options(device_sub.add_parser("list", help="list paired devices"))
    p = device_sub.add_parser("select", help="choose the default device")
    p.add_argument("selector")
    _add_output_options(p)
    p = device_sub.add_parser("use", help="select a light by name or its numbered list position")
    p.add_argument("selector")
    _add_output_options(p)
    p = device_sub.add_parser("rename", help="rename a device profile")
    p.add_argument("selector"); p.add_argument("name")
    _add_output_options(p)
    p = device_sub.add_parser("remove", help="remove a device profile")
    p.add_argument("selector")
    _add_output_options(p)

    authentication = sub.add_parser("auth", help="manage cloud pairing and saved device access")
    auth_sub = authentication.add_subparsers(dest="auth_command", required=True, parser_class=CLIArgumentParser)
    for name, help_text in (("login", "sign in and import paired bulb records"), ("status", "show safe authentication capability status"), ("import-legacy", "import saved credentials from the previous app"), ("forget", "remove the selected device's saved key")):
        _add_output_options(auth_sub.add_parser(name, help=help_text))
    _tidy_help(parser)
    return parser


_COMMANDS = {"status", "info", "on", "off", "toggle", "doctor", "disconnect", "shutdown", "scan", "brightness",
             "color", "rgb", "white", "set", "fade", "watch", "test", "help", "scene", "devices", "auth"}
_CONTROLS = ("on", "off", "toggle", "brightness", "color", "rgb", "white", "set", "fade")
# These read or change the light, so they wait for commands queued before them.
_AFTER_QUEUE = {*_CONTROLS, "status", "info", "test", "watch", "scene", "scan", "disconnect", "shutdown"}
_ALIASES = {
    "lights": ["devices", "list"],
    "scenes": ["scene", "list"],
    "login": ["auth", "login"],
    "save": ["scene", "save"],
    "use": ["devices", "use"],
    "stop": ["fade", "cancel"],
}

_FADE_ACTIONS = {"status": "status", "cancel": "cancel", "stop": "cancel"}
_VALUE_OPTIONS = {"--device", "--brightness", "--color", "--white", "--duration"}


def _split_options(argv: list[str]) -> tuple[list[str], list[str]]:
    """Separate options (with their values) from bare words, so either may come first."""
    words, options = [], []
    index = 0
    while index < len(argv):
        token = argv[index]
        if token.startswith("-") and not controls.is_step(token):
            width = 2 if token in _VALUE_OPTIONS else 1
            options += argv[index:index + width]
            index += width
        else:
            words.append(token)
            index += 1
    return words, options


def _normalize_help(argv: list[str]) -> list[str]:
    """Accept COMMAND help at every parser depth without touching argument data."""
    args = list(argv)
    index = 0
    while index < len(args):
        if args[index] == "--device":
            index += 2
        elif args[index] == "--json" or args[index].startswith("--device="):
            index += 1
        else:
            break
    if index >= len(args) or args[index] == "help":
        return args
    # Walk commands, including aliases, before interpreting a bare help word.
    parser = build_parser()
    path = []
    output_options = []
    cursor = index
    while cursor < len(args):
        token = args[cursor]
        if token == "--device" and cursor + 1 < len(args):
            output_options += args[cursor:cursor + 2]
            cursor += 2
            continue
        if token == "--json" or token.startswith("--device="):
            output_options.append(token)
            cursor += 1
            continue
        if token.startswith("-"):
            option_name = token.split("=", 1)[0]
            action = parser._option_string_actions.get(option_name)
            if action is not None:
                cursor += 1
                if action.nargs != 0 and "=" not in token:
                    cursor += 1
                continue
        if token == "help":
            return args[:index] + output_options + ["help"] + path + args[cursor + 1:]
        if path == ["fade"] and token in _FADE_ACTIONS:
            path.append(_FADE_ACTIONS[token])
            cursor += 1
            continue
        action = next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)
        choices = getattr(action, "choices", {}) or {}
        names = _ALIASES.get(token, [token]) if cursor == index else [token]
        for name in names:
            if name not in choices:
                if cursor == index and args[-1] == "help" and controls.is_setting(token):
                    return args[:index] + ["help", "set"]
                return args
            parser = choices[name]
            path.append(name)
            action = next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)
            choices = getattr(action, "choices", {}) or {}
        cursor += 1
    return args


def _normalize_shortcuts(argv: list[str]) -> list[str]:
    """Expand short everyday words before argparse validates the full CLI."""
    args = list(argv)
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--device":
            index += 2
            continue
        if token.startswith("--device=") or token == "--json" or token == "-h" or token == "--help":
            index += 1
            continue
        break
    if index >= len(args):
        return args
    token = args[index]
    if token in _ALIASES:
        expanded = _ALIASES[token]
        return args[:index] + expanded + args[index + 1 :]
    if token == "scene" and index + 1 < len(args) and args[index + 1] not in {"list", "save", "show", "apply", "delete", "help", "--help", "-h"}:
        return args[:index] + ["scene", "apply"] + args[index + 1 :]
    command = token.lower()
    if command in _COMMANDS:
        words, options = _split_options(args[index + 1:])
        if command in {"on", "off"} and words:
            return args[:index] + _setting_command([command, *words], options)
        if command in {"set", "fade"}:
            return args[:index] + [command, *options, *words]
        return args[:index] + [command] + args[index + 1:]
    if controls.is_setting(token):
        return args[:index] + _setting_command(*_split_options(args[index:]))
    return args


def _setting_command(words: list[str], options: list[str]) -> list[str]:
    if any(controls.is_duration(word) for word in words):
        return ["fade", *options, *words]
    if len(words) == 1 and controls.is_number(words[0].removesuffix("%")) and not controls.is_step(words[0]):
        return ["brightness", *options, *words]
    return ["set", "--shortcut", *options, *words]


def _colors_help() -> str:
    names = [name for name in NAMED_COLORS if name not in controls.WHITE_TONES]
    whites = ["warm", "neutral", "cool"]
    rows = lambda items: "\n".join("".join(f"   {name:<13}" for name in items[i:i + 4]).rstrip() for i in range(0, len(items), 4))
    return f"""Colors
{rows(names)}

Whites
{rows(whites)}

Use them
  cync coral               just the color
  cync 40 lavender         with a brightness, in either order
  cync teal 60 5s          fade to 60% teal over 5 seconds
  cync '#33AAFF'           any hex color; keep the quotes
"""


def _help_text(topic: str | list[str] | None = None) -> str:
    """Return the root help, or the help for one named command."""
    parser = build_parser()
    if not topic:
        return parser.format_help()
    # An alias such as "lights" points at a real command; describe that one.
    topics = [topic] if isinstance(topic, str) else list(topic)
    if topics[0] == "colors":
        return _colors_help()
    if topics[0] not in _COMMANDS and controls.is_setting(topics[0]):
        topics = ["set"]
    path = _ALIASES.get(topics[0], [topics[0]]) + topics[1:]
    if len(path) == 2 and path[0] == "fade" and path[1] in {"status", "cancel"}:
        description = ("Show the latest fade operation and its verified endpoint or error."
                       if path[1] == "status" else "Stop further fade writes and leave the last applied level.")
        return f"usage: cync fade {path[1]} [--json]\n\n{description}\n"
    for name in path:
        action = next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)
        choices = getattr(action, "choices", {}) or {}
        if name not in choices:
            raise CLIError("invalid_command", f"Unknown command {' '.join(topics)!r}{controls.suggest(topics[0], [*_COMMANDS, *_ALIASES])} Run `cync help` to list the commands.")
        parser = choices[name]
    return parser.format_help()


def _add_wait_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--wait", action="store_true", help="wait until the light confirms the change")


def _add_output_options(parser: argparse.ArgumentParser) -> None:
    # SUPPRESS preserves values supplied before the subcommand.
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print a stable JSON result")
    parser.add_argument("--device", default=argparse.SUPPRESS, help="device id or configured name")


def _duration(value: str) -> int:
    try:
        result = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("duration must be from 1 to 30 seconds") from exc
    if not 1 <= result <= 30:
        raise argparse.ArgumentTypeError("duration must be from 1 to 30 seconds")
    return result


def _fade_duration(value: str) -> float:
    try:
        return controls.parse_duration(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _watch_interval(value: str) -> float:
    try:
        result = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("watch interval must be from 0.5 to 60 seconds") from exc
    if not 0.5 <= result <= 60:
        raise argparse.ArgumentTypeError("watch interval must be from 0.5 to 60 seconds")
    return result


def _positive_count(value: str) -> int:
    try:
        result = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("count must be an integer from 1 to 10000") from exc
    if not 1 <= result <= 10000:
        raise argparse.ArgumentTypeError("count must be from 1 to 10000")
    return result


def _config() -> dict[str, Any]:
    try:
        return config.load_config()
    except Exception as exc:
        raise CLIError("config_error", str(exc)) from exc


def _device(selector: str | None, *, auto_login: bool = False) -> dict[str, Any]:
    data = _config()
    if auto_login and not data.get("devices") and sys.stdin.isatty():
        try:
            auth.login()
            data = config.load_config()
        except Exception as exc:
            raise CLIError("auth_required", str(exc)) from exc
    try:
        device = config.resolve_device(data, selector) if selector else config.get_default_device(data)
    except (KeyError, ValueError, LookupError) as exc:
        raise CLIError("device_not_found", str(exc)) from exc
    if not device:
        raise CLIError("no_device", "No paired device is selected. Run `cync auth login` or `cync devices select` first.")
    return device


_DROPPED_LINK = {"DISCONNECTED", "CONNECTION_FAILED", "GATT_ERROR"}


def _request(command: str, device: dict[str, Any] | None = None, values: dict[str, Any] | None = None, *, require_verified: bool = True, timeout: float = 35) -> dict[str, Any]:
    try:
        try:
            response = backend.request(command, device=device, values=values or {}, timeout=timeout)
        except backend.BackendError as exc:
            # These carry absolute values, so repeating one after a dropped link is safe.
            if command not in {"status", "info", "set"} or exc.code not in _DROPPED_LINK:
                raise
            response = backend.request(command, device=device, values=values or {}, timeout=timeout)
    except Exception as exc:
        code = getattr(exc, "code", "request_failed")
        message = getattr(exc, "message", str(exc))
        raise CLIError(str(code), str(message)) from exc
    if not isinstance(response, dict) or response.get("schema_version") != 1:
        raise CLIError("invalid_response", "The Bluetooth helper returned an invalid response")
    if response.get("ok") is not True:
        error = response.get("error") if isinstance(response.get("error"), dict) else {}
        raise CLIError(str(error.get("code", "request_failed")), str(error.get("message", "The request failed")))
    if require_verified and response.get("verified") is not True:
        raise CLIError("unverified_state", "The helper did not confirm the light's current state")
    return response


def _home():
    return backend.data_home()


def _result(command: str, *, device: dict[str, Any] | None = None, response: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"schema_version": 1, "ok": True, "command": command}
    if device:
        result["device"] = {key: device[key] for key in ("id", "name", "mesh", "node", "mac") if key in device}
    if response:
        for key in ("verified", "state", "info", "devices", "bluetooth_state", "authorization", "accepted", "operation_id", "operation"):
            if key in response:
                result[key] = response[key]
    result.update(extra)
    return result


def _control_args(args: argparse.Namespace) -> tuple[str, dict[str, Any]]:
    command = args.command
    if command in {"on", "off", "toggle"}:
        if command == "on": return "set", {"on": True}
        if command == "off": return "set", {"on": False}
        return "set", {"toggle": True}
    if command == "brightness": return "set", {"brightness": parse_percent(args.percent, name="brightness")}
    if command == "color":
        rgb = list(_parse_cli_color(args.value))
        if args.brightness is None:
            return "set", {"rgb": rgb}
        brightness = parse_percent(args.brightness, name="brightness")
        return "set", {"rgb": rgb, "brightness": brightness}
    if command == "rgb":
        values = {"rgb": list(parse_rgb(f"{args.red},{args.green},{args.blue}"))}
        if args.brightness is not None:
            values["brightness"] = parse_percent(args.brightness, name="brightness")
        return "set", values
    if command == "white":
        if args.percent is None:
            return "set", {"white": 50, "on": True}
        values = {"white": parse_percent(args.percent, name="white")}
        if args.brightness is not None:
            values["brightness"] = parse_percent(args.brightness, name="brightness")
        return "set", values
    if command == "set":
        return "set", _set_values(args)
    if command == "fade":
        return "fade", _fade_values(args)
    raise CLIError("invalid_command", f"Unsupported command {command}")


def _set_values(args: argparse.Namespace) -> dict[str, Any]:
    values = controls.parse_settings(args.settings)
    if "duration" in values:
        raise CLIError("invalid_input", "A time needs a fade, such as `cync fade 40 red 5s`")
    flags: dict[str, Any] = {}
    if args.on: flags["on"] = True
    if args.off: flags["on"] = False
    if args.brightness is not None: flags["brightness"] = parse_percent(args.brightness, name="brightness")
    if args.color is not None: flags["rgb"] = list(_parse_cli_color(args.color))
    if args.white is not None: flags["white"] = parse_percent(args.white, name="white")
    for group in ({"on"}, {"brightness", "brightness_step"}, {"rgb", "white"}):
        if group & values.keys() and group & flags.keys():
            raise CLIError("invalid_input", "Give each setting once: as a word or as a flag, not both")
    values.update(flags)
    if not values:
        raise CLIError("invalid_input", "Choose at least one setting, such as `cync set 40 red`")
    if values.get("on") is False and len(values) > 1:
        raise CLIError("invalid_input", "Off cannot be combined with a color or brightness")
    if values.get("on") and values.get("brightness") == 0:
        raise CLIError("invalid_input", "Brightness 0 turns the light off; remove on")
    # Color shortcuts turn the light on; explicit `set` preserves power.
    if args.shortcut and values.keys() <= {"rgb", "white"}:
        values["on"] = True
    return values


def _fade_values(args: argparse.Namespace) -> dict[str, Any]:
    values = controls.parse_settings(args.settings, fade=True)
    if args.duration_flag is not None:
        if "duration" in values:
            raise CLIError("invalid_input", "Specify fade duration once: use a positional value or --duration")
        values["duration"] = args.duration_flag
    values.setdefault("duration", 2.0)
    power = values.pop("on", None)
    if power is False:
        if values.keys() != {"duration"}:
            raise CLIError("invalid_input", "Fade off cannot be combined with a color or brightness")
        values["brightness"] = 0
    elif not {"brightness", "brightness_step"} & values.keys():
        if power is None:
            raise CLIError("invalid_input", "A fade needs a brightness, on, or off, such as `cync fade 40 red 5s`")
        values["restore_brightness"] = True
    elif power and values.get("brightness") == 0:
        raise CLIError("invalid_input", "Brightness 0 turns the light off; remove on")
    return values


_DIMMEST_RELIABLE = 5  # The tested bulb ignores 1-4%. Explicit levels are still sent as asked.


def _resolve_relative(values: dict[str, Any], device: dict[str, Any]) -> dict[str, Any]:
    """Turn a toggle or step into absolute values using fresh status."""
    if not values.keys() & {"toggle", "brightness_step"}:
        return values
    values = dict(values)
    state = _request("status", device).get("state", {})
    if values.pop("toggle", False):
        return {**values, "on": not state.get("on")}
    step = values.pop("brightness_step")
    current = state.get("brightness", 0) if state.get("on") else 0
    if step < 0 and not current:
        raise CLIError("light_off", "The light is already off")
    # Stepping down dims to the lowest level bulbs reliably accept, never off or back up.
    lowest = min(current, _DIMMEST_RELIABLE) if step < 0 else 1
    values["brightness"] = max(lowest, min(100, current + step))
    return values


def _send(command: str, values: dict[str, Any], device: dict[str, Any], *, wait: bool) -> tuple[dict[str, Any], dict[str, Any]]:
    """Send one set or fade; return the response and the absolute values requested."""
    values = _resolve_relative(values, device)
    if command == "set":
        return _request("set", device, values), values
    # Native fade deadlines retain the full ramp plus connection/readback headroom. The
    # helper cap must grow with this: 700s = 600s ramp + 35s overhead + 65s slack.
    timeout = values["duration"] + 35
    if wait:
        return _request("fade", device, values, timeout=timeout), values
    values = {**values, "background": True}
    response = _request("fade", device, values, timeout=timeout, require_verified=False)
    if (response.get("accepted") is not True or response.get("verified") is not False
            or not isinstance(response.get("operation_id"), str) or not response["operation_id"]):
        raise CLIError("invalid_response", "The helper did not acknowledge starting the fade. Refresh the installed helper.")
    return response, values


def _scene_values(name: str, device: dict[str, Any]) -> dict[str, Any]:
    scene = scene_store.show_scene(name, _home())
    if scene.get("device_id") != device.get("id"):
        raise CLIError("scene_device_mismatch", f"Scene {name!r} belongs to another device profile")
    state = scene["state"]
    return {key: state[key] for key in ("on", "brightness", "rgb", "white") if key in state}


def _is_control(args: argparse.Namespace) -> bool:
    if args.command == "scene":
        return args.scene_command == "apply"
    return args.command in _CONTROLS and not _is_fade_action(args)


def _is_fade_action(args: argparse.Namespace) -> bool:
    return args.command == "fade" and args.settings[0].lower() in _FADE_ACTIONS


def _enqueue(args: argparse.Namespace, label: str) -> str:
    """Validate a control, hand it to the background worker, and describe it."""
    device = _device(args.device)
    if args.command == "scene":
        command, values = "set", _scene_values(args.name, device)
    else:
        command, values = _control_args(args)
    outbox.add({"label": label, "device": device["id"], "command": command, "values": values})
    outbox.start_worker()
    return f"{device.get('name', 'Light')} → {_describe(values)}"


def _run_job(job: outbox.Job) -> None:
    _send(job["command"], job["values"], _device(job["device"]), wait=False)


def _describe(values: dict[str, Any]) -> str:
    if values.get("toggle"):
        return "toggle"
    if values.get("on") is False or values.get("brightness") == 0:
        bits = ["off"]
    else:
        bits = []
        if "brightness" in values: bits.append(f"{values['brightness']}%")
        elif "brightness_step" in values: bits.append(f"{values['brightness_step']:+d}%")
        elif values.get("restore_brightness"): bits.append("previous brightness")
        if "rgb" in values: bits.append(_color_name(values["rgb"]))
        if "white" in values: bits.append(f"white (tone {values['white']})")
    text = " · ".join(bits) or "on"
    if "duration" not in values:
        return text
    seconds = values["duration"]
    return f"{text} over {f'{seconds / 60:g}m' if seconds >= 60 else f'{seconds:g}s'}"


def _color_name(rgb: list[int]) -> str:
    return next((name for name, color in NAMED_COLORS.items() if color == tuple(rgb)), None) or format_rgb(rgb)


def _parse_cli_color(value: str) -> tuple[int, int, int]:
    if controls.is_number(value):
        raise CLIError("invalid_input", "Numeric values are brightness; prefix hexadecimal colors with #")
    try:
        return parse_rgb(value)
    except ValueError as exc:
        raise CLIError("invalid_color", f"Unknown or invalid color {value!r}; try `cync red`, `cync '#33AAFF'`, or `cync 35`.") from exc


def _status(selector: str | None, *, auto_login: bool = False) -> dict[str, Any]:
    device = _device(selector, auto_login=auto_login)
    response = _request("status", device)
    return _result("status", device=device, response=response)


def _run_test(device: dict[str, Any], brightness: int) -> dict[str, Any]:
    before_response = _request("status", device)
    before = before_response.get("state")
    if not isinstance(before, dict):
        raise CLIError("invalid_response", "Status did not include the reported light state")
    test_check: dict[str, Any]
    try:
        # Once dispatched, a timeout may still mean the light changed. Always
        # attempt restoration after sending the test command.
        check = _request("set", device, {"brightness": brightness})
        after = check.get("state")
        if not isinstance(after, dict) or after.get("brightness") != brightness or after.get("on") is not (brightness > 0):
            raise CLIError("verification_failed", "The test level did not match the requested brightness")
        test_check = {"ok": True, "requested_brightness": brightness, "observed_brightness": after.get("brightness"), "observed_on": after.get("on")}
    finally:
        # Restore best-effort after the test has made a change. RGB state is
        # quantized by the bulb; the prior reported values are the target.
        try:
            restore = {"on": bool(before.get("on"))}
            if before.get("on"):
                restore["brightness"] = max(1, min(100, int(before.get("brightness", 100))))
                if before.get("color_mode") == "rgb" and isinstance(before.get("rgb"), list):
                    restore["rgb"] = before["rgb"]
                elif before.get("color_mode") == "white" and type(before.get("white")) is int:
                    restore["white"] = before["white"]
            restored = _request("set", device, restore)
            if not _states_match(before, restored.get("state")):
                raise CLIError("restore_mismatch", "The restored state differs from the starting reported state")
        except Exception as exc:
            raise CLIError("restore_failed", f"Test completed but restoring the starting state failed: {exc}") from exc
    return _result("test", device=device, response=restored, test={"check": test_check, "restored": True})


def _states_match(expected: Any, actual: Any) -> bool:
    if not isinstance(expected, dict) or not isinstance(actual, dict):
        return False
    if bool(expected.get("on")) != bool(actual.get("on")):
        return False
    if not expected.get("on"):
        return True  # Off reports may discard the previous brightness/color.
    if abs(int(expected.get("brightness", -1000)) - int(actual.get("brightness", -2000))) > 1:
        return False
    mode = expected.get("color_mode")
    if mode != actual.get("color_mode"):
        return False
    if mode == "rgb":
        left, right = expected.get("rgb"), actual.get("rgb")
        return (isinstance(left, list) and isinstance(right, list) and len(left) == len(right) == 3
                and all(abs(a - b) <= tolerance for a, b, tolerance in zip(left, right, (37, 37, 85))))
    if mode == "white":
        try:
            return abs(int(expected["white"]) - int(actual["white"])) <= 1
        except (KeyError, TypeError, ValueError):
            return False
    return True


def dispatch(args: argparse.Namespace) -> dict[str, Any]:
    command = args.command
    if command == "help":
        return _result("help", help=_help_text(getattr(args, "help_command", None)))
    if command == "auth":
        if args.auth_command == "login":
            devices = auth.login()
            return _result("auth login", devices=devices)
        if args.auth_command == "status": return _result("auth status", status=auth.status(_config()))
        if args.auth_command == "import-legacy": return _result("auth import-legacy", devices=auth.import_legacy())
        device = _device(args.device)
        _request("disconnect", require_verified=False)
        return _result("auth forget", result=auth.forget(device.get("mesh")))
    if command == "devices":
        data = _config()
        if args.devices_command == "list": return _result("devices list", devices=data.get("devices", []), default=data.get("default"))
        try:
            if args.devices_command == "use" and args.selector.isdecimal():
                index = int(args.selector) - 1
                if index < 0 or index >= len(data.get("devices", [])):
                    raise CLIError("device_not_found", f"Light number must be from 1 to {len(data.get('devices', []))}")
                device = data["devices"][index]
            else:
                device = config.resolve_device(data, args.selector)
            if args.devices_command in {"select", "use"}:
                config.select_default(device["id"])
                return _result(f"devices {args.devices_command}", selected=device["id"], name=device.get("name"))
            if args.devices_command == "rename": config.update_device(device["id"], name=args.name); return _result("devices rename", device_id=device["id"], name=args.name)
            config.remove_device(device["id"]); return _result("devices remove", device_id=device["id"])
        except (KeyError, ValueError, LookupError) as exc: raise CLIError("device_not_found", str(exc)) from exc
    if command == "doctor":
        try:
            backend.ensure_helper()
        except Exception as exc:
            return _result("doctor", config={"devices": len(_config().get("devices", []))}, helper={"available": False, "error": str(exc)})
        try:
            response = _request("doctor", require_verified=False)
        except Exception as exc:
            return _result("doctor", config={"devices": len(_config().get("devices", []))}, helper={"available": True}, bluetooth={"available": False, "error": str(exc)})
        data = _config()
        return _result("doctor", config={"devices": len(data.get("devices", []))}, helper={"available": True}, authentication=auth.status(data), bluetooth={"available": True, "state": response.get("bluetooth_state"), "authorization": response.get("authorization")})
    if command in {"disconnect", "shutdown"}:
        response = _request(command, require_verified=False)
        return _result(command, response=response)
    if command == "scan":
        response = _request("scan", values={"duration": args.duration}, require_verified=False)
        return _result("scan", response=response)
    if command == "scene":
        if args.scene_command == "list": return _result("scene list", scenes=scene_store.list_scenes(_home()))
        if args.scene_command == "show": return _result("scene show", scene=scene_store.show_scene(args.name, _home()))
        if args.scene_command == "delete": scene_store.delete_scene(args.name, _home()); return _result("scene delete", name=args.name)
        device = _device(args.device)
        if args.scene_command == "save":
            response = _request("status", device)
            state = response.get("state")
            if not isinstance(state, dict): raise CLIError("invalid_response", "Status did not include the reported light state")
            scene = scene_store.save_scene(args.name, device["id"], state, _home())
            return _result("scene save", device=device, scene=scene)
        values = _scene_values(args.name, device)
        response = _request("set", device, values)
        return _result("scene apply", device=device, response=response, scene=args.name)
    if command == "watch":
        device = _device(args.device)
        prior = None
        polls = 0
        try:
            while args.count is None or polls < args.count:
                result = _status(args.device)
                polls += 1
                state = result.get("state")
                snapshot = {key: value for key, value in state.items() if key != "observed_at"} if isinstance(state, dict) else state
                if snapshot != prior:
                    if args.json: print(json.dumps(result, sort_keys=True), flush=True)
                    else: print(_human_state(result), flush=True)
                    prior = snapshot
                if args.count is None or polls < args.count:
                    time.sleep(args.interval)
        except KeyboardInterrupt:
            return _result("watch", device=device, stopped=True)
        return _result("watch", device=device, stopped=True, polls=polls)
    if command == "test":
        return _run_test(_device(args.device, auto_login=True), args.brightness)
    if command in {"status", "info"}:
        device = _device(args.device, auto_login=True)
        response = _request(command, device)
        return _result(command, device=device, response=response)
    if _is_fade_action(args):
        action = _FADE_ACTIONS[args.settings[0].lower()]
        if len(args.settings) > 1 or args.duration_flag is not None or args.wait:
            raise CLIError("invalid_input", "fade status/cancel does not accept a duration or --wait")
        if action == "cancel":
            outbox.clear()
        response = _request("fade-" + action, require_verified=False)
        return _result("fade " + action, response=response)
    native_command, values = _control_args(args)
    device = _device(args.device, auto_login=True)
    response, values = _send(native_command, values, device, wait=args.wait)
    return _result(command, device=device, response=response, requested=values)


def _human_state(result: dict[str, Any]) -> str:
    state = result.get("state")
    if not isinstance(state, dict): return json.dumps(result, indent=2, sort_keys=True)
    name = result.get("device", {}).get("name", "Light")
    power = "on" if state.get("on") else "off"
    bits = [f"{name}: {power}"]
    if "brightness" in state: bits.append(f"{state['brightness']}%")
    if state.get("color_mode") == "rgb" and isinstance(state.get("rgb"), list):
        bits.append(_color_name(state["rgb"]))
    elif state.get("color_mode") == "white" and "white" in state: bits.append(f"white (tone {state['white']}, 0 warm–100 cool)")
    return " · ".join(bits)


def _print_human(result: dict[str, Any]) -> None:
    command = result.get("command", "")
    if command == "help":
        _print_help(result.get("help", ""), sys.stdout)
        return
    if result.get("accepted"):
        print("Fade started. Use `cync fade status` to check or `cync fade cancel` to stop.")
        return
    if command in {"fade status", "fade cancel"}:
        operation = result.get("operation")
        if not isinstance(operation, dict):
            print("No fade recorded.")
        else:
            print("Fade: " + str(operation.get("status", "unknown")))
            if isinstance(operation.get("state"), dict):
                print(_human_state(operation))
            if isinstance(operation.get("error"), dict):
                print(operation["error"].get("message", ""))
        return
    if "state" in result:
        print(_human_state(result))
        if command == "info" and isinstance(result.get("info"), dict):
            info = result["info"]
            for key, label in (("firmware", "Firmware"), ("hardware", "Hardware"), ("type", "Type"), ("manufacturer", "Manufacturer")):
                value = info.get(key)
                if value not in (None, ""):
                    print(f"{label}: {value}")
        if command == "test":
            check = result.get("test", {}).get("check", {})
            print(f"Test level: {'passed' if check.get('ok') else 'failed'} ({check.get('observed_brightness')}%) · starting state restored")
    elif command == "auth status":
        status = result.get("status", {})
        print("Keychain: " + ("available" if status.get("keychain_available") else "unavailable"))
        print(f"Configured devices: {status.get('configured_devices', 0)} · meshes: {status.get('meshes', 0)}")
        stored = status.get("stored_mesh_keys")
        if isinstance(stored, int):
            print(f"Stored mesh keys: {stored}")
    elif command in {"auth login", "auth import-legacy"}:
        devices = result.get("devices", [])
        print(f"Imported {len(devices)} paired bulb(s).")
        for device in devices:
            print(f"  {device.get('name', 'Unnamed Cync bulb')}")
    elif command == "auth forget":
        count = result.get("result", {}).get("forgotten_mesh_keys", 0)
        print(f"Removed {count} saved mesh key(s).")
    elif command == "devices list":
        devices = result.get("devices", [])
        if not devices: print("No paired Cync devices. Run `cync auth login` to import your paired bulbs.")
        for index, device in enumerate(devices, start=1):
            marker = "*" if device.get("id") == result.get("default") else " "
            print(f"{marker} {index}. {device.get('name', 'Unnamed')}")
    elif command in {"devices select", "devices use"}:
        print(f"Using {result.get('name', 'selected light')}.")
    elif command == "scene save":
        print(f"Saved scene {result.get('scene', {}).get('name', '')!r}.")
    elif command == "scene delete":
        print(f"Deleted scene {result.get('name', '')!r}.")
    elif command == "scene list":
        if not result.get("scenes"): print("No saved scenes.")
        try:
            names = {item["id"]: item["name"] for item in config.load_config().get("devices", [])}
        except Exception:
            names = {}
        for scene in result.get("scenes", []):
            light = names.get(scene.get("device_id"), "Unknown light")
            print(f"{scene['name']}  ·  {light}")
    elif command == "scan":
        for item in result.get("devices", []):
            rssi = item.get("rssi")
            signal = f"{rssi} dBm" if isinstance(rssi, (int, float)) else "signal unknown"
            identifier = item.get("peripheral_id", "unknown")
            print(f"{item.get('name', 'Cync device')}  {signal}  [{identifier}]")
        if not result.get("devices"): print("No devices found nearby.")
    elif command == "doctor":
        helper = result.get("helper", {})
        print("Local helper: " + ("ready" if helper.get("available") else f"unavailable ({helper.get('error', 'unknown error')})"))
        print(f"Configured devices: {result.get('config', {}).get('devices', 0)}")
        bluetooth = result.get("bluetooth", {})
        if bluetooth.get("available"):
            states = {0: "unknown", 1: "resetting", 2: "unsupported", 3: "unauthorized", 4: "powered off", 5: "powered on"}
            access = {0: "not determined", 1: "restricted", 2: "denied", 3: "allowed always"}
            print(f"Bluetooth: {states.get(bluetooth.get('state'), bluetooth.get('state'))} · access: {access.get(bluetooth.get('authorization'), bluetooth.get('authorization'))}")
        elif bluetooth:
            print(f"Bluetooth: unavailable ({bluetooth.get('error', 'unknown error')})")
    elif command == "disconnect":
        print("Bluetooth connection released.")
    elif command == "shutdown":
        print("Bluetooth helper stopped.")
    else:
        print(f"Done: {command}.")


def _command_name(args: argparse.Namespace) -> str:
    for attr in ("scene_command", "devices_command", "auth_command"):
        value = getattr(args, attr, None)
        if value:
            return f"{args.command} {value}"
    return str(getattr(args, "command", "unknown"))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        raw_argv = list(sys.argv[1:] if argv is None else argv)
        if raw_argv == ["--drain-queue"]:
            outbox.drain(_run_job)
            return 0
        args = parser.parse_args(_normalize_shortcuts(_normalize_help(raw_argv)))
        if not args.command:
            data = _config()
            if not data.get("devices"):
                hint = "No paired lights yet. Run `cync login` to import your paired bulbs, or `cync --help` for command examples."
                result = {"schema_version": 1, "ok": True, "command": "status", "devices": [], "hint": hint}
                if args.json: print(json.dumps(result, sort_keys=True))
                else: print(hint)
                return 0
            args.command = "status"
        if not args.json and (failure := outbox.take_failure()):
            print(f"cync: earlier `cync {failure['label']}` failed: {failure['message']}", file=sys.stderr)
        # Only a person at a terminal gets the prompt back early; scripts keep verified results.
        if _is_control(args) and not args.wait and not args.json and sys.stdout.isatty() and _config().get("devices"):
            print(_enqueue(args, " ".join(raw_argv)))
            return 0
        if args.command in _AFTER_QUEUE and not _is_fade_action(args):
            outbox.drain(_run_job)
        result = dispatch(args)
        if args.command != "watch":
            if args.json: print(json.dumps(result, sort_keys=True))
            else: _print_human(result)
        return 0
    except KeyboardInterrupt:
        return 130
    except CLIError as exc:
        result = {"schema_version": 1, "ok": False, "command": _command_name(args) if "args" in locals() else "unknown", "error": {"code": exc.code, "message": exc.message}}
        if "args" in locals() and getattr(args, "json", False): print(json.dumps(result, sort_keys=True))
        else: print(f"cync: {exc.message}", file=sys.stderr)
        return 2
    except (ValueError, OSError) as exc:
        result = {"schema_version": 1, "ok": False, "command": _command_name(args) if "args" in locals() else "unknown", "error": {"code": "invalid_input", "message": str(exc)}}
        if "args" in locals() and getattr(args, "json", False): print(json.dumps(result, sort_keys=True))
        else: print(f"cync: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        message = getattr(exc, "message", str(exc))
        code = getattr(exc, "code", "operation_failed")
        result = {"schema_version": 1, "ok": False, "command": _command_name(args) if "args" in locals() else "unknown", "error": {"code": str(code), "message": str(message)}}
        if "args" in locals() and getattr(args, "json", False): print(json.dumps(result, sort_keys=True))
        else: print(f"cync: {message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
