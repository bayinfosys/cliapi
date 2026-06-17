import inspect
from contextlib import contextmanager
from typing import Any, Callable, Dict, Generic, TypeVar

T = TypeVar("T")


class Resource(Generic[T]):
    """Marks a parameter as a URL path segment (HTTP) or a CLI flag."""


class Payload(Generic[T]):
    """Marks a parameter as a POST body field (HTTP) or a CLI flag."""


class CliApiRegistry:
    """
    Central registry for commands and application configuration.

    Holds metadata, the context factory, and all registered commands.
    Drives both the CLI (via .parser() / .run()) and the HTTP API (via .app()).
    """

    def __init__(
        self,
        *,
        prog: str,
        description: str = "",
        version: str = "0.1.0",
        context_factory: Callable = None,
        setup_parser: Callable = None,
        on_startup: Callable = None,
        output: Callable = None,
        cmd_prefix: str = "cmd",
    ) -> None:
        self.prog = prog
        self.description = description
        self.version = version
        self.context_factory = context_factory
        self.setup_parser = setup_parser
        self.on_startup = on_startup
        self.output = output
        self.cmd_prefix = cmd_prefix

        self._commands: Dict[str, Callable] = {}
        self._parser = None
        self._app = None

    def command(self, help: str = "", interactive_only: bool = False) -> Callable:
        """Decorator. Registers a function as a command.

        The function name must start with the cmd_prefix (default: cmd_).
        Underscores encode the command path: cmd_items_list -> items.list
        """

        def decorator(fn: Callable) -> Callable:
            parts = fn.__name__.split("_")
            if parts[0] != self.cmd_prefix:
                raise ValueError(
                    f"command functions must start with {self.cmd_prefix}_, "
                    f"got {fn.__name__!r}"
                )
            path = ".".join(parts[1:])
            self._commands[path] = fn
            fn._cli_path = path
            fn._cli_help = help
            fn._interactive_only = interactive_only
            return fn

        return decorator

    def commands(self) -> Dict[str, Callable]:
        """Return the registered command map keyed by path string."""
        return dict(self._commands)

    def get_context(self) -> Any:
        """Resolve the context factory, supporting both plain and generator forms."""
        if self.context_factory is None:
            return None
        if inspect.isgeneratorfunction(self.context_factory):
            return contextmanager(self.context_factory)()
        return self.context_factory()

    def parser(self):
        """Return the configured ArgumentParser. Cached after first call."""
        if self._parser is None:
            from cliapi.cli import build_parser

            self._parser = build_parser(self)
        return self._parser

    def app(self):
        """Return the configured FastAPI application. Cached after first call."""
        if self._app is None:
            from cliapi.api import build_app

            self._app = build_app(self)
        return self._app

    def run(self) -> None:
        """Parse sys.argv and dispatch to the matching command. CLI entry point."""
        from cliapi.cli import dispatch

        p = self.parser()
        args = p.parse_args()
        if self.on_startup is not None:
            self.on_startup(args)
        dispatch(self, args)
