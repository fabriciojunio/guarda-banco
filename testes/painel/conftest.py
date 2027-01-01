"""Sobe o painel de verdade numa porta livre e fala com ele por soquete cru.

urllib conserta o pedido antes de mandar. Para atacar é preciso mandar o
pedido torto, então aqui os bytes saem do jeito que o teste escreveu.
"""

from __future__ import annotations

import json
import socket
import threading
from dataclasses import dataclass

import pytest
import repositorio as repo
from servidor import criar_servidor


@dataclass
class Resposta:
    status: int
    cabecalhos: dict[str, str]
    corpo: str

    def json(self):
        return json.loads(self.corpo)


class Painel:
    def __init__(self, somente_leitura: bool = False) -> None:
        self.repositorio = repo.RepositorioMemoria()
        self.servidor = criar_servidor(
            self.repositorio, porta=0, somente_leitura=somente_leitura, quem="teste"
        )
        self.porta = self.servidor.server_address[1]
        self.token = self.servidor.estado.token
        self._linha = threading.Thread(target=self.servidor.serve_forever, daemon=True)
        self._linha.start()

    def fechar(self) -> None:
        self.servidor.shutdown()
        self.servidor.server_close()
        self._linha.join(timeout=5)

    def cru(self, dados: bytes, espera: float = 5) -> Resposta:
        with socket.create_connection(("127.0.0.1", self.porta), timeout=espera) as s:
            s.sendall(dados)
            recebido = b""
            while parte := s.recv(65536):
                recebido += parte
        topo, _, corpo = recebido.partition(b"\r\n\r\n")
        linhas = topo.decode("latin-1").split("\r\n")
        return Resposta(
            status=int(linhas[0].split()[1]),
            cabecalhos={
                nome.lower(): valor.strip()
                for nome, _, valor in (linha.partition(":") for linha in linhas[1:])
            },
            corpo=corpo.decode("utf-8"),
        )

    def pedir(self, metodo: str, caminho: str, corpo=None, **cabecalhos: str) -> Resposta:
        """`corpo` em bytes vai como está; qualquer outra coisa vira JSON."""
        dados = corpo if isinstance(corpo, bytes) else json.dumps(corpo).encode()
        padrao = {"Host": f"127.0.0.1:{self.porta}"}
        if metodo == "POST":
            padrao |= {
                "Content-Type": "application/json",
                "Content-Length": str(len(dados)),
                "X-Guarda-Token": self.token,
            }
        padrao |= {nome.replace("_", "-"): valor for nome, valor in cabecalhos.items()}
        topo = f"{metodo} {caminho} HTTP/1.0\r\n" + "".join(
            f"{nome}: {valor}\r\n" for nome, valor in padrao.items()
        )
        return self.cru(topo.encode("utf-8") + b"\r\n" + (dados if metodo == "POST" else b""))

    def tabela(self, nome: str):
        return next(t for t in self.repositorio.tabelas() if t.tabela == nome)


@pytest.fixture
def painel():
    p = Painel()
    yield p
    p.fechar()


@pytest.fixture
def painel_leitura():
    p = Painel(somente_leitura=True)
    yield p
    p.fechar()
