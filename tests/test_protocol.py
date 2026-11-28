import io
import json
import struct

import pytest

from companion.protocol import MAX_MESSAGE, Writer, read_message


def test_unicode_round_trip():
    stream = io.BytesIO()
    Writer(stream).send({"type": "caption", "original": "今日はゲームをします。"})
    stream.seek(0)
    assert read_message(stream)["original"] == "今日はゲームをします。"


class Fragmented(io.BytesIO):
    def read(self, count=-1):
        return super().read(min(count, 2))


def test_fragmented_pipe_reads():
    payload = json.dumps({"type": "ping"}).encode()
    assert read_message(Fragmented(struct.pack("<I", len(payload)) + payload)) == {"type": "ping"}


@pytest.mark.parametrize("size", [0, MAX_MESSAGE + 1])
def test_oversized_and_empty_messages_rejected(size):
    with pytest.raises(ValueError):
        read_message(io.BytesIO(struct.pack("<I", size)))


def test_truncated_body_is_not_success():
    with pytest.raises(EOFError):
        read_message(io.BytesIO(struct.pack("<I", 10) + b"{}"))


def test_non_object_rejected():
    with pytest.raises(ValueError):
        read_message(io.BytesIO(struct.pack("<I", 2) + b"[]"))
