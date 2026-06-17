import argparse
import pytest
from apicli import ApiCliRegistry, Resource, Payload


class FakeDB:
    def list_items(self, limit=10):
        return [{"id": 1, "name": "Widget"}]

    def get_item(self, item_id):
        return {"id": item_id, "name": "Widget"}

    def create_item(self, name):
        return {"id": 2, "name": name}


def get_db():
    yield FakeDB()


registry = ApiCliRegistry(
    prog="testapp",
    description="Test application.",
    version="0.0.1",
    context_factory=get_db,
)

command = registry.command


@command(help="List items")
def cmd_items_list(db, *, limit: int = 10):
    return db.list_items(limit=limit)


@command(help="Read one item")
def cmd_item_read(db, *, item_id: Resource[str] = ""):
    return db.get_item(item_id)


@command(help="Create an item")
def cmd_items_create(db, *, name: Payload[str] = ""):
    return db.create_item(name=name)


@command(help="Open a shell", interactive_only=True)
def cmd_shell(db):
    pass


def test_commands_registered():
    cmds = registry.commands()
    assert "items.list" in cmds
    assert "item.read" in cmds
    assert "items.create" in cmds
    assert "shell" in cmds


def test_parser_builds():
    parser = registry.parser()
    assert parser is not None
    assert isinstance(parser, argparse.ArgumentParser)


def test_parser_cached():
    assert registry.parser() is registry.parser()


def test_parser_version(capsys):
    with pytest.raises(SystemExit):
        registry.parser().parse_args(["--version"])
    assert "0.0.1" in capsys.readouterr().out


def test_app_builds():
    from fastapi import FastAPI
    app = registry.app()
    assert isinstance(app, FastAPI)


def test_app_cached():
    assert registry.app() is registry.app()


def test_app_excludes_interactive_only():
    app = registry.app()
    routes = [r.path for r in app.routes]
    assert not any("shell" in r for r in routes)


def test_app_routes_present():
    app = registry.app()
    routes = [r.path for r in app.routes]
    assert "/items" in routes
    assert "/item/{item_id}" in routes


def test_cli_dispatch(capsys):
    args = registry.parser().parse_args(["items", "list", "--limit", "5"])
    from apicli.cli import dispatch
    dispatch(registry, args)
    out = capsys.readouterr().out
    assert "Widget" in out
