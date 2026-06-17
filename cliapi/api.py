import inspect
import logging
from typing import TYPE_CHECKING, Optional, get_type_hints

from fastapi import Depends, FastAPI, HTTPException
from pydantic import create_model

if TYPE_CHECKING:
    from cliapi.registry import CliApiRegistry

from cliapi.registry import Payload, Resource

logger = logging.getLogger(__name__)

VERB_SEGMENTS = {"list", "show", "read", "create", "update", "set", "delete"}


def _inner_type(annotation) -> type:
    """Extract the type parameter from Resource[T] or Payload[T]."""
    args = getattr(annotation, "__args__", None)
    return args[0] if args else str


def _classify_params(fn) -> tuple:
    """
    Split keyword-only parameters into three groups.

    Returns (resources, payloads, queries), each a list of (name, type, default).
    """
    sig = inspect.signature(fn)
    hints = get_type_hints(fn)
    resources, payloads, queries = [], [], []

    for name, param in sig.parameters.items():
        if param.kind != inspect.Parameter.KEYWORD_ONLY:
            continue
        annotation = hints.get(name)
        origin = getattr(annotation, "__origin__", None)
        default = param.default
        if origin is Resource:
            resources.append((name, _inner_type(annotation), default))
        elif origin is Payload:
            payloads.append((name, _inner_type(annotation), default))
        else:
            queries.append((name, annotation, default))

    return resources, payloads, queries


def _path_to_route(path: str, fn) -> str:
    """Derive the URL route from the command path and Resource parameters."""
    parts = path.split(".")
    segments = [p for p in parts if p not in VERB_SEGMENTS]
    route = "/" + "/".join(segments)
    resources, _, _ = _classify_params(fn)
    for name, _, _ in resources:
        route += f"/{{{name}}}"
    return route


def _path_to_method(path: str) -> str:
    """Derive the HTTP method from the final segment of the command path."""
    last = path.split(".")[-1]
    if last in ("read", "list", "show"):
        return "GET"
    if last in ("create", "set", "update"):
        return "POST"
    if last == "delete":
        return "DELETE"
    return "POST"


def _make_context_dependency(registry: "CliApiRegistry"):
    """Return a FastAPI dependency that resolves the registry context factory."""
    factory = registry.context_factory

    if factory is None:

        def dep():
            return None

        return dep

    if inspect.isgeneratorfunction(factory):

        def dep():
            yield from factory()

        return dep

    def dep():
        return factory()

    return dep


def _make_get_handler(fn, context_dep):
    """Build a FastAPI GET/DELETE handler for fn."""
    resources, _, queries = _classify_params(fn)

    params = []
    for name, typ, default in resources:
        params.append(
            inspect.Parameter(
                name,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                annotation=typ,
            )
        )
    for name, typ, default in queries:
        params.append(
            inspect.Parameter(
                name,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                annotation=Optional[typ] if typ else Optional[str],
                default=default if default is not inspect.Parameter.empty else None,
            )
        )
    params.append(
        inspect.Parameter(
            "context",
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            annotation=object,
            default=Depends(context_dep),
        )
    )

    async def handler(**kwargs):
        context = kwargs.pop("context")
        try:
            return fn(context, **kwargs)
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except Exception as e:
            logger.exception("error in %s", fn.__name__)
            raise HTTPException(status_code=500, detail=str(e))

    handler.__signature__ = inspect.Signature(params)
    handler.__name__ = fn.__name__
    handler.__doc__ = inspect.getdoc(fn) or fn._cli_help
    return handler


def _make_post_handler(fn, context_dep):
    """Build a FastAPI POST handler for fn."""
    _, payloads, _ = _classify_params(fn)

    if not payloads:
        raise ValueError(
            f"{fn.__name__} is a POST command but has no Payload parameters."
        )

    fields = {
        name: (
            Optional[typ],
            default if default is not inspect.Parameter.empty else None,
        )
        for name, typ, default in payloads
    }
    body_model = create_model(f"{fn.__name__}_body", **fields)

    async def handler(
        context=Depends(context_dep),
        body: body_model = None,
    ):
        try:
            return fn(context, **body.model_dump())
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            logger.exception("error in %s", fn.__name__)
            raise HTTPException(status_code=500, detail=str(e))

    handler.__name__ = fn.__name__
    handler.__doc__ = inspect.getdoc(fn) or fn._cli_help
    return handler


def build_app(registry: "CliApiRegistry") -> FastAPI:
    """Construct and return the FastAPI application for the registry."""
    app = FastAPI(
        title=registry.prog,
        description=registry.description,
        version=registry.version,
        docs_url="/docs",
        redoc_url="/redoc",
    )

    context_dep = _make_context_dependency(registry)

    for path, fn in sorted(registry._commands.items()):
        if getattr(fn, "_interactive_only", False):
            continue

        route = _path_to_route(path, fn)
        method = _path_to_method(path)
        tag = [path.split(".")[0]]

        try:
            if method == "GET":
                handler = _make_get_handler(fn, context_dep)
                app.get(route, summary=fn._cli_help, tags=tag)(handler)
            elif method == "DELETE":
                handler = _make_get_handler(fn, context_dep)
                app.delete(route, summary=fn._cli_help, tags=tag)(handler)
            elif method == "POST":
                handler = _make_post_handler(fn, context_dep)
                app.post(route, summary=fn._cli_help, tags=tag)(handler)
            else:
                logger.warning("unknown method %s for %s", method, path)
        except Exception as e:
            logger.warning("failed to register %s %s: %s", method, route, e)

    return app
