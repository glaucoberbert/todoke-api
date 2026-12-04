# push.py — o "carteiro" dos avisos: cria as chaves do servidor e envia as notificações.
#
# Fica separado das rotas de propósito: assim dá para testar o envio sem ligar o servidor web,
# e o rotas_lotes.py só precisa chamar UMA função (enviar_para_usuario).

import base64
import json
import logging
import os
from datetime import timedelta

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import SessionLocal
from models_push import ChaveServidor, FcmToken, PushInscricao

log = logging.getLogger(__name__)

# O serviço de push pede um "contato" de quem envia. O formato mais aceito por todas as versões da
# biblioteca é "mailto:". Pode ser trocado criando a variável VAPID_CONTATO no Render (sem mexer no código).
CONTATO_VAPID = os.environ.get("VAPID_CONTATO") or "mailto:glaucoberbert@users.noreply.github.com"
NOME_CHAVE = "vapid_privada_pem"   # nome da linha, na tabela chaves_servidor
VALIDADE_SEGUNDOS = 1800           # se o celular estiver sem sinal, o aviso espera até 30 min (depois já é velho)

# APP ANDROID (FCM): cada tipo de aviso vai para um "canal" do app, e cada canal tem o seu som.
# Os nomes abaixo PRECISAM ser iguais aos que o app cria (empresa.js, função criarCanais).
CANAIS = {"entrega": "entrega_v1", "voltando": "voltando_v1"}
_app_fcm = None   # a conexão com o Firebase é criada uma vez só, na primeira necessidade


# ---------- chaves do servidor (VAPID) ----------

def _b64url(dados: bytes) -> str:
    # Formato "base64 de URL, sem =" que o navegador espera para a chave pública.
    return base64.urlsafe_b64encode(dados).rstrip(b"=").decode()


def _publica_do_pem(pem: str) -> str:
    # Tira a chave PÚBLICA (a que o celular usa para se inscrever) de dentro da chave privada guardada.
    privada = serialization.load_pem_private_key(pem.encode(), password=None)
    ponto = privada.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return _b64url(ponto)


def obter_chaves(db: Session) -> tuple[str, str]:
    # Devolve (chave privada em PEM, chave pública para o navegador).
    # Na primeira vez cria o par e guarda no banco; depois sempre devolve o mesmo.
    linha = db.get(ChaveServidor, NOME_CHAVE)
    if linha is None:
        privada = ec.generate_private_key(ec.SECP256R1())   # a curva exigida pelo padrão de push
        pem = privada.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode()
        db.add(ChaveServidor(nome=NOME_CHAVE, valor=pem))
        try:
            db.commit()
        except IntegrityError:
            # Dois pedidos criaram ao mesmo tempo: o banco barrou o segundo. Usamos a que ganhou.
            db.rollback()
            linha = db.get(ChaveServidor, NOME_CHAVE)
            pem = linha.valor
    else:
        pem = linha.valor
    return pem, _publica_do_pem(pem)


# ---------- texto dos avisos ----------

def montar_aviso(motoboy_nome: str, cliente: str, faltam: int, total: int, lote_id: int, n: int) -> tuple[str, str, str]:
    # Decide o texto do aviso quando um pedido acabou de ser entregue. Devolve (titulo, corpo, tag).
    #   - ainda faltam entregas -> aviso comum:  "Pedido de Maria entregue · Glauco · faltam 2 entregas"
    #   - foi a ÚLTIMA          -> aviso "voltando" (substitui o comum, para não apitar duas vezes)
    primeiro_nome = ((motoboy_nome or "").split() or ["O motoboy"])[0]
    cliente = (cliente or "").strip()
    quem = f"Pedido de {cliente} entregue" if cliente else "Pedido entregue"
    if faltam <= 0:
        return (f"🏍️ {primeiro_nome} está voltando",
                f"{quem} — era o último. Todas as {total} entregas feitas." if total > 1
                else f"{quem}. Todas as entregas feitas.",
                f"lote-{lote_id}-fim")
    return (f"✅ {quem}",
            f"{primeiro_nome} · " + ("falta 1 entrega" if faltam == 1 else f"faltam {faltam} entregas"),
            f"lote-{lote_id}-pedido-{n}")


# ---------- envio ----------

def _enviar_um(info: dict, texto: str, pem: str) -> None:
    # Manda UM aviso para UM celular. É a única parte que usa a biblioteca pywebpush
    # (importada aqui dentro: se faltar, o servidor continua ligando e só os avisos falham).
    from py_vapid import Vapid
    from pywebpush import webpush

    assinatura = Vapid.from_pem(pem.encode())
    claims = {"sub": CONTATO_VAPID}   # sempre um dicionário novo: a biblioteca altera ele por dentro
    try:
        # Urgency high = o Android entrega logo, sem esperar a "soneca" do celular.
        webpush(subscription_info=info, data=texto, vapid_private_key=assinatura,
                vapid_claims=claims, ttl=VALIDADE_SEGUNDOS, headers={"Urgency": "high"})
    except TypeError:
        # Versão da biblioteca sem o parâmetro "headers": tenta sem ele.
        webpush(subscription_info=info, data=texto, vapid_private_key=assinatura,
                vapid_claims={"sub": CONTATO_VAPID}, ttl=VALIDADE_SEGUNDOS)


def _descrever(erro: Exception) -> str:
    # Frase curta do erro (tipo + mensagem) para aparecer na tela do app e nos logs do Render.
    return f"{type(erro).__name__}: {erro}"[:400]


def _status_do_erro(erro: Exception):
    # O número que o serviço de push devolveu (404/410 = esse celular não existe mais).
    resposta = getattr(erro, "response", None)
    return getattr(resposta, "status_code", None)


def _firebase():
    # Liga ao Firebase usando a chave de serviço guardada na variável FIREBASE_CREDENCIAIS (no Render).
    # Importa aqui dentro: se a biblioteca ou a variável faltarem, só os avisos do app falham (o servidor segue ligado).
    global _app_fcm
    if _app_fcm is None:
        import firebase_admin
        from firebase_admin import credentials

        bruto = os.environ.get("FIREBASE_CREDENCIAIS")
        if not bruto:
            raise RuntimeError("variável FIREBASE_CREDENCIAIS não configurada no Render")
        _app_fcm = firebase_admin.initialize_app(credentials.Certificate(json.loads(bruto)))
    return _app_fcm


def _enviar_fcm(token: str, titulo: str, corpo: str, tag: str, canal: str) -> None:
    # Manda UM aviso para UM celular com o app instalado. Com o app fechado, quem mostra é o próprio Android,
    # usando o canal (e portanto o SOM) indicado aqui.
    from firebase_admin import messaging

    mensagem = messaging.Message(
        token=token,
        notification=messaging.Notification(title=titulo, body=corpo),
        data={"canal": canal, "tag": tag},   # o app, se estiver ABERTO, usa isso para tocar o som certo
        android=messaging.AndroidConfig(
            priority="high",                                   # entrega na hora, sem esperar a "soneca"
            ttl=timedelta(seconds=VALIDADE_SEGUNDOS),
            notification=messaging.AndroidNotification(
                channel_id=CANAIS.get(canal, CANAIS["entrega"]),
                tag=tag,                                       # mesma tag substitui o aviso anterior
                icon="ic_stat_motogiro",                       # ícone branco da barra de notificações
                color="#FFB300",
            ),
        ),
    )
    messaging.send(mensagem, app=_firebase())


def enviar_para_usuario(usuario_id: int, titulo: str, corpo: str, tag: str = "motogiro") -> dict:
    # Manda o aviso para TODOS os celulares dessa conta: navegador (web push) e app Android (FCM).
    # Roda em segundo plano (BackgroundTasks), por isso abre a própria sessão do banco.
    # Devolve {"total", "enviados", "removidos", "falhas", "erro"} (o botão de teste mostra isso na tela).
    # "erro" = o motivo da última falha (vazio se tudo deu certo).
    resultado = {"total": 0, "enviados": 0, "removidos": 0, "falhas": 0, "erro": ""}
    # Aviso de "voltando" (a tag termina em -fim) usa o canal/som próprio; todos os outros usam o som de entrega.
    canal = "voltando" if tag.endswith("-fim") else "entrega"
    db = SessionLocal()
    try:
        inscricoes = db.scalars(select(PushInscricao).where(PushInscricao.usuario_id == usuario_id)).all()
        tokens = db.scalars(select(FcmToken).where(FcmToken.usuario_id == usuario_id)).all()
        resultado["total"] = len(inscricoes) + len(tokens)
        if not inscricoes and not tokens:
            return resultado

        if inscricoes:
            pem, _ = obter_chaves(db)
            # tag: avisos com a mesma tag substituem um ao outro (não empilha); renotify faz apitar de novo.
            texto = json.dumps({"titulo": titulo, "corpo": corpo, "tag": tag}, ensure_ascii=False)

            for ins in inscricoes:
                info = {"endpoint": ins.endpoint, "keys": {"p256dh": ins.p256dh, "auth": ins.auth}}
                try:
                    _enviar_um(info, texto, pem)
                    resultado["enviados"] += 1
                except Exception as erro:  # noqa: BLE001 — qualquer falha de um celular não pode travar os outros
                    if _status_do_erro(erro) in (404, 410):
                        # O celular desinstalou o app ou revogou a permissão: apaga a inscrição morta.
                        db.delete(ins)
                        resultado["removidos"] += 1
                    else:
                        resultado["falhas"] += 1
                        resultado["erro"] = _descrever(erro)
                        log.warning("Falha ao enviar aviso (usuario %s): %s", usuario_id, resultado["erro"])

        for tk in tokens:
            try:
                _enviar_fcm(tk.token, titulo, corpo, tag, canal)
                resultado["enviados"] += 1
            except Exception as erro:  # noqa: BLE001
                # Token "morto" (app desinstalado ou token trocado): o Firebase avisa com estes dois erros.
                if type(erro).__name__ in ("UnregisteredError", "SenderIdMismatchError"):
                    db.delete(tk)
                    resultado["removidos"] += 1
                else:
                    resultado["falhas"] += 1
                    resultado["erro"] = _descrever(erro)
                    log.warning("Falha ao enviar aviso do app (usuario %s): %s", usuario_id, resultado["erro"])
        db.commit()
    except Exception as erro:  # noqa: BLE001
        log.exception("Erro inesperado ao enviar avisos")
        resultado["falhas"] += 1
        resultado["erro"] = _descrever(erro)
    finally:
        db.close()
    return resultado
