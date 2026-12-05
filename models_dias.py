# models_dias.py — o "DIA" da empresa (abrir e fechar as entregas do dia).
#
# Como funciona:
#   - a empresa ABRE o dia (ex.: 18:30) -> nasce uma linha aqui com "fechado_em" vazio;
#   - todo lote enviado DEPOIS da abertura pertence a esse dia (a gente usa o horário do lote,
#     então a tabela "lotes" não precisa mudar);
#   - a empresa FECHA o dia -> preenchemos "fechado_em" e guardamos o relatório pronto em "resumo".

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, func, text
from sqlalchemy.dialects.postgresql import JSONB  # coluna que guarda JSON no Postgres
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class DiaEmpresa(Base):
    __tablename__ = "dias_empresa"

    id: Mapped[int] = mapped_column(primary_key=True)
    # De qual empresa é este dia. Se a conta for apagada, os dias dela somem junto.
    empresa_id: Mapped[int] = mapped_column(ForeignKey("motoboys.id", ondelete="CASCADE"), index=True)
    # Quando abriu (o próprio banco anota a hora).
    aberto_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Vazio = o dia ainda está ABERTO. Preenchido = já fechou.
    fechado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # O relatório calculado na hora de fechar (fica guardado igualzinho, para consultar depois).
    resumo: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)

    # TRAVA: cada empresa só pode ter UM dia aberto por vez.
    # É um índice "único parcial": só vale para as linhas com fechado_em vazio.
    # Se dois toques em "Abrir o dia" chegarem juntos, o banco recusa o segundo.
    __table_args__ = (
        Index(
            "uq_um_dia_aberto_por_empresa",
            "empresa_id",
            unique=True,
            postgresql_where=text("fechado_em IS NULL"),
        ),
    )
