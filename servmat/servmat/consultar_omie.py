"""Consulta manual autorizada. A API web nunca recebe as chaves."""
import argparse
from datetime import date
import os
from contextlib import closing

from . import banco, observacao, omie
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tipo", choices=omie.OPERACOES)
    parser.add_argument("inicio", type=date.fromisoformat)
    parser.add_argument("fim", type=date.fromisoformat)
    args = parser.parse_args()
    try:
        conta = omie.Conta.carregar(os.environ)
    except omie.Falha as exc:
        parser.error(str(exc))
    caminho = Path(os.environ.get("SERVMAT_BANCO", ""))
    if not caminho.is_absolute() or not caminho.is_file():
        parser.error("Banco local ausente")
    with closing(banco.conectar(caminho)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='omie_leituras'").fetchone():
            parser.error("Migração pendente")
        resumo = observacao.sincronizar(conn, conta, args.tipo, args.inicio, args.fim)
        print(args.tipo, resumo)
        return int(resumo["estado"] == "falhou")


if __name__ == "__main__":
    raise SystemExit(main())
