# models_lotes.py — tabelas da empresa: "Meus motoboys" e os lotes de pedidos enviados.

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB  # coluna que guarda JSON no Postgres
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class ContatoEmpresa(Base):
    # "Meus motoboys": liga uma conta de EMPRESA a um motoboy que ela já cadastrou.
    # A empresa cadastra o motoboy uma vez (pelo e-mail) e depois só escolhe o nome na hora de enviar.
    __tablename__ = "contatos_empresa"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Quem cadastrou (a conta da empresa). Se a conta for apagada, o vínculo some junto.
    empresa_id: Mapped[int] = mapped_column(ForeignKey("motoboys.id", ondelete="CASCADE"), index=True)
    # O motoboy que foi cadastrado.
    motoboy_id: Mapped[int] = mapped_column(ForeignKey("motoboys.id", ondelete="CASCADE"))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    # A mesma empresa não pode cadastrar o mesmo motoboy duas vezes.
    __table_args__ = (UniqueConstraint("empresa_id", "motoboy_id", name="uq_contato_por_empresa"),)


class Lote(Base):
    # Um LOTE = um grupo de pedidos que a empresa mandou para UM motoboy.
    __tablename__ = "lotes"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Quem enviou e quem recebe. Só essas duas contas enxergam este lote.
    empresa_id: Mapped[int] = mapped_column(ForeignKey("motoboys.id", ondelete="CASCADE"), index=True)
    motoboy_id: Mapped[int] = mapped_column(ForeignKey("motoboys.id", ondelete="CASCADE"), index=True)
    # A lista de pedidos, guardada como JSON. Cada pedido tem "n" (1, 2, 3...), "entregue" (sim/não)
    # e "entregue_em" (quando o motoboy marcou).
    pedidos: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Vazio = o motoboy ainda não pegou o lote. Preenchido = o app dele já puxou o lote para as corridas.
    recebido_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
