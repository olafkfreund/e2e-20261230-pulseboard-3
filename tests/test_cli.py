from unittest import mock

import pytest

from pulseboard import __main__ as cli


def test_defaults():
    args = cli.build_parser().parse_args([])
    assert (args.host, args.port, args.db) == ("127.0.0.1", 8000, "pulseboard.db")


def test_options():
    args = cli.build_parser().parse_args(["--host", "0.0.0.0", "--port", "9", "--db", "x.db"])
    assert (args.host, args.port, args.db) == ("0.0.0.0", 9, "x.db")


@pytest.mark.parametrize("bad", ["abc", "-1", "70000"])
def test_bad_port(bad):
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["--port", bad])


def test_main_runs_uvicorn(tmp_path):
    db = tmp_path / "a.db"
    with mock.patch.object(cli.uvicorn, "run") as run:
        cli.main(["--port", "1234", "--db", str(db)])
    run.assert_called_once()
    assert run.call_args.kwargs == {"host": "127.0.0.1", "port": 1234}
