# main.py — servidor do Todoke (Parte 1 do TCC)
# Etapa 6a: + CORS, para o app (no GitHub Pages) poder falar com o servidor.

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware  # NOVO
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from database import Base, engine, get_db
from models import Motoboy  # importar aqui faz o SQLAlchemy "conhecer" a tabela
from rotas_auth import router as router_auth  # rotas de cadastro/login
from rotas_dados import router as router_dados  # rotas dos dados de cada motoboy
from rotas_lotes import router as router_lotes  # NOVO: lista de motoboys da empresa e lotes de pedidos
from rotas_push import router as router_push  # avisos no celular (notificação push)
from rotas_dias import router as router_dias  # abrir e fechar o dia da empresa (com relatório)
from rotas_foto import router as router_foto  # NOVO: "Ler com IA" (foto do cupom pelo Gemini)

log = logging.getLogger(__name__)


# Código que roda uma vez quando o servidor liga (tudo antes do "yield").
@asynccontextmanager
async def ciclo_de_vida(app: FastAPI):
    # Cria no banco as tabelas que ainda não existem (as que já existem são mantidas).
    Base.metadata.create_all(bind=engine)

    # NOVO: o create_all NÃO acrescenta colunas novas em tabelas que já existem.
    # Por isso este comando acrescenta a coluna "tipo" na tabela "motoboys" já criada.
    # "IF NOT EXISTS" = se a coluna já estiver lá, não faz nada (pode rodar toda vez que o servidor ligar).
    # Quem já tinha conta fica como "motoboy".
    if engine.dialect.name == "postgresql":
        with engine.begin() as conexao:
            conexao.execute(text(
                "ALTER TABLE motoboys ADD COLUMN IF NOT EXISTS tipo VARCHAR(10) NOT NULL DEFAULT 'motoboy'"
            ))
    yield


# Cria o aplicativo e liga o código de inicialização acima.
app = FastAPI(title="Todoke API", version="0.10.0", lifespan=ciclo_de_vida)

# NOVO: CORS. O navegador só deixa uma página falar com OUTRO endereço se esse endereço
# disser que permite. Aqui o servidor diz: "aceito pedidos vindos do site do Todoke".
# Só o site listado passa; qualquer outro site é barrado pelo navegador.
ORIGENS_PERMITIDAS = ["https://glaucoberbert.github.io"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=ORIGENS_PERMITIDAS,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],  # o token vai no cabeçalho Authorization
)

app.include_router(router_auth)
app.include_router(router_dados)
app.include_router(router_lotes)  # NOVO
app.include_router(router_push)  # as tabelas dos avisos entram no create_all porque o rotas_push importa o models_push
app.include_router(router_dias)  # a tabela "dias_empresa" entra no create_all porque o rotas_dias importa o models_dias
app.include_router(router_foto)  # NOVO: rota /ler-foto (não cria tabela)


@app.get("/")
def raiz():
    return {"mensagem": "Servidor do Todoke no ar"}


# Rota de "saúde" do servidor: só responde "estou vivo".
@app.get("/saude")
def saude():
    return {"status": "ok"}


# Rota de "saúde" do banco: testa se o servidor consegue falar com o Neon.
@app.get("/saude/banco")
def saude_banco(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        total = db.scalar(select(func.count()).select_from(Motoboy))
        return {"banco": "conectado", "motoboys_cadastrados": total}
    except Exception:
        # O detalhe do erro vai só para o log do Render, nunca para quem chamou.
        log.exception("Falha ao testar o banco")
        raise HTTPException(status_code=503, detail="Banco indisponível")