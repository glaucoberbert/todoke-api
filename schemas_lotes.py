# schemas_lotes.py — formato dos dados que entram e saem das rotas de lotes e "Meus motoboys".

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field


# ---------- Meus motoboys ----------

class BuscarMotoboyEntrada(BaseModel):
    email: EmailStr  # o e-mail do motoboy que a empresa quer cadastrar


class AdicionarContatoEntrada(BaseModel):
    motoboy_id: int  # o número que a busca devolveu


class ContatoSaida(BaseModel):
    # Só o NOME e o número. O e-mail do motoboy nunca volta para a empresa.
    motoboy_id: int
    nome: str


# ---------- Lotes ----------

class PedidoEntrada(BaseModel):
    # Um pedido como o leitor do app o monta (mesmos nomes dos campos do app).
    # extra="allow": campos novos que o app passar a mandar (ex.: vários pagamentos) são guardados
    # do mesmo jeito, sem precisar mexer no servidor.
    model_config = ConfigDict(extra="allow")

    name: str = Field(default="", max_length=100)       # nome do cliente
    bairro: str = Field(default="", max_length=100)
    addr: str = Field(default="", max_length=200)       # "Rua X, 123"
    semEnd: bool = False                                # "essa entrega vai sem endereço?"
    pay: dict[str, Any] = Field(default_factory=dict)   # pagamento: forma, valor, troco
    refri: list[str] = Field(default_factory=list, max_length=10)
    obs: list[str] = Field(default_factory=list, max_length=20)
    talher: bool | None = None                          # a empresa marca se vai talher
    ordem: int = Field(default=0, ge=0, le=999)         # prioridade de entrega (1ª, 2ª...)


class LoteEntrada(BaseModel):
    motoboy_id: int                                              # para quem a empresa está mandando
    pedidos: list[PedidoEntrada] = Field(min_length=1, max_length=50)


class LoteSaida(BaseModel):
    id: int
    empresa_nome: str
    motoboy_nome: str
    criado_em: datetime
    recebido_em: datetime | None
    pedidos: list[dict[str, Any]]


class EntregueEntrada(BaseModel):
    entregue: bool  # True = marcou como entregue; False = desfez
    # NOVO: valor da entrega e gorjeta, em CENTAVOS (número inteiro: R$ 7,00 = 700).
    # Guardar dinheiro em centavos inteiros evita erro de arredondamento (nunca usamos número com vírgula).
    # São opcionais: um app antigo que não manda esses campos continua funcionando (o servidor não mexe no que já tem).
    valor_centavos: int | None = Field(default=None, ge=0, le=100_000_00)    # até R$ 100.000,00
    gorjeta_centavos: int | None = Field(default=None, ge=0, le=100_000_00)
