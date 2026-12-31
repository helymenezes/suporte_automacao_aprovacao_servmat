"""Só imprime valores tipados do resumo. Não interpreta texto livre."""
import json
from datetime import datetime, timezone
from pathlib import Path
import sys


def ler(arquivo):
    with arquivo.open("rb") as fonte:
        dados = json.loads(fonte.read(4097))
    if not isinstance(dados, dict) or dados["estado"] not in ("sucesso", "vazio", "falhou"):
        raise ValueError
    intervalo = dados["intervalo_min"]
    if type(intervalo) is not int or not 15 <= intervalo <= 1440:
        raise ValueError
    em = datetime.fromisoformat(dados["em"])
    atraso = (datetime.now(timezone.utc) - em).total_seconds()
    estado = dados["estado"] if 0 <= atraso <= (intervalo + 15) * 60 else "atrasado"
    resumo = dict(estado=estado, em=em.isoformat())
    if dados.get("ultimo_sucesso"):
        resumo["ultimo_sucesso"] = datetime.fromisoformat(dados["ultimo_sucesso"]).isoformat()
    for k in ("quantidade", "automaticos", "manuais", "pendencias", "dias"):
        if type(dados.get(k)) is int and dados[k] >= 0:
            resumo[k] = dados[k]
    if dados.get("erro") in ("autenticacao", "permissao", "incompleto", "duplicado", "rede", "limite"):
        resumo["erro"] = dados["erro"]
    return resumo


if __name__ == "__main__":
    try:
        resumo = ler(Path("/run/servmat-omie/omie-status.json"))
    except (OSError, KeyError, ValueError, TypeError, OverflowError):
        resumo = {"estado": "indisponivel"}
    print(json.dumps(resumo))
    sys.exit(int(resumo["estado"] not in ("sucesso", "vazio")))
