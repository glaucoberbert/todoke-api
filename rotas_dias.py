# rotas_dias.py — ABRIR e FECHAR o dia da empresa, com o relatório.
#
# Rotas (só contas de EMPRESA; quem é a empresa vem do TOKEN, nunca do pedido):
#   GET  /dia         -> como está o dia agora: aberto ou não, lotes do dia, contas até agora e o último relatório
#   POST /dia/abrir   -> abre o dia (se já estiver aberto, só devolve o que já tem)
#   POST /dia/fechar  -> fecha o dia e devolve o relatório pronto

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

import dias
from database import get_db
from models import Motoboy
from models_dias import DiaEmpresa
from rotas_lotes import _saidas, empresa_logada
from schemas_lotes import LoteSaida

router = APIRouter(tags=["Dia da empresa"])


# ---------- formato do que sai ----------

class DiaAbertoSaida(BaseModel):
    id: int
    aberto_em: datetime


class DiaEstadoSaida(BaseModel):
    dia: DiaAbertoSaida | None          # None = nenhum dia aberto agora
    lotes: list[LoteSaida]              # os lotes do dia aberto (vazio se não tem dia aberto)
    parcial: dict[str, Any] | None      # as contas do dia ATÉ AGORA (muda a cada entrega)
    ultimo: dict[str, Any] | None       # o relatório do último dia fechado (para rever depois)


class RelatorioSaida(BaseModel):
    resumo: dict[str, Any]


# ---------- ajudante ----------

def _ultimo_fechado(db: Session, empresa_id: int) -> dict[str, Any] | None:
    # O relatório do dia fechado mais recente desta empresa.
    dia = db.scalar(
        select(DiaEmpresa)
        .where(DiaEmpresa.empresa_id == empresa_id, DiaEmpresa.fechado_em.is_not(None))
        .order_by(DiaEmpresa.fechado_em.desc())
        .limit(1)
    )
    return dia.resumo if dia else None


def _estado(db: Session, empresa_id: int) -> DiaEstadoSaida:
    # Junta tudo o que a tela da empresa precisa numa resposta só.
    dia = dias.dia_aberto(db, empresa_id)
    if dia is None:
        return DiaEstadoSaida(dia=None, lotes=[], parcial=None, ultimo=_ultimo_fechado(db, empresa_id))
    lotes = dias.lotes_do_periodo(db, empresa_id, dia.aberto_em, None)
    return DiaEstadoSaida(
        dia=DiaAbertoSaida(id=dia.id, aberto_em=dia.aberto_em),
        lotes=_saidas(db, lotes),
        parcial=dias.calcular_resumo(db, dia, lotes),
        ultimo=_ultimo_fechado(db, empresa_id),
    )


# ---------- rotas ----------

@router.get("/dia", response_model=DiaEstadoSaida)
def ver_dia(empresa: Motoboy = Depends(empresa_logada), db: Session = Depends(get_db)):
    return _estado(db, empresa.id)


@router.post("/dia/abrir", response_model=DiaEstadoSaida)
def abrir_dia(empresa: Motoboy = Depends(empresa_logada), db: Session = Depends(get_db)):
    # Tocar duas vezes não cria dois dias: se já está aberto, devolve o mesmo.
    dias.garantir_dia_aberto(db, empresa.id)
    return _estado(db, empresa.id)


@router.post("/dia/fechar", response_model=RelatorioSaida)
def fechar_dia(empresa: Motoboy = Depends(empresa_logada), db: Session = Depends(get_db)):
    # with_for_update: trava o dia enquanto fecha, para dois toques em "Fechar" não fecharem duas vezes.
    dia = db.scalar(
        select(DiaEmpresa)
        .where(DiaEmpresa.empresa_id == empresa.id, DiaEmpresa.fechado_em.is_(None))
        .with_for_update()
    )
    if dia is None:
        raise HTTPException(status_code=409, detail="Não há dia aberto para fechar.")

    agora = datetime.now(timezone.utc)
    dia.fechado_em = agora
    lotes = dias.lotes_do_periodo(db, empresa.id, dia.aberto_em, agora)
    # O relatório é calculado UMA vez e guardado: mesmo que algo mude depois, o fechamento fica como estava.
    dia.resumo = dias.calcular_resumo(db, dia, lotes)
    db.commit()
    return RelatorioSaida(resumo=dia.resumo)
