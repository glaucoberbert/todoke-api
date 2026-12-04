# rotas_push.py — rotas dos AVISOS NO CELULAR (notificação push).
#
#   GET  /push/chave         -> a chave pública do servidor (o celular precisa dela para se inscrever)
#   POST /push/inscrever     -> guarda o celular desta conta como "quer receber avisos"
#   POST /push/desinscrever  -> tira este celular da lista
#   POST /push/teste         -> manda um aviso de teste para os celulares desta conta
#   POST /push/fcm/inscrever    -> guarda o token do APP Android desta conta
#   POST /push/fcm/desinscrever -> tira o token do app
#
# Vale para conta de empresa e de motoboy (quem está logado vem do TOKEN, como sempre).

from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

import push
from database import get_db
from models import Motoboy
from models_push import FcmToken, PushInscricao
from seguranca import motoboy_atual

router = APIRouter(prefix="/push", tags=["Avisos no celular"])

# SEGURANÇA: o servidor só manda aviso para os serviços de push de verdade (Google, Firefox, Apple, Windows).
# Sem isso, alguém poderia "inscrever" um endereço qualquer e usar o nosso servidor para bater nele.
HOSTS_PERMITIDOS = ("fcm.googleapis.com", "push.services.mozilla.com", "push.apple.com", "notify.windows.com")


def _host_permitido(endpoint: str) -> bool:
    host = (urlparse(endpoint).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in HOSTS_PERMITIDOS)


# ---------- o que o celular manda (formato do navegador: subscription.toJSON()) ----------

class ChavesEntrada(BaseModel):
    p256dh: str = Field(min_length=10, max_length=300)
    auth: str = Field(min_length=5, max_length=100)


class InscricaoEntrada(BaseModel):
    endpoint: str = Field(min_length=20, max_length=1000)
    keys: ChavesEntrada

    @field_validator("endpoint")
    @classmethod
    def _so_servico_de_push(cls, v: str) -> str:
        if not v.startswith("https://") or not _host_permitido(v):
            raise ValueError("endereço de aviso não aceito")
        return v


class DesinscreverEntrada(BaseModel):
    endpoint: str = Field(min_length=20, max_length=1000)


class FcmEntrada(BaseModel):
    # O token que o app Android recebe do Firebase (texto longo, ~160 caracteres).
    token: str = Field(min_length=20, max_length=4096)


# ---------- rotas ----------

@router.get("/chave")
def chave_publica(conta: Motoboy = Depends(motoboy_atual), db: Session = Depends(get_db)):
    # A chave pública não é segredo; mesmo assim só entrega para quem está logado.
    _, publica = push.obter_chaves(db)
    return {"chave": publica}


@router.post("/inscrever")
def inscrever(
    dados: InscricaoEntrada,
    conta: Motoboy = Depends(motoboy_atual),
    db: Session = Depends(get_db),
):
    # Guarda (ou atualiza) este celular. Se ele já estava inscrito por outra conta
    # (mesmo celular, outro login), o dono passa a ser a conta atual.
    ins = db.scalar(select(PushInscricao).where(PushInscricao.endpoint == dados.endpoint))
    if ins is None:
        db.add(PushInscricao(
            usuario_id=conta.id, endpoint=dados.endpoint,
            p256dh=dados.keys.p256dh, auth=dados.keys.auth,
        ))
    else:
        ins.usuario_id = conta.id
        ins.p256dh = dados.keys.p256dh
        ins.auth = dados.keys.auth
    db.commit()
    return {"ok": True}


@router.post("/desinscrever")
def desinscrever(
    dados: DesinscreverEntrada,
    conta: Motoboy = Depends(motoboy_atual),
    db: Session = Depends(get_db),
):
    # Só apaga se a inscrição for DESTA conta (ninguém mexe no celular dos outros).
    ins = db.scalar(select(PushInscricao).where(
        PushInscricao.endpoint == dados.endpoint, PushInscricao.usuario_id == conta.id))
    if ins is not None:
        db.delete(ins)
        db.commit()
    return {"ok": True}


@router.post("/fcm/inscrever")
def fcm_inscrever(
    dados: FcmEntrada,
    conta: Motoboy = Depends(motoboy_atual),
    db: Session = Depends(get_db),
):
    # Guarda (ou atualiza) o app deste celular. Se o token já era de outra conta (mesmo celular, outro login),
    # o dono passa a ser a conta atual.
    tk = db.scalar(select(FcmToken).where(FcmToken.token == dados.token))
    if tk is None:
        db.add(FcmToken(usuario_id=conta.id, token=dados.token))
    else:
        tk.usuario_id = conta.id
    db.commit()
    return {"ok": True}


@router.post("/fcm/desinscrever")
def fcm_desinscrever(
    dados: FcmEntrada,
    conta: Motoboy = Depends(motoboy_atual),
    db: Session = Depends(get_db),
):
    # Só apaga se o token for DESTA conta.
    tk = db.scalar(select(FcmToken).where(FcmToken.token == dados.token, FcmToken.usuario_id == conta.id))
    if tk is not None:
        db.delete(tk)
        db.commit()
    return {"ok": True}


@router.post("/teste")
def teste(conta: Motoboy = Depends(motoboy_atual)):
    # Manda um aviso de teste AGORA e conta o que aconteceu (o app mostra isso na tela).
    r = push.enviar_para_usuario(
        conta.id, "Teste do MotoGiro", "Se você está vendo isso, os avisos funcionam. ✅", tag="teste")
    if r["total"] == 0:
        raise HTTPException(status_code=404, detail="Nenhum celular inscrito nesta conta. Toque em Ativar avisos.")
    return r
