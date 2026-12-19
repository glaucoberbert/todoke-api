# rotas_foto.py — "Ler com IA": lê a FOTO de um cupom impresso usando o Gemini (Google).
#
# Como funciona:
#   1. o app manda a foto (já reduzida, em base64) para POST /ler-foto;
#   2. o servidor manda a foto para o Gemini com instruções de como escrever o pedido;
#   3. o Gemini devolve o pedido em TEXTO, no mesmo jeito de uma mensagem do WhatsApp;
#   4. o app joga esse texto no leitor que já existe (parser.js) e os cards aparecem.
#
# A CHAVE do Gemini fica só no Render (variável GEMINI_API_KEY). Nunca no GitHub, nunca no app.
# Só quem está logado no MotoGiro pode usar (para estranhos não gastarem a cota grátis).

import base64
import binascii
import logging
import os
from datetime import date

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from models import Motoboy
from seguranca import motoboy_atual

router = APIRouter(tags=["Ler foto (IA)"])
log = logging.getLogger("motogiro.foto")

# Modelos do Gemini, na ordem em que tentamos. Se um não existir mais ou bater o limite do dia,
# o servidor tenta o próximo. Dá para trocar sem mexer no código: variável GEMINI_MODELOS no Render
# (nomes separados por vírgula). Os nomes atuais ficam em ai.google.dev/gemini-api/docs/models.
MODELOS_PADRAO = "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-flash-latest"

# Limite por conta por dia (proteção da cota grátis). Fica na memória do servidor: zera se o Render reiniciar.
LIMITE_POR_DIA = 60
_usos: dict[tuple[int, date], int] = {}

# Tamanho máximo da foto que aceitamos (o app já manda reduzida, uns 150–400 KB).
MAX_BYTES = 3 * 1024 * 1024

# As INSTRUÇÕES para o Gemini. Pedimos o texto no formato que o nosso leitor (parser.js) já entende.
INSTRUCOES = """Você recebe a foto de um cupom/comanda de pedido de delivery de um restaurante brasileiro.
Escreva SOMENTE os dados de entrega de cada pedido, em português, neste formato exato (uma informação por linha):

Nome do cliente
Rua Tal, 123 - Bairro
2 Coca-Cola 2L
Dinheiro R$ 42,50 troco para 50
Obs: Apto 302, perto da farmácia

Regras:
- Linha 1: só o nome do cliente (sem "Cliente:").
- Linha 2: endereço com rua e número; depois do " - " o bairro. Se não houver endereço, pule a linha.
- Bebidas: uma linha para cada bebida (refrigerante, suco, água), com a quantidade na frente. NÃO escreva as comidas.
- Pagamento: use o VALOR TOTAL que o cliente vai pagar (com taxa de entrega). Escreva a forma: "Dinheiro R$ X" (com "troco para Y" se tiver), "Cartão R$ X", "Pix R$ X", ou só "Pago" se já foi pago online.
- Se não souber a forma de pagamento, escreva só "R$ X".
- Se o cupom trouxer o telefone do cliente (logo abaixo do nome), escreva-o numa linha só, só com o número, ex.: (32) 99999-9999. Nunca o telefone da loja.
- Se o cupom tiver "Cobrar do cliente" (ou "Valor a cobrar"), esse é o valor a receber; se for R$ 0,00, escreva só "Pago".
- "Pagamento realizado", "Online", "Já pago online" ou "NÃO COBRAR NA ENTREGA" = escreva só "Pago".
- Ignore cashback, taxa de serviço, descontos, cidade e CEP.
- No cupom do iFood o nome do cliente vem SEM rótulo, na linha logo acima de "0800 ... ID:".
- Cupom do "Programa Consumer" (restaurantes japoneses etc.): o nome do cliente vem SEM rótulo, logo abaixo de "NÃO É DOCUMENTO FISCAL", e a linha seguinte é o telefone dele. O endereço vem depois de "(Entregar no endereço)": a rua pode ocupar 2 linhas (junte; uma palavra pode estar cortada no meio, ex.: "al" + "ameda") e a última linha é "BAIRRO, Cidade" (use só o BAIRRO, nunca a cidade). "Apt 201" ou um número depois do número da casa é complemento: vai na linha Obs.
- Nesse cupom o pagamento está no bloco "TOTAL PAGO": "PIX MANUAL" = escreva só "Pago". "PG" escrito à CANETA (ao lado do total) = "Pago". "CARTAO DE CREDITO" ou "DEBITO" = "Cartão R$ X", com o valor de "= TOTAL A PAGAR" (que já inclui entrega e desconto). Círculos, riscos e números escritos à caneta (ex.: 6, 10) são anotações do motoboy: ignore, e use só a forma de pagamento impressa.
- Nesse cupom ignore "Entregador:", "ABERTO EM", "FECHADO EM", "(Pedido N.: ...)", "ITEM (V.Unit)" e "Atendente". As comidas não entram; só bebidas.
- Texto QUEBRADO em duas linhas: os cupons quebram a linha no meio da palavra e até no meio do NÚMERO. Se o fim de uma linha cheia termina em dígito e a linha de baixo começa com dígitos (ex.: "Rua Tal, 5" e embaixo "01 Apt 302"), o número da casa é 501 (junte: 5 + 01), não "5" e "apartamento 01". Do mesmo jeito, junte palavras cortadas ("Meirel" + "es" = "Meireles") e nomes em duas linhas.
- Se houver "Entrega prevista" ou "Previsão" (ex.: 16:05 - 16:15), inclua na linha Obs: "Entregar até 16:15" (o horário final).
- Complemento, ponto de referência e observação importante para a ENTREGA (ex.: "apto 302", "interfone quebrado"; mas NÃO "sem cebola"): última linha, começando com "Obs: ".
- Se a foto tiver MAIS DE UM pedido, separe cada pedido com uma linha contendo só ---
- Não escreva CNPJ, CPF, número do pedido, data, nome da loja nem nada além disso.
- Não invente: se não conseguir ler um dado, deixe de fora.
- Se não for um cupom de pedido, responda só: NADA"""


class FotoEntrada(BaseModel):
    imagem_base64: str = Field(min_length=100)   # a foto em base64 (sem o "data:image/jpeg;base64,")
    tipo: str = "image/jpeg"                      # tipo da imagem


class FotoSaida(BaseModel):
    texto: str      # o pedido escrito pelo Gemini (vazio se não achou pedido)
    modelo: str     # qual modelo leu (para o registro do TCC)


def _contar_uso(conta_id: int) -> None:
    # Conta quantas fotos esta conta já leu hoje e barra quando passar do limite.
    hoje = date.today()
    chave = (conta_id, hoje)
    # Limpa os dias antigos para a memória não crescer para sempre.
    for k in [k for k in _usos if k[1] != hoje]:
        del _usos[k]
    if _usos.get(chave, 0) >= LIMITE_POR_DIA:
        raise HTTPException(status_code=429, detail="Você chegou ao limite de leituras com IA de hoje. Use a leitura normal.")
    _usos[chave] = _usos.get(chave, 0) + 1


def _texto_da_resposta(dados: dict) -> str:
    # A resposta do Gemini vem assim: candidates[0].content.parts[*].text
    try:
        partes = dados["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, TypeError):
        return ""
    return "".join(p.get("text", "") for p in partes if isinstance(p, dict)).strip()


@router.post("/ler-foto", response_model=FotoSaida)
def ler_foto(entrada: FotoEntrada, conta: Motoboy = Depends(motoboy_atual)):
    chave = os.environ.get("GEMINI_API_KEY", "").strip()
    if not chave:
        raise HTTPException(status_code=503, detail="A leitura com IA ainda não foi configurada no servidor (falta GEMINI_API_KEY).")

    # Confere se a foto é base64 de verdade e não é grande demais.
    try:
        bruto = base64.b64decode(entrada.imagem_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail="Foto inválida.")
    if len(bruto) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="Foto grande demais.")
    tipo = entrada.tipo if entrada.tipo in ("image/jpeg", "image/png", "image/webp") else "image/jpeg"

    _contar_uso(conta.id)

    corpo = {
        "contents": [{
            "parts": [
                {"text": INSTRUCOES},
                {"inline_data": {"mime_type": tipo, "data": entrada.imagem_base64}},
            ]
        }],
        # temperature 0 = respostas "secas", sem criatividade (é transcrição, não redação)
        "generationConfig": {"temperature": 0, "maxOutputTokens": 1024},
    }

    modelos = [m.strip() for m in os.environ.get("GEMINI_MODELOS", MODELOS_PADRAO).split(",") if m.strip()]
    ultimo_status = 0
    with httpx.Client(timeout=45) as cliente:
        for modelo in modelos:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
            try:
                r = cliente.post(url, json=corpo, headers={"x-goog-api-key": chave})
            except httpx.HTTPError as erro:
                log.warning("Gemini %s sem resposta: %s", modelo, erro)
                ultimo_status = 504
                continue
            ultimo_status = r.status_code
            if r.status_code == 200:
                texto = _texto_da_resposta(r.json())
                if texto.upper().strip(" .") == "NADA":
                    texto = ""
                return FotoSaida(texto=texto, modelo=modelo)
            # 404 = esse modelo não existe mais; 429 = limite dele acabou; 5xx = Google instável.
            # Nesses casos tentamos o próximo modelo da lista. Outros erros (chave errada etc.) param aqui.
            log.warning("Gemini %s respondeu %s: %s", modelo, r.status_code, r.text[:300])
            if r.status_code not in (404, 429, 500, 503):
                break

    if ultimo_status == 429:
        raise HTTPException(status_code=429, detail="A IA atingiu o limite grátis de hoje. Use a leitura normal.")
    if ultimo_status in (400, 401, 403):
        raise HTTPException(status_code=502, detail="A chave do Gemini foi recusada. Confira a GEMINI_API_KEY no Render.")
    raise HTTPException(status_code=502, detail="A IA não respondeu agora. Tente de novo ou use a leitura normal.")
