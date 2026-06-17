import argparse
import inspect
import json
import logging
import sys
from typing import TYPE_CHECKING, get_type_hints

if TYPE_CHECKING:
    from cliapi.registry import CliApiRegistry

from cliapi.registry import Payload, Resource

logger = logging.getLogger(__name__)


def _unwrap_annotation(annotation) -> type:
    """Strip Optional, Resource, and Payload wrappers to get the inner type."""
    origin = getattr(annotation, "__origin__", None)
    args = getattr(annotation, "__args__", ())
    if origin is None:
        return annotation
    if type(None) in args:
        return next(a for a in args if a is not type(None))
    if origin in (Resource, Payload):
        return args[0] if args else str
    return annotation


def _param_to_argparse(annotation, default) -> dict:
    """Map a type annotation and default to argparse.add_argument kwargs."""
    annotation = _unwrap_annotation(annotation)
    if annotation is bool or isinstance(default, bool):
        return {"action": "store_true", "default": bool(default)}
    if annotation is int:
        return {"type": int, "default": default}
    if annotation is float:
        return {"type": float, "default": default}
    return {"type": str, "default": default}


def _add_kwargs(p: argparse.ArgumentParser, fn) -> None:
    """Add keyword-only parameters of fn as flags to parser p."""
    sig = inspect.signature(fn)
    hints = get_type_hints(fn)
    for name, param in sig.parameters.items():
        if param.kind != inspect.Parameter.KEYWORD_ONLY:
            continue
        annotation = hints.get(name, str)
        default = (
            param.default if param.default is not inspect.Parameter.empty else None
        )
        flag = f"--{name.replace('_', '-')}"
        p.add_argument(flag, dest=name, **_param_to_argparse(annotation, default))


def _build_groups(registry: "CliApiRegistry") -> dict:
    """
    Build a nested dict from the command registry.

    Supports three levels: top.mid.leaf.
    Each node is {"fn": callable | None, "children": dict}.
    """
    groups = {}
    for path, fn in registry._commands.items():
        parts = path.split(".")
        top = parts[0]
        mid = parts[1] if len(parts) > 1 else None
        leaf = parts[2] if len(parts) > 2 else None

        groups.setdefault(top, {"fn": None, "children": {}})

        if mid and leaf:
            groups[top]["children"].setdefault(mid, {"fn": None, "children": {}})
            if not isinstance(groups[top]["children"][mid], dict):
                groups[top]["children"][mid] = {"fn": None, "children": {}}
            groups[top]["children"][mid]["children"][leaf] = fn
        elif mid:
            if isinstance(groups[top]["children"].get(mid), dict):
                groups[top]["children"][mid]["fn"] = fn
            else:
                groups[top]["children"][mid] = {"fn": fn, "children": {}}
        else:
            groups[top]["fn"] = fn

    return groups


def build_parser(registry: "CliApiRegistry") -> argparse.ArgumentParser:
    """Construct and return the ArgumentParser for the registry."""
    parser = argparse.ArgumentParser(
        prog=registry.prog,
        description=registry.description,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=registry.version)

    if registry.setup_parser is not None:
        registry.setup_parser(parser)

    top_sub = parser.add_subparsers(dest="command", metavar="command")
    top_sub.required = True

    groups = _build_groups(registry)

    for top, group in sorted(groups.items()):
        top_fn = group["fn"]
        children = group["children"]

        top_p = top_sub.add_parser(top, help=top_fn._cli_help if top_fn else "")
        if top_fn:
            _add_kwargs(top_p, top_fn)

        if not children:
            continue

        mid_sub = top_p.add_subparsers(dest=f"{top}_command", metavar="subcommand")
        mid_sub.required = top_fn is None

        for mid, mid_group in sorted(children.items()):
            if not isinstance(mid_group, dict):
                continue

            mid_fn = mid_group.get("fn")
            mid_children = mid_group.get("children", {})

            mid_p = mid_sub.add_parser(mid, help=mid_fn._cli_help if mid_fn else "")

            if not mid_children:
                if mid_fn:
                    _add_kwargs(mid_p, mid_fn)
                continue

            leaf_sub = mid_p.add_subparsers(
                dest=f"{top}_{mid}_command", metavar="subcommand"
            )
            leaf_sub.required = True

            for leaf, leaf_fn in sorted(mid_children.items()):
                leaf_p = leaf_sub.add_parser(leaf, help=leaf_fn._cli_help)
                _add_kwargs(leaf_p, leaf_fn)

    return parser


def _default_output(result, args) -> None:
    """Default output: render result as indented JSON to stdout."""
    print(json.dumps(result, indent=2, default=str))


def dispatch(registry: "CliApiRegistry", args: argparse.Namespace) -> None:
    """Resolve the command from args, invoke it with context, render output."""
    command = args.command
    mid = getattr(args, f"{command}_command", None)
    leaf = getattr(args, f"{command}_{mid}_command", None) if mid else None

    if leaf:
        path = f"{command}.{mid}.{leaf}"
    elif mid:
        path = f"{command}.{mid}"
    else:
        path = command

    fn = registry._commands.get(path)

    if fn is None:
        logger.error("unknown command %r", path)
        sys.exit(1)

    sig = inspect.signature(fn)

    kwargs = {
        name: getattr(args, name)
        for name, param in sig.parameters.items()
        if param.kind == inspect.Parameter.KEYWORD_ONLY and hasattr(args, name)
    }

    output = registry.output or _default_output

    ctx = registry.get_context()

    if hasattr(ctx, "__enter__"):
        with ctx as context:
            result = fn(context, **kwargs)
    else:
        result = fn(ctx, **kwargs)

    output(result, args)
