# schemas.py — o "formato" dos dados que entram e saem da API.
# O FastAPI usa estas classes para validar o que chega e filtrar o que sai.

from datetime import datetime
from typing import Literal  # NOVO: para aceitar só valores exatos (empresa ou motoboy)

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class CadastroEntrada(BaseModel):
    nome: str = Field(min_length=2, max_length=100)
    email: EmailStr                                    # confere o formato do e-mail
    senha: str = Field(min_length=8, max_length=128)   # mínimo 8 caracteres
    # NOVO: tipo da conta. Se o app antigo não mandar nada, vale "motoboy".
    tipo: Literal["motoboy", "empresa"] = "motoboy"


class LoginEntrada(BaseModel):
    email: EmailStr
    senha: str = Field(max_length=128)
    lembrar: bool = False  # "lembrar de mim": True = token de 30 dias


class TokenSaida(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expira_em: datetime


class MotoboySaida(BaseModel):
    # Dados que podem SAIR da API. Repare: NÃO tem senha_hash nem código,
    # então eles nunca vazam, mesmo que a gente devolva o motoboy inteiro.
    model_config = ConfigDict(from_attributes=True)  # permite montar a partir do objeto do banco

    id: int
    nome: str
    email: str
    email_confirmado: bool
    tipo: str  # NOVO: "motoboy" ou "empresa" (o app escolhe a interface por aqui)


# Resposta do cadastro = dados do motoboy + aviso se o e-mail com o código saiu.
class CadastroSaida(MotoboySaida):
    codigo_enviado: bool = True


# Entrada de "confirmar e-mail".
class ConfirmarEmailEntrada(BaseModel):
    email: EmailStr
    codigo: str = Field(pattern=r"^\d{6}$")  # exatamente 6 dígitos


# Entrada de "reenviar código" (também usada em "esqueci minha senha").
class ReenviarCodigoEntrada(BaseModel):
    email: EmailStr


# NOVO: entrada de "redefinir senha": e-mail + código recebido + senha nova.
class RedefinirSenhaEntrada(BaseModel):
    email: EmailStr
    codigo: str = Field(pattern=r"^\d{6}$")
    nova_senha: str = Field(min_length=8, max_length=128)


# Resposta simples com uma mensagem.
class MensagemSaida(BaseModel):
    mensagem: str