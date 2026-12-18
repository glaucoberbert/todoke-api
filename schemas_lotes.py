# schemas_lotes.py — formato dos dados que entram e saem das rotas de lotes e "Meus motoboys".

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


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
    link: str = Field(default="", max_length=300)       # NOVO: link do mapa (Google Maps etc.), só http/https
    tel: str = Field(default="", max_length=30)         # NOVO: telefone do cliente (só números e sinais de telefone)
    pay: dict[str, Any] = Field(default_factory=dict)   # pagamento: forma, valor, troco
    refri: list[str] = Field(default_factory=list, max_length=10)
    obs: list[str] = Field(default_factory=list, max_length=20)
    talher: bool | None = None                          # a empresa marca se vai talher
    ordem: int = Field(default=0, ge=0, le=999)         # prioridade de entrega (1ª, 2ª...)


    @field_validator("tel")
    @classmethod
    def _tel_limpo(cls, v: str) -> str:
        # Fica só com dígitos e os sinais de telefone ( ) + - . e espaço. O resto (letras, <, aspas...) some.
        return "".join(c for c in (v or "") if c.isdigit() or c in "()+-. ").strip()

    @field_validator("link")
    @classmethod
    def _link_seguro(cls, v: str) -> str:
        # Só vale link que começa com http:// ou https:// e não tem espaço nem aspas/sinais de HTML.
        # Qualquer outra coisa (ex.: "javascript:...") vira vazio, para nunca virar um link perigoso no app.
        v = (v or "").strip()
        ok = v.lower().startswith(("http://", "https://")) and not any(c in v for c in ' "\'<>')
        return v if ok else ""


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
    # NOVO: quantas corridas ainda faltam NA TELA do motoboy (todas as empresas e pedidos manuais juntos) e
    # quantas há no total. É com este número que o servidor decide se já pode avisar "está voltando".
    # Opcionais: um app antigo que não manda isso continua funcionando (o servidor conta só o lote, como antes).
    faltam_tela: int | None = Field(default=None, ge=0, le=500)
    total_tela: int | None = Field(default=None, ge=0, le=500)


class VoltandoEntrada(BaseModel):
    # Usado quando a rota zera SEM uma entrega (ex.: a última corrida pendente foi removida).
    total_tela: int | None = Field(default=None, ge=0, le=500)
