import json
import struct
import threading
from typing import BinaryIO

MAX_MESSAGE = 1_000_000


def read_exact(stream: BinaryIO, count: int) -> bytes:
    data = bytearray()
    while len(data) < count:
        chunk = stream.read(count - len(data))
        if not chunk:
            raise EOFError("Native messaging stream closed mid-message.")
        data.extend(chunk)
    return bytes(data)


def read_message(stream: BinaryIO) -> dict:
    header = stream.read(4)
    if not header:
        raise EOFError
    if len(header) != 4:
        header += read_exact(stream, 4 - len(header))
    size = struct.unpack("<I", header)[0]
    if not 0 < size <= MAX_MESSAGE:
        raise ValueError(f"Invalid native message size: {size}")
    message = json.loads(read_exact(stream, size))
    if not isinstance(message, dict):
        raise ValueError("Native message must be an object.")
    return message


class Writer:
    def __init__(self, stream: BinaryIO) -> None:
        self.stream = stream
        self.lock = threading.Lock()

    def send(self, message: dict) -> None:
        payload = json.dumps(message, ensure_ascii=False).encode("utf-8")
        if len(payload) > MAX_MESSAGE:
            raise ValueError("Outgoing native message is too large.")
        with self.lock:
            self.stream.write(struct.pack("<I", len(payload)) + payload)
            self.stream.flush()
