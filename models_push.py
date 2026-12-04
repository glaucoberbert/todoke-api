# models_push.py — tabelas dos AVISOS NO CELULAR (notificação push, mesmo com o app fechado).
#
# Como funciona, em uma frase: o celular da empresa entrega ao servidor um "endereço de entrega"
# (a inscrição). Quando o motoboy marca "entregue", o servidor manda o aviso para esse endereço
# e o Android mostra a notificação, mesmo com o app fechado.

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class PushInscricao(Base):
    # Uma INSCRIÇÃO = um celular (ou navegador) que aceitou receber avisos de uma conta.
    __tablename__ = "push_inscricoes"

    id: Mapped[int] = mapped_column(primary_key=True)
    # De quem é. Se a conta for apagada, a inscrição some junto.
    usuario_id: Mapped[int] = mapped_column(ForeignKey("motoboys.id", ondelete="CASCADE"), index=True)
    # O "endereço de entrega" do aviso (uma URL do serviço de push do Google/Mozilla/etc.).
    # Único: o mesmo celular não aparece duas vezes (se entrar em outra conta, só troca o dono).
    endpoint: Mapped[str] = mapped_column(Text, unique=True)
    # As duas chaves que o celular entrega para o aviso viajar criptografado (só o celular lê).
    p256dh: Mapped[str] = mapped_column(Text)
    auth: Mapped[str] = mapped_column(Text)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FcmToken(Base):
    # Um TOKEN = um celular com o APP Android do MotoGiro instalado (aviso nativo, pelo Firebase/FCM).
    # É o "endereço de entrega" do app: o Google guarda a ligação com o celular e o servidor só precisa do token.
    __tablename__ = "fcm_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("motoboys.id", ondelete="CASCADE"), index=True)
    # Único: o mesmo celular não aparece duas vezes (se entrar em outra conta, só troca o dono).
    token: Mapped[str] = mapped_column(Text, unique=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ChaveServidor(Base):
    # Guarda as chaves do SERVIDOR (VAPID): a "identidade" que prova ao serviço de push que o aviso
    # vem do nosso servidor. É criada sozinha na primeira vez e fica no banco (o disco do Render
    # grátis é apagado a cada reinício, o banco não).
    __tablename__ = "chaves_servidor"

    nome: Mapped[str] = mapped_column(String(40), primary_key=True)
    valor: Mapped[str] = mapped_column(Text)
