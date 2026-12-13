# rotas_lotes.py — "Meus motoboys" (empresa) e lotes de pedidos (empresa -> motoboy).
#
# REGRA DE OURO (igual ao rotas_dados.py): quem a pessoa é vem do TOKEN, nunca do pedido.
#   - a EMPRESA só enxerga os lotes que ELA enviou e os motoboys que ELA cadastrou;
#   - o MOTOBOY só enxerga os lotes enviados PARA ELE.

import json
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import dias  # NOVO (dia da empresa): garante que o lote caia dentro de um dia aberto
import push  # manda os avisos no celular da empresa
from database import get_db
from models import Motoboy
from models_lotes import ContatoEmpresa, Lote
from schemas_lotes import (
    AdicionarContatoEntrada,
    BuscarMotoboyEntrada,
    ContatoSaida,
    EntregueEntrada,
    LoteEntrada,
    LoteSaida,
    VoltandoEntrada,
)
from seguranca import motoboy_atual

router = APIRouter(tags=["Empresa e lotes"])

LIMITE_BYTES = 200_000  # tamanho máximo de um lote (protege o banco)

# NOVO: lotes que JÁ receberam o aviso "está voltando" e ainda não "des-zeraram".
# Serve para o aviso sair UMA vez só ao zerar (mesmo que o app reenvie, ou duas marcações cheguem juntas).
# A marca some quando o motoboy desmarca uma entrega ou quando chega uma entrega com corridas ainda faltando;
# aí, ao zerar de novo, o aviso pode sair outra vez. Fica na memória: se o Render reiniciar, ela zera
# (no pior caso o aviso sai uma vez a mais, nunca deixa de sair).
_fim_avisado: set[int] = set()


# ---------- quem pode fazer o quê ----------

def empresa_logada(conta: Motoboy = Depends(motoboy_atual)) -> Motoboy:
    # Só deixa passar contas do tipo "empresa". As outras recebem erro 403.
    if conta.tipo != "empresa":
        raise HTTPException(status_code=403, detail="Só contas de empresa podem fazer isso")
    return conta


def motoboy_logado(conta: Motoboy = Depends(motoboy_atual)) -> Motoboy:
    # Só deixa passar contas do tipo "motoboy".
    if conta.tipo != "motoboy":
        raise HTTPException(status_code=403, detail="Só contas de motoboy podem fazer isso")
    return conta


# ---------- funções auxiliares ----------

def _achar_motoboy(db: Session, motoboy_id: int) -> Motoboy:
    # Procura uma conta de motoboy com e-mail confirmado. Se não achar, erro 404.
    alvo = db.get(Motoboy, motoboy_id)
    if alvo is None or alvo.tipo != "motoboy" or not alvo.email_confirmado:
        raise HTTPException(status_code=404, detail="Motoboy não encontrado")
    return alvo


def _nomes(db: Session, ids: set[int]) -> dict[int, str]:
    # Devolve {id: nome} de várias contas numa consulta só (mais rápido do que uma por lote).
    if not ids:
        return {}
    linhas = db.execute(select(Motoboy.id, Motoboy.nome).where(Motoboy.id.in_(ids))).all()
    return {i: n for i, n in linhas}


def _saidas(db: Session, lotes: list[Lote]) -> list[LoteSaida]:
    # Transforma lotes do banco no formato que sai da API, já com o nome de quem enviou e de quem recebe.
    nomes = _nomes(db, {l.empresa_id for l in lotes} | {l.motoboy_id for l in lotes})
    return [
        LoteSaida(
            id=l.id,
            empresa_nome=nomes.get(l.empresa_id, ""),
            motoboy_nome=nomes.get(l.motoboy_id, ""),
            criado_em=l.criado_em,
            recebido_em=l.recebido_em,
            pedidos=l.pedidos,
        )
        for l in lotes
    ]


# ======================= MEUS MOTOBOYS (empresa) =======================

@router.get("/contatos", response_model=list[ContatoSaida])
def listar_contatos(empresa: Motoboy = Depends(empresa_logada), db: Session = Depends(get_db)):
    # A lista "Meus motoboys" desta empresa, em ordem alfabética.
    linhas = db.execute(
        select(Motoboy.id, Motoboy.nome)
        .join(ContatoEmpresa, ContatoEmpresa.motoboy_id == Motoboy.id)
        .where(ContatoEmpresa.empresa_id == empresa.id)
        .order_by(Motoboy.nome)
    ).all()
    return [ContatoSaida(motoboy_id=i, nome=n) for i, n in linhas]


@router.post("/contatos/buscar", response_model=ContatoSaida)
def buscar_motoboy(
    dados: BuscarMotoboyEntrada,
    empresa: Motoboy = Depends(empresa_logada),
    db: Session = Depends(get_db),
):
    # Passo 1 de "+ Adicionar": a empresa digita o e-mail e vê só o NOME ("Encontrei: Glauco").
    # Nada é salvo aqui. O e-mail nunca volta na resposta.
    alvo = db.scalar(select(Motoboy).where(Motoboy.email == dados.email.lower().strip()))
    if alvo is None or alvo.tipo != "motoboy" or not alvo.email_confirmado:
        raise HTTPException(status_code=404, detail="Não encontramos um motoboy com esse e-mail")
    return ContatoSaida(motoboy_id=alvo.id, nome=alvo.nome)


@router.post("/contatos", response_model=ContatoSaida)
def adicionar_contato(
    dados: AdicionarContatoEntrada,
    empresa: Motoboy = Depends(empresa_logada),
    db: Session = Depends(get_db),
):
    # Passo 2 de "+ Adicionar": a empresa confirmou o nome, então guardamos o vínculo.
    alvo = _achar_motoboy(db, dados.motoboy_id)
    ja_existe = db.scalar(
        select(ContatoEmpresa).where(
            ContatoEmpresa.empresa_id == empresa.id, ContatoEmpresa.motoboy_id == alvo.id
        )
    )
    if ja_existe is None:
        db.add(ContatoEmpresa(empresa_id=empresa.id, motoboy_id=alvo.id))
        try:
            db.commit()
        except IntegrityError:
            # Dois toques ao mesmo tempo: o banco (unique) barrou o segundo. Está tudo certo.
            db.rollback()
    return ContatoSaida(motoboy_id=alvo.id, nome=alvo.nome)


@router.delete("/contatos/{motoboy_id}", status_code=204)
def remover_contato(
    motoboy_id: Annotated[int, Path(ge=1)],
    empresa: Motoboy = Depends(empresa_logada),
    db: Session = Depends(get_db),
):
    # Tira o motoboy da lista da empresa (a conta do motoboy não é apagada).
    vinculo = db.scalar(
        select(ContatoEmpresa).where(
            ContatoEmpresa.empresa_id == empresa.id, ContatoEmpresa.motoboy_id == motoboy_id
        )
    )
    if vinculo is not None:
        db.delete(vinculo)
        db.commit()
    return Response(status_code=204)


# ======================= LOTES =======================

@router.post("/lotes", response_model=LoteSaida, status_code=201)
def enviar_lote(
    entrada: LoteEntrada,
    empresa: Motoboy = Depends(empresa_logada),
    db: Session = Depends(get_db),
):
    # A empresa envia os pedidos para um motoboy que está na lista dela.
    vinculo = db.scalar(
        select(ContatoEmpresa).where(
            ContatoEmpresa.empresa_id == empresa.id, ContatoEmpresa.motoboy_id == entrada.motoboy_id
        )
    )
    if vinculo is None:
        raise HTTPException(status_code=404, detail="Esse motoboy não está na sua lista")

    pedidos = []
    for numero, p in enumerate(entrada.pedidos, start=1):
        d = p.model_dump()
        # Estes três campos são SEMPRE do servidor: o que a empresa mandar neles é ignorado.
        d["n"] = numero            # número do pedido dentro do lote (o motoboy usa para marcar entregue)
        d["entregue"] = False
        d["entregue_em"] = None
        # NOVO: valor e gorjeta também são SEMPRE do motoboy: o que a empresa mandar aqui é ignorado.
        d.pop("valor_centavos", None)
        d.pop("gorjeta_centavos", None)
        pedidos.append(d)

    if len(json.dumps(pedidos, separators=(",", ":"))) > LIMITE_BYTES:
        raise HTTPException(status_code=413, detail="Lote grande demais")

    # NOVO (dia da empresa): todo lote precisa cair dentro de um dia aberto, senão some do relatório.
    # O app já pergunta "Deseja abrir o dia agora?" antes de enviar; isto aqui é só a rede de segurança
    # (ex.: um celular com a versão antiga do app guardada): se não houver dia aberto, abre sozinho.
    dias.garantir_dia_aberto(db, empresa.id)

    lote = Lote(empresa_id=empresa.id, motoboy_id=entrada.motoboy_id, pedidos=pedidos)
    db.add(lote)
    db.commit()
    db.refresh(lote)
    return _saidas(db, [lote])[0]


@router.get("/lotes/enviados", response_model=list[LoteSaida])
def lotes_enviados(empresa: Motoboy = Depends(empresa_logada), db: Session = Depends(get_db)):
    # Os últimos lotes que esta empresa enviou, com o status de cada pedido (entregue ou não).
    lotes = db.scalars(
        select(Lote).where(Lote.empresa_id == empresa.id).order_by(Lote.criado_em.desc()).limit(20)
    ).all()
    return _saidas(db, list(lotes))


@router.get("/lotes/novos", response_model=list[LoteSaida])
def lotes_novos(motoboy: Motoboy = Depends(motoboy_logado), db: Session = Depends(get_db)):
    # Os lotes que chegaram para este motoboy e que o app ainda não puxou.
    # O app chama esta rota a cada poucos segundos.
    lotes = db.scalars(
        select(Lote)
        .where(Lote.motoboy_id == motoboy.id, Lote.recebido_em.is_(None))
        .order_by(Lote.criado_em)
    ).all()
    return _saidas(db, list(lotes))


@router.post("/lotes/{lote_id}/receber", response_model=LoteSaida)
def receber_lote(
    lote_id: Annotated[int, Path(ge=1)],
    motoboy: Motoboy = Depends(motoboy_logado),
    db: Session = Depends(get_db),
):
    # O app do motoboy avisa: "já puxei este lote". Ele deixa de aparecer em /lotes/novos.
    # Se chamar duas vezes, não tem problema (a hora fica a da primeira vez).
    lote = db.scalar(select(Lote).where(Lote.id == lote_id, Lote.motoboy_id == motoboy.id))
    if lote is None:
        raise HTTPException(status_code=404, detail="Lote não encontrado")
    if lote.recebido_em is None:
        lote.recebido_em = datetime.now(timezone.utc)
        db.commit()
        db.refresh(lote)
    return _saidas(db, [lote])[0]


@router.put("/lotes/{lote_id}/pedidos/{n}/entregue", response_model=LoteSaida)
def marcar_entregue(
    lote_id: Annotated[int, Path(ge=1)],
    n: Annotated[int, Path(ge=1)],
    entrada: EntregueEntrada,
    tarefas: BackgroundTasks,   # NOVO: serviço "depois da resposta" (o aviso sai sem atrasar o toque do motoboy)
    motoboy: Motoboy = Depends(motoboy_logado),
    db: Session = Depends(get_db),
):
    # O motoboy marca (ou desmarca) um pedido do lote como entregue. É isso que volta para a empresa.
    # with_for_update: trava a linha durante a alteração, para dois toques seguidos não se atropelarem.
    lote = db.scalar(
        select(Lote).where(Lote.id == lote_id, Lote.motoboy_id == motoboy.id).with_for_update()
    )
    if lote is None:
        raise HTTPException(status_code=404, detail="Lote não encontrado")

    # Copiamos a lista inteira e trocamos no final: o banco só percebe a mudança num JSON
    # quando a gente dá um valor NOVO para a coluna (mexer por dentro não é percebido).
    novos = [dict(p) for p in lote.pedidos]
    achou = False
    if not entrada.entregue:
        _fim_avisado.discard(lote_id)   # NOVO: desmarcou = a contagem subiu, o próximo "zerou" pode avisar de novo
    virou_entregue = False   # NOVO: este toque MUDOU o pedido de "não entregue" para "entregue"? (só aí avisa a empresa)
    nome_cliente = ""
    for p in novos:
        if p.get("n") == n:
            virou_entregue = entrada.entregue and not p.get("entregue")
            nome_cliente = (p.get("name") or "").strip()
            # A hora da entrega só é gravada na PASSAGEM de "não entregue" para "entregue".
            # Assim, editar a gorjeta depois não muda a hora em que a entrega foi feita.
            if entrada.entregue and not p.get("entregue"):
                p["entregue_em"] = datetime.now(timezone.utc).isoformat()
            elif not entrada.entregue:
                p["entregue_em"] = None
            p["entregue"] = entrada.entregue
            # NOVO: valor e gorjeta (em centavos). Se o app não mandou (None), mantém o que já estava.
            if entrada.valor_centavos is not None:
                p["valor_centavos"] = entrada.valor_centavos
            if entrada.gorjeta_centavos is not None:
                p["gorjeta_centavos"] = entrada.gorjeta_centavos
            achou = True
    if not achou:
        db.rollback()
        raise HTTPException(status_code=404, detail="Pedido não encontrado no lote")

    lote.pedidos = novos
    empresa_id = lote.empresa_id   # guardado antes do commit, para usar no aviso
    db.commit()
    db.refresh(lote)

    # NOVO: AVISOS NO CELULAR DA EMPRESA (funcionam com o app fechado). Dois tipos:
    #   1) a cada entrega:   "Pedido de Maria entregue · Faltam 2 entregas"
    #   2) na ÚLTIMA entrega: "Glauco está voltando" (substitui o aviso comum, para não apitar duas vezes)
    # Só avisa quando o pedido PASSOU a entregue (tocar de novo no que já estava entregue não apita).
    if virou_entregue:
        # O número que vale é o da TELA do motoboy (todas as corridas da rota, de qualquer lote ou manuais).
        # Antes só se contava dentro do lote: o último pedido de UM lote já soltava o "voltando",
        # mesmo com corridas de outros lotes ainda por entregar. Sem o número da tela (app antigo), conta o lote.
        faltam = entrada.faltam_tela if entrada.faltam_tela is not None else sum(1 for p in novos if not p.get("entregue"))
        total = entrada.total_tela or len(novos)
        if faltam > 0:
            _fim_avisado.discard(lote_id)
            enviar = True
        else:
            enviar = lote_id not in _fim_avisado   # zerou: avisa só se ainda não avisou
            _fim_avisado.add(lote_id)
        if enviar:
            titulo, corpo, tag = push.montar_aviso(motoboy.nome, nome_cliente, faltam, total, lote_id, n)
            tarefas.add_task(push.enviar_para_usuario, empresa_id, titulo, corpo, tag)

    return _saidas(db, [lote])[0]


@router.post("/lotes/{lote_id}/voltando", status_code=204)
def avisar_voltando(
    lote_id: Annotated[int, Path(ge=1)],
    entrada: VoltandoEntrada,
    tarefas: BackgroundTasks,
    motoboy: Motoboy = Depends(motoboy_logado),
    db: Session = Depends(get_db),
):
    # NOVO: a rota do motoboy zerou SEM uma entrega nova (ex.: a última corrida que faltava foi cancelada/removida).
    # O app chama aqui para a empresa saber que o motoboy está voltando. Mesma trava de "avisar uma vez só".
    lote = db.scalar(select(Lote).where(Lote.id == lote_id, Lote.motoboy_id == motoboy.id))
    if lote is None:
        raise HTTPException(status_code=404, detail="Lote não encontrado")
    if lote_id in _fim_avisado:
        return Response(status_code=204)
    _fim_avisado.add(lote_id)
    primeiro_nome = ((motoboy.nome or "").split() or ["O motoboy"])[0]
    tarefas.add_task(
        push.enviar_para_usuario, lote.empresa_id,
        f"🏍️ {primeiro_nome} está voltando", "Todas as corridas da rota foram resolvidas.", f"lote-{lote_id}-fim",
    )
    return Response(status_code=204)
