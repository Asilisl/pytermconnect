"""Client TFTP minimal (RFC 1350), sans dépendance externe."""
from __future__ import annotations

import socket
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


class TFTPError(Exception):
    """Erreur explicite du client TFTP."""


@dataclass(frozen=True, slots=True)
class TFTPOptions:
    timeout: float = 2.0
    retries: int = 4


class TFTPClient:
    def __init__(
        self,
        host: str,
        port: int,
        *,
        options: TFTPOptions | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.options = options or TFTPOptions()

    def download(
        self,
        remote_name: str,
        local_path: Path,
        progress: Callable[[int], None] | None = None,
    ) -> None:
        request = self._request(1, remote_name)
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(self.options.timeout)
                server = (self.host, self.port)
                response = self._send_with_retry(sock, server, request)
                server = response[0]
                packet = response[1]
                block = 1
                received = 0
                with local_path.open("wb") as output:
                    while True:
                        opcode, payload = self._parse_packet(packet)
                        if opcode == 5:
                            raise TFTPError(self._error_message(payload))
                        if opcode != 3:
                            raise TFTPError("Réponse TFTP inattendue.")
                        block_number = int.from_bytes(payload[:2], "big")
                        if block_number != block:
                            sock.sendto(self._ack(block), server)
                            packet = self._receive(sock)
                            continue
                        data = payload[2:]
                        output.write(data)
                        received += len(data)
                        if progress is not None:
                            progress(received)
                        sock.sendto(self._ack(block), server)
                        if len(data) < 512:
                            break
                        block += 1
                        packet = self._receive(sock)
        except (OSError, TimeoutError) as exc:
            raise TFTPError(f"Transfert TFTP impossible : {exc}") from exc

    def upload(
        self,
        local_path: Path,
        remote_name: str,
        progress: Callable[[int], None] | None = None,
    ) -> None:
        request = self._request(2, remote_name)
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(self.options.timeout)
                server = (self.host, self.port)
                response = self._send_with_retry(sock, server, request)
                server = response[0]
                packet = response[1]
                opcode, payload = self._parse_packet(packet)
                if opcode == 5:
                    raise TFTPError(self._error_message(payload))
                if opcode != 4 or int.from_bytes(payload, "big") != 0:
                    raise TFTPError("Réponse TFTP inattendue.")

                block = 1
                sent = 0
                with local_path.open("rb") as source:
                    while True:
                        data = source.read(512)
                        packet = self._data(block, data)
                        sock.sendto(packet, server)
                        response = self._receive_with_retry(
                            sock,
                            server,
                            packet,
                        )
                        server = response[0]
                        opcode, payload = self._parse_packet(response[1])
                        if opcode == 5:
                            raise TFTPError(self._error_message(payload))
                        if opcode != 4 or int.from_bytes(payload, "big") != block:
                            raise TFTPError("ACK TFTP inattendu.")
                        sent += len(data)
                        if progress is not None:
                            progress(sent)
                        block += 1
                        if len(data) < 512:
                            break
        except (OSError, TimeoutError) as exc:
            raise TFTPError(f"Transfert TFTP impossible : {exc}") from exc

    def _send_with_retry(
        self,
        sock: socket.socket,
        server: tuple[str, int],
        request: bytes,
    ) -> tuple[tuple[str, int], bytes]:
        for attempt in range(self.options.retries):
            sock.sendto(request, server)
            try:
                return self._receive(sock)
            except TimeoutError:
                if attempt == self.options.retries - 1:
                    raise
        raise TFTPError("Aucune réponse TFTP.")

    def _receive_with_retry(
        self,
        sock: socket.socket,
        server: tuple[str, int],
        packet: bytes,
    ) -> tuple[tuple[str, int], bytes]:
        for attempt in range(self.options.retries):
            if attempt:
                sock.sendto(packet, server)
            try:
                response = self._receive(sock)
                if response[0] == server:
                    return response
            except TimeoutError:
                if attempt == self.options.retries - 1:
                    raise
        raise TFTPError("Aucune réponse TFTP.")

    def _receive(self, sock: socket.socket) -> tuple[tuple[str, int], bytes]:
        packet, server = sock.recvfrom(516)
        return (server, packet)

    @staticmethod
    def _request(opcode: int, remote_name: str) -> bytes:
        return (
            opcode.to_bytes(2, "big")
            + remote_name.encode("utf-8")
            + b"\0octet\0"
        )

    @staticmethod
    def _ack(block: int) -> bytes:
        return b"\x00\x04" + block.to_bytes(2, "big")

    @staticmethod
    def _data(block: int, data: bytes) -> bytes:
        return b"\x00\x03" + block.to_bytes(2, "big") + data

    @staticmethod
    def _parse_packet(packet: bytes) -> tuple[int, bytes]:
        if len(packet) < 4:
            raise TFTPError("Paquet TFTP tronqué.")
        return int.from_bytes(packet[:2], "big"), packet[2:]

    @staticmethod
    def _error_message(payload: bytes) -> str:
        if len(payload) < 2:
            return "Erreur TFTP inconnue."
        message = payload[2:].split(b"\0", 1)[0]
        return message.decode("utf-8", errors="replace") or "Erreur TFTP."
