# dias.py — as CONTAS do dia da empresa (usadas pelo rotas_dias.py e pelo rotas_lotes.py).
#
# Fica num arquivo separado para os dois arquivos de rotas poderem usar sem um importar o outro.
#
# DINHEIRO SEMPRE EM CENTAVOS (número inteiro): R$ 7,50 = 750.
# Assim nunca aparece aquele erro de conta com vírgula (0,1 + 0,2 = 0,30000000004).

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import Motoboy
from models_dias import DiaEmpresa
from models_lotes import Lote

# Formas de pagamento em que o MOTOBOY recebe o dinheiro do cliente na hora.
# "pago" (já pago no iFood ou acertado no privado com a empresa) fica de fora.
FORMAS_RECEBIDAS = ("dinheiro", "cartao", "pix")


# ---------- achar / abrir o dia ----------

def dia_aberto(db: Session, empresa_id: int) -> DiaEmpresa | None:
    # O dia que está aberto agora (ou None se a empresa não abriu nenhum).
    return db.scalar(
        select(DiaEmpresa).where(DiaEmpresa.empresa_id == empresa_id, DiaEmpresa.fechado_em.is_(None))
    )


def garantir_dia_aberto(db: Session, empresa_id: int) -> DiaEmpresa:
    # Se já tem dia aberto, devolve ele. Se não tem, abre um agora.
    dia = dia_aberto(db, empresa_id)
    if dia is not None:
        return dia
    dia = DiaEmpresa(empresa_id=empresa_id)
    db.add(dia)
    try:
        db.commit()
    except IntegrityError:
        # Dois toques ao mesmo tempo: o banco barrou o segundo dia (a trava do models_dias.py).
        # Desfaz e devolve o que o primeiro toque abriu.
        db.rollback()
        return dia_aberto(db, empresa_id)
    db.refresh(dia)
    return dia


def lotes_do_periodo(db: Session, empresa_id: int, desde: datetime, ate: datetime | None) -> list[Lote]:
    # Os lotes que a empresa enviou entre a abertura e o fechamento do dia (mais novo primeiro).
    filtro = [Lote.empresa_id == empresa_id, Lote.criado_em >= desde]
    if ate is not None:
        filtro.append(Lote.criado_em <= ate)
    return list(db.scalars(select(Lote).where(*filtro).order_by(Lote.criado_em.desc())).all())


# ---------- as contas ----------

def _centavos(valor: Any) -> int:
    # O valor do pedido vem do app em REAIS (ex.: 42.5). Aqui vira centavos (4250).
    # Qualquer coisa estranha (vazio, texto, negativo) vira 0, para a conta nunca quebrar.
    if isinstance(valor, str):
        valor = valor.replace(".", "").replace(",", ".") if "," in valor else valor   # "25,10" -> "25.10"
    try:
        c = round(float(valor) * 100)
    except (TypeError, ValueError):
        return 0
    return c if c > 0 else 0


def _contas_vazias() -> dict[str, Any]:
    # O "molde" das contas de um motoboy (e do total). Tudo começa em zero.
    return {
        "entregas": 0,                 # pedidos marcados como entregues
        "pendentes": 0,                # pedidos que ainda não foram entregues
        "valor_entregas_centavos": 0,  # soma do valor de cada entrega (o que o motoboy ganha)
        "gorjetas_centavos": 0,        # gorjetas que o motoboy anotou
        "a_pagar_centavos": 0,         # entregas + gorjetas = o que a empresa paga ao motoboy
        "recebido": {f: 0 for f in FORMAS_RECEBIDAS},  # o que o motoboy recebeu dos clientes, por forma
        "recebido_total_centavos": 0,  # dinheiro + cartão + Pix
        "sem_forma_centavos": 0,       # pedidos entregues com valor mas sem forma de pagamento (conferir)
        "sem_valor": 0,                # entregas que chegaram sem o valor (app antigo do motoboy)
    }


def calcular_resumo(db: Session, dia: DiaEmpresa, lotes: list[Lote]) -> dict[str, Any]:
    # Monta o relatório do dia: um bloco por motoboy e o TOTAL somado de todos.
    nomes = {}
    ids = {l.motoboy_id for l in lotes}
    if ids:
        nomes = {i: n for i, n in db.execute(select(Motoboy.id, Motoboy.nome).where(Motoboy.id.in_(ids))).all()}

    por_motoboy: dict[int, dict[str, Any]] = {}
    total = _contas_vazias()

    # Os lotes vêm do mais novo para o mais velho; para o relatório, a ordem do dia (mais velho primeiro).
    for lote in sorted(lotes, key=lambda l: l.criado_em):
        mb = por_motoboy.setdefault(lote.motoboy_id, {
            "motoboy_id": lote.motoboy_id,
            "nome": nomes.get(lote.motoboy_id, ""),
            "pedidos": [],
            **_contas_vazias(),
        })
        for p in lote.pedidos:
            pay = p.get("pay") or {}
            forma = pay.get("kind") or ""
            valor_pedido = _centavos(pay.get("amount"))
            entregue = bool(p.get("entregue"))

            # Lista curtinha de cada pedido (para o relatório mostrar cliente por cliente).
            mb["pedidos"].append({
                "cliente": (p.get("name") or "").strip(),
                "entregue": entregue,
                "forma": forma,
                "valor_pedido_centavos": valor_pedido,
                "entrega_centavos": int(p.get("valor_centavos") or 0),
                "gorjeta_centavos": int(p.get("gorjeta_centavos") or 0),
            })

            # Só ENTREGUE conta dinheiro. O que não foi entregue aparece como "pendente".
            for contas in (mb, total):
                if not entregue:
                    contas["pendentes"] += 1
                    continue
                contas["entregas"] += 1
                if p.get("valor_centavos") is None:
                    contas["sem_valor"] += 1
                contas["valor_entregas_centavos"] += int(p.get("valor_centavos") or 0)
                contas["gorjetas_centavos"] += int(p.get("gorjeta_centavos") or 0)
                if forma in FORMAS_RECEBIDAS:
                    contas["recebido"][forma] += valor_pedido
                elif forma != "pago":
                    contas["sem_forma_centavos"] += valor_pedido

    # Fecha as contas de cada um: a pagar = entregas + gorjetas; recebido total = dinheiro + cartão + Pix.
    for contas in list(por_motoboy.values()) + [total]:
        contas["a_pagar_centavos"] = contas["valor_entregas_centavos"] + contas["gorjetas_centavos"]
        contas["recebido_total_centavos"] = sum(contas["recebido"].values())

    return {
        "dia_id": dia.id,
        "aberto_em": dia.aberto_em.isoformat() if dia.aberto_em else None,
        "fechado_em": dia.fechado_em.isoformat() if dia.fechado_em else None,
        "lotes": len(lotes),
        "total": total,
        "motoboys": sorted(por_motoboy.values(), key=lambda m: m["nome"].lower()),
    }
