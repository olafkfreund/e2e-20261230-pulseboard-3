# Criterion (AC#14): Without --host, the service accepts connections on
# 127.0.0.1 only. build_parser defaults host to 127.0.0.1, port 8000,
# db pulseboard.db.
import pytest

from pulseboard.__main__ import build_parser


@pytest.fixture
def args():
    return build_parser().parse_args([])


def test_build_parser_no_args_host_defaults_to_loopback(args):
    assert args.host == "127.0.0.1"


def test_build_parser_no_args_port_defaults_to_8000(args):
    assert args.port == 8000


def test_build_parser_no_args_db_defaults_to_pulseboard_db(args):
    assert args.db == "pulseboard.db"
