#!/usr/bin/env python3
"""
scripts/gerar_camadas.py

Gera os arquivos camadas/UF.json (um por estado) com as camadas do mapa do
app Rodando Pelo Mundo (RPM), extraídas do OpenStreetMap:

    pedágios, postos, oficinas de moto, estacionamento de moto, mirantes,
    lombadas e borracharias.

As REGRAS (quais etiquetas contam como posto, lombada etc.) são as mesmas do
app, em lib/calculos/camadas_osm.dart: o mapa não muda de conteúdo quando o
app trocar a busca direta no Overpass por estes arquivos. A única novidade é
a camada de borracharias.

DUAS FONTES para os mesmos lugares (o resto do caminho é igual):

  - o arquivo .osm.pbf da Geofabrik, com --pbf (o caminho principal desde
    08/12, o mesmo da busca): o osmium filtra o arquivo no próprio
    computador, sem fila nem servidor público, e a malha do IBGE diz de qual
    estado é cada ponto. Ver fonte_geofabrik.py e gerar_pelo_pbf;
  - o servidor público Overpass, sem --pbf: sete consultas por estado. Em
    dezembro de 2026 ele deixou de responder ao GitHub ("Network is
    unreachable") e os espelhos deram 504: fica só como reserva.

Uso (sempre a partir da raiz do repositório):

    python3 scripts/gerar_camadas.py --todos --pbf ~/osm/brazil-latest.osm.pbf
    python3 scripts/gerar_camadas.py PE --pbf ~/osm/brazil-latest.osm.pbf --pasta ~/camadas_teste
    python3 scripts/gerar_camadas.py PE            # só Pernambuco, pelo Overpass
    python3 scripts/gerar_camadas.py --regiao sul  # uma região (ver REGIOES)
    python3 scripts/gerar_camadas.py PE --forcar   # grava mesmo com queda grande

Depois de gerar na pasta camadas/, rode o scripts/atualizar_indice.py, que
atualiza o indice.json (o que o app lê para saber o que mudou).

A TRAVA DA ESTRUTURA: antes de gravar, o arquivo novo é conferido contra o
CONTRATO com o app (CAMPOS_EXTRAS): nomes das camadas, nomes e tipos dos
campos. Um arquivo que o app publicado não saiba ler nunca é gravado, nem
com --forcar.

Só usa a biblioteca padrão do Python (nada de pip install): roda igual no
Fedora e no computador do GitHub (a tarefa mensal do GitHub Actions, junto
com a busca, no dia 6 de cada mês).
"""

from __future__ import annotations

import argparse
import json
import re
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

# ---------------------------------------------------------------------------
# Configuração
# ---------------------------------------------------------------------------

# A versão do formato do arquivo. O app ignora arquivo com formato maior do
# que ele entende (regra 4 do contrato no doc "RPM — Mapa de dados"). Só sobe
# quando a estrutura mudar de um jeito que o app antigo não consiga ler.
FORMATO = 1

# Os 27 estados, pela sigla. A área de cada um é achada no OpenStreetMap
# pelo código oficial ISO 3166-2 ("BR-PE"), que fica na fronteira do estado.
UFS = [
    "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS",
    "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC",
    "SP", "SE", "TO",
]

# Os estados de cada região (o --regiao). Até 07/12, a tarefa mensal do
# GitHub rodava UMA região por dia pelo Overpass (dias 1 a 5), porque lá
# cada consulta levava uns 30 a 40 s. Com o arquivo da Geofabrik, os 27 saem
# de uma vez; as regiões ficam para rodar à mão. O teste confere que cada
# estado está em exatamente uma região.
REGIOES = {
    "nordeste": ["AL", "BA", "CE", "MA", "PB", "PE", "PI", "RN", "SE"],
    "norte": ["AC", "AM", "AP", "PA", "RO", "RR", "TO"],
    "centro-oeste": ["DF", "GO", "MS", "MT"],
    "sudeste": ["ES", "MG", "RJ", "SP"],
    "sul": ["PR", "RS", "SC"],
}

# Os servidores, em ordem: os dois que o app usa e um terceiro de reserva.
# O maps.mail.ru cobre o mundo todo e costuma ficar só cerca de 1 minuto
# atrás do OpenStreetMap ao vivo. Todos são públicos e comunitários.
SERVIDORES = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]

# Como o script se apresenta ao servidor (a regra de uso justo pede um nome
# e um contato).
IDENTIFICACAO = (
    "RodandoPeloMundo-dados/1.0 "
    "(gerador das camadas do app; approdandopelomundo@gmail.com)"
)

# Quanto tempo o SERVIDOR pode gastar numa consulta (segundos). É pedido
# dentro da própria consulta ([timeout:180]). Uma camada de um estado leva
# segundos; 3 minutos já é sinal de servidor travado.
TEMPO_SERVIDOR = 180
# Quanto tempo o script espera a resposta chegar (um pouco mais que o acima).
TEMPO_HTTP = TEMPO_SERVIDOR + 30
# Pausa mínima entre uma consulta e outra. O overpass-api.de dá a cada
# endereço de internet 2 "vagas" e cerca de 2 consultas por minuto; além
# desta pausa, o script pergunta ao servidor se há vaga antes de cada
# consulta (esperar_vaga).
PAUSA_ENTRE_CONSULTAS = 10
# Quantas voltas pelos servidores antes de desistir, e a espera entre elas.
VOLTAS = 2
ESPERA_ENTRE_VOLTAS = 60
# A espera máxima por uma vaga (se o servidor pedir mais, tenta assim mesmo).
ESPERA_MAXIMA_VAGA = 120
# Quanto tempo esperar a página de vagas (/api/status) responder. Ela é
# rápida quando funciona; no GitHub, às vezes ela não responde, e esperar
# 15 s em toda consulta somava muitos minutos à toa.
TEMPO_STATUS = 5

# A TRAVA contra resposta pela metade: se uma camada vier com mais de 30% a
# menos do que na versão anterior, o estado não é gravado (a não ser com
# --forcar). Camadas pequenas (menos de 20 lugares) não entram na conta:
# 3 pedágios virarem 2 é normal.
QUEDA_MAXIMA = 0.30
MINIMO_PARA_COMPARAR = 20

# Pastas: o script mora em scripts/, e os arquivos vão para camadas/.
RAIZ = Path(__file__).resolve().parent.parent
PASTA_CAMADAS = RAIZ / "camadas"

# Crédito e licença, gravados dentro de cada arquivo: quem pegar só o
# arquivo já leva junto a origem dos dados (a ODbL pede isso).
FONTE = "© colaboradores do OpenStreetMap"
LICENCA = "ODbL 1.0 — https://opendatacommons.org/licenses/odbl/1-0/"

# Os valores de traffic_calming que contam como LOMBADA (os mesmos do app).
# Ficam de fora o sonorizador (rumble_strip), a chicana e as ilhas.
TIPOS_LOMBADA = {"bump", "hump", "table", "cushion", "yes"}

# As camadas e os "filtros" de cada uma na linguagem do Overpass.
# O nome de cada camada é o MESMO do enum CamadaOsm do app (o .name),
# para o app reconhecer direto. A ordem do dicionário é a ordem no arquivo.
#   - nwr = node, way ou relation (ponto, área ou conjunto). Postos e
#     estacionamentos costumam ser desenhados como área;
#   - lombada é sempre ponto (node);
#   - ,i no fim do filtro de nome = sem diferença de maiúscula/minúscula.
CAMADAS: dict[str, list[str]] = {
    "pedagios": ['nwr["barrier"="toll_booth"]'],
    "postos": ['nwr["amenity"="fuel"]'],
    "oficinasMoto": ['nwr["shop"~"^(motorcycle|motorcycle_repair)$"]'],
    "estacionamentoMoto": [
        'nwr["amenity"="motorcycle_parking"]',
        'nwr["amenity"="parking"]["motorcycle"="designated"]',
    ],
    "mirantes": ['nwr["tourism"="viewpoint"]'],
    "lombadas": [
        'node["traffic_calming"~"^(' + "|".join(sorted(TIPOS_LOMBADA)) + ')$"]'
    ],
    # Novidade (não existe no app ainda): borracharia é shop=tyres no
    # OpenStreetMap, mas muita gente no Brasil mapeia como oficina de carro
    # (shop=car_repair) com "Borracharia" no nome. Os dois entram.
    "borracharias": [
        'nwr["shop"="tyres"]',
        'nwr["shop"="car_repair"]["name"~"borrach",i]',
    ],
}

# As camadas que só aceitam PONTO (node), como o "node[...]" do Overpass
# acima. Sem esta regra, uma via com traffic_calming (uma rua inteira marcada
# como lombada) viraria lombada no caminho da Geofabrik.
CAMADAS_SO_PONTO = {"lombadas"}

# Os MESMOS lugares das CAMADAS acima, escritos para o osmium, quando a fonte
# é o arquivo da Geofabrik (--pbf). "nwr/amenity=fuel,motorcycle_parking" =
# ponto, área ou conjunto com amenity igual a um desses valores; "n/" = só
# ponto.
#
# O osmium não sabe exigir DUAS etiquetas juntas (parking E
# motorcycle=designated; car_repair E "borrach" no nome). Então ele traz um
# pouco a mais (toda via com motorcycle=designated, toda oficina de carro), e
# quem decide o que fica é o mesmo classificar() do caminho do Overpass. O
# teste confere que todo lugar das consultas do Overpass passa nestes filtros.
FILTROS_OSMIUM = [
    "nwr/barrier=toll_booth",
    "nwr/amenity=fuel,motorcycle_parking",
    "nwr/shop=car_repair,motorcycle,motorcycle_repair,tyres",
    "nwr/motorcycle=designated",
    "nwr/tourism=viewpoint",
    "n/traffic_calming=" + ",".join(sorted(TIPOS_LOMBADA)),
]

# O CONTRATO com o app: os campos extras que cada camada pode ter, e o tipo
# de cada um. É o que o lib/calculos/arquivos_camadas.dart (versão 1.0.0+5,
# na loja) lê. Todo lugar tem ainda "id" (texto: n, w ou r + número), "lat" e
# "lon" (números) e, se houver, "nome" (texto).
#
# Regra para mudar: campo NOVO pode (o app antigo ignora o que não conhece);
# RENOMEAR, TIRAR ou MUDAR O TIPO de um campo, não, porque o app que já está
# no celular das pessoas deixa de mostrar a informação. Mudança desse tipo
# exige subir o FORMATO e uma versão nova do app antes.
CAMPOS_EXTRAS: dict[str, dict[str, type]] = {
    "pedagios": {"operador": str},
    "postos": {"marca": str, "operador": str, "h24": bool},
    "oficinasMoto": {"loja": bool},
    "estacionamentoMoto": {"vagas": int, "pago": bool},
    "mirantes": {"altitude": int},
    "lombadas": {"tipo": str},
    "borracharias": {"h24": bool},
}
CAMPOS_DE_TODOS: dict[str, type] = {"id": str, "lat": float, "lon": float, "nome": str}
CAMPOS_OBRIGATORIOS = {"id", "lat", "lon"}
# Valores que o app entende nos campos que não são texto livre.
SO_VERDADEIRO = {"h24", "loja"}        # só aparecem quando são true
TIPOS_DE_LOMBADA_NO_ARQUIVO = {"table", "cushion"}
_ID_OSM = re.compile(r"^[nwr][0-9]+$")

# "24h", "24 h", "24hs", "24 horas" no nome (ex.: "Borracharia 24 Horas").
_NOME_24H = re.compile(r"\b24\s*(h|hs|hrs|horas)\b", re.IGNORECASE)

# Os jeitos de escrever "aberto o tempo todo" no opening_hours, já sem
# espaços e em minúsculas.
_HORARIOS_24H = {"24/7", "mo-su00:00-24:00", "00:00-24:00", "mo-su00:00-23:59"}


# ---------------------------------------------------------------------------
# Regras: etiquetas do OpenStreetMap → camada e campos extras
# ---------------------------------------------------------------------------


def texto(tags: dict, chave: str) -> str | None:
    """Devolve o valor da etiqueta [chave] sem espaços nas pontas, ou None
    se ela não existir ou estiver vazia. Ex.: texto({"name": " Shell "},
    "name") → "Shell"."""
    v = tags.get(chave)
    if isinstance(v, str) and v.strip():
        return v.strip()
    return None


def classificar(tags: dict) -> str | None:
    """Diz em qual camada um lugar entra, pelas etiquetas dele (None = em
    nenhuma).

    No OpenStreetMap cada lugar tem etiquetas "chave=valor", como colunas
    de uma tabela: um posto tem amenity=fuel, uma lombada tem
    traffic_calming=bump. A ordem dos testes é a mesma do app (a mais
    específica primeiro): um posto com cancela de pedágio vira pedágio.
    A borracharia entra logo depois das oficinas de moto."""
    amenity = tags.get("amenity")
    shop = tags.get("shop")
    nome = (texto(tags, "name") or "").lower()
    if tags.get("barrier") == "toll_booth":
        return "pedagios"
    if amenity == "fuel":
        return "postos"
    if shop in ("motorcycle", "motorcycle_repair"):
        return "oficinasMoto"
    if shop == "tyres" or (shop == "car_repair" and "borrach" in nome):
        return "borracharias"
    if amenity == "motorcycle_parking" or (
        amenity == "parking" and tags.get("motorcycle") == "designated"
    ):
        return "estacionamentoMoto"
    if tags.get("tourism") == "viewpoint":
        return "mirantes"
    if tags.get("traffic_calming") in TIPOS_LOMBADA:
        return "lombadas"
    return None


def aberto_24h(tags: dict) -> bool:
    """True quando o lugar se declara aberto 24 horas: pelo opening_hours
    (ex.: "24/7") ou pelo nome (ex.: "Borracharia 24 Horas").

    Só existe o "sim": se não houver informação, o arquivo não diz nada, e o
    app também não (nunca mostra "fechado" por falta de dado)."""
    horario = (texto(tags, "opening_hours") or "").lower().replace(" ", "")
    if horario in _HORARIOS_24H:
        return True
    return bool(_NOME_24H.search(texto(tags, "name") or ""))


def numero(valor: str | None) -> float | None:
    """Lê um número escrito de um jeito solto, como aparece no
    OpenStreetMap: "850", "850.5", "850,5" ou "850 m" → 850.0, 850.5...
    Devolve None se não houver número no começo do texto."""
    if not valor:
        return None
    achado = re.match(r"^\s*(-?\d+(?:[.,]\d+)?)", valor)
    if not achado:
        return None
    return float(achado.group(1).replace(",", "."))


def extras(camada: str, tags: dict) -> dict:
    """Os campos a mais de cada camada (além de id, lat, lon e nome).

    O arquivo guarda o DADO, e não a frase pronta: o app monta o texto do
    cartão ("Pago · 20 vagas"). Assim o mesmo arquivo serve se um dia o app
    tiver outro idioma. Só entra no dicionário o que existir."""
    e: dict = {}
    if camada == "pedagios":
        if operador := texto(tags, "operator"):
            e["operador"] = operador
    elif camada == "postos":
        # A bandeira (Shell, Ipiranga...) e quem opera. O app mostra a
        # bandeira e, se não houver, o operador.
        if marca := texto(tags, "brand"):
            e["marca"] = marca
        if operador := texto(tags, "operator"):
            e["operador"] = operador
        if aberto_24h(tags):
            e["h24"] = True
    elif camada == "oficinasMoto":
        # shop=motorcycle é a loja/concessionária (que muitas vezes também
        # faz serviço); motorcycle_repair é a oficina.
        if tags.get("shop") == "motorcycle":
            e["loja"] = True
    elif camada == "estacionamentoMoto":
        vagas = numero(texto(tags, "capacity"))
        if vagas is not None and vagas >= 1:
            e["vagas"] = int(vagas)
        if tags.get("fee") == "yes":
            e["pago"] = True
        elif tags.get("fee") == "no":
            e["pago"] = False
    elif camada == "mirantes":
        altitude = numero(texto(tags, "ele"))
        if altitude is not None:
            e["altitude"] = round(altitude)
    elif camada == "lombadas":
        # Só os tipos que o app descreve: plana (faixa elevada) e com
        # passagem. As comuns não levam nada (são milhares: cada byte conta).
        tipo = tags.get("traffic_calming")
        if tipo in ("table", "cushion"):
            e["tipo"] = tipo
    elif camada == "borracharias":
        if aberto_24h(tags):
            e["h24"] = True
    return e


# ---------------------------------------------------------------------------
# Overpass: a consulta, o download e a leitura da resposta
# ---------------------------------------------------------------------------


def consulta_overpass(uf: str, camada: str) -> str:
    """Monta a pergunta ao Overpass (a "SQL" do OpenStreetMap) para UMA
    camada de UM estado.

    Linha a linha:
      [out:json][timeout:180]    resposta em JSON; o servidor desiste em 180 s
      area["ISO3166-2"="BR-PE"]  a área do estado, guardada no nome .uf
      .uf out ids;               devolve também a própria área: é a prova de
                                 que o servidor achou o estado (ver
                                 problema_na_resposta)
      ( ... (area.uf); )         os filtros da camada, só dentro do estado
      out center tags qt;        etiquetas e, das áreas, o ponto central
                                 (é onde o ícone fica); qt = ordem mais rápida
    """
    filtros = "\n".join(f"  {f}(area.uf);" for f in CAMADAS[camada])
    return (
        f"[out:json][timeout:{TEMPO_SERVIDOR}];\n"
        f'area["ISO3166-2"="BR-{uf}"]->.uf;\n'
        ".uf out ids;\n"
        f"(\n{filtros}\n);\n"
        "out center tags qt;"
    )


def problema_na_resposta(dados: object) -> str | None:
    """Confere se a resposta do servidor serve. Devolve o problema em texto,
    ou None se estiver tudo certo.

    1) Aviso de erro no meio (o "remark", como "runtime error: Query timed
       out"): a resposta veio PELA METADE.
    2) Sem a área do estado na resposta: o servidor não achou o estado
       (alguns espelhos não têm as áreas montadas). Sem essa conferência, a
       camada viria VAZIA sem erro nenhum, e o estado ficaria sem pedágios,
       por exemplo, sem ninguém perceber.
    Nos dois casos o script tenta o próximo servidor."""
    if not isinstance(dados, dict) or not isinstance(dados.get("elements"), list):
        return "resposta sem a lista de lugares"
    aviso = dados.get("remark")
    if isinstance(aviso, str) and "error" in aviso.lower():
        return f"resposta pela metade ({aviso.strip()})"
    if not any(e.get("type") == "area" for e in dados["elements"]
               if isinstance(e, dict)):
        return "o servidor não achou a área do estado"
    return None


def esperar_vaga(endereco: str) -> None:
    """Antes de cada consulta, pergunta ao servidor se há vaga para o nosso
    endereço de internet (a página /api/status, que todo servidor Overpass
    padrão tem) e espera o tempo que ele disser.

    A página responde, por exemplo:
        "2 slots available now."                     → pode ir
        "Slot available after: ..., in 7 seconds."   → espera 7 s
    Se a página não existir ou falhar, segue sem esperar (a pausa mínima e
    as novas tentativas cuidam do resto)."""
    status = endereco.replace("/interpreter", "/status")
    try:
        pedido = urllib.request.Request(status, headers={"User-Agent": IDENTIFICACAO})
        with urllib.request.urlopen(pedido, timeout=TEMPO_STATUS) as r:
            texto_status = r.read().decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError):
        return
    if "available now" in texto_status:
        return
    esperas = [int(n) for n in re.findall(r"in (\d+) seconds?", texto_status)]
    if esperas:
        segundos = min(min(esperas) + 1, ESPERA_MAXIMA_VAGA)
        print(f"      esperando vaga no servidor ({segundos} s)", flush=True)
        time.sleep(segundos)


def baixar_overpass(consulta: str) -> dict:
    """Manda a consulta ao Overpass e devolve a resposta já lida (dict).

    Para cada servidor da lista: espera vaga (esperar_vaga), pergunta e
    confere a resposta (problema_na_resposta). Se falhar, passa para o
    próximo. Se todos falharem, espera [ESPERA_ENTRE_VOLTAS] segundos e dá
    outra volta, até [VOLTAS] voltas. Desistiu: lança RuntimeError com o
    último erro.

    Mostra na tela qual servidor está sendo consultado e quanto tempo levou:
    uma consulta pode levar alguns minutos, e sem esse aviso o script parece
    travado.

    O envio é um POST de formulário com a consulta no campo "data" (o mesmo
    formato que o app usa)."""
    corpo = urllib.parse.urlencode({"data": consulta}).encode("utf-8")
    ultimo_erro = "nenhum servidor"
    for volta in range(1, VOLTAS + 1):
        for endereco in SERVIDORES:
            servidor = urllib.parse.urlparse(endereco).hostname
            esperar_vaga(endereco)
            print(f"      perguntando a {servidor} (pode levar até "
                  f"{TEMPO_HTTP // 60} min)…", flush=True)
            inicio = time.monotonic()
            pedido = urllib.request.Request(
                endereco,
                data=corpo,
                headers={
                    "User-Agent": IDENTIFICACAO,
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            try:
                with urllib.request.urlopen(pedido, timeout=TEMPO_HTTP) as r:
                    dados = json.loads(r.read().decode("utf-8"))
                problema = problema_na_resposta(dados)
                if problema is None:
                    print(f"      respondeu em {time.monotonic() - inicio:.0f} s",
                          flush=True)
                    return dados
                ultimo_erro = f"{problema} em {servidor}"
            except urllib.error.HTTPError as erro:
                # 429 = muitos pedidos; 502, 503 e 504 = servidor
                # sobrecarregado, quase sempre passageiro.
                ultimo_erro = f"HTTP {erro.code} em {servidor}"
            except (urllib.error.URLError, TimeoutError, OSError) as erro:
                ultimo_erro = f"{erro} em {servidor}"
            except json.JSONDecodeError:
                ultimo_erro = f"resposta que não é JSON em {servidor}"
            print(f"      falhou ({ultimo_erro})", flush=True)
        if volta < VOLTAS:
            print(f"      todos falharam; esperando {ESPERA_ENTRE_VOLTAS} s para "
                  "tentar de novo", flush=True)
            time.sleep(ESPERA_ENTRE_VOLTAS)
    raise RuntimeError(f"Overpass indisponível: {ultimo_erro}")


def ler_resposta(json_resposta: dict) -> list[dict]:
    """Transforma a resposta do Overpass na lista de lugares do arquivo.

    Cada lugar sai assim (só o que existir):
        {"id": "n123", "lat": -8.05123, "lon": -34.91234, "nome": "...",
         ...campos extras da camada...}
    e com a chave interna "_camada" (tirada na hora de gravar).

    - id: "n" (ponto), "w" (área/linha) ou "r" (conjunto) + o número do
      OpenStreetMap, igual ao app;
    - lat/lon: do ponto, ou o centro da área; 5 casas (cerca de 1 m);
    - lugares sem posição ou de nenhuma camada ficam de fora, e também os
      que não são ponto numa camada só de pontos (CAMADAS_SO_PONTO).

    Se o servidor avisar de erro no meio (o "remark", como "runtime error:
    Query timed out"), a resposta veio PELA METADE: lança ValueError, para
    nada disso ser gravado."""
    aviso = json_resposta.get("remark")
    if isinstance(aviso, str) and "error" in aviso.lower():
        raise ValueError(f"Overpass: {aviso}")
    elementos = json_resposta.get("elements")
    if not isinstance(elementos, list):
        raise ValueError("Resposta sem a lista 'elements'")

    lugares = []
    for el in elementos:
        tags = el.get("tags")
        if not isinstance(tags, dict) or not isinstance(el.get("id"), int):
            continue
        # O ponto: o lat/lon do node, ou o "center" da área.
        fonte = el if el.get("type") == "node" else el.get("center")
        if not isinstance(fonte, dict):
            continue
        lat, lon = fonte.get("lat"), fonte.get("lon")
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            continue
        camada = classificar(tags)
        if camada is None:
            continue
        if camada in CAMADAS_SO_PONTO and el.get("type") != "node":
            continue
        letra = {"node": "n", "way": "w"}.get(el.get("type"), "r")
        lugar = {
            "_camada": camada,
            "id": f"{letra}{el['id']}",
            "lat": round(lat, 5),
            "lon": round(lon, 5),
        }
        if nome := texto(tags, "name"):
            lugar["nome"] = nome
        lugar.update(extras(camada, tags))
        lugares.append(lugar)
    return lugares


# ---------------------------------------------------------------------------
# Montar, conferir e gravar o arquivo do estado
# ---------------------------------------------------------------------------


def chave_ordem(lugar: dict) -> tuple:
    """A ordem dos lugares dentro de cada camada: pelo tipo (n, r, w) e pelo
    número do id. Ordem fixa = o mesmo conteúdo gera exatamente o mesmo
    arquivo, e o sha256 só muda quando os DADOS mudam."""
    return (lugar["id"][0], int(lugar["id"][1:]))


def separar_por_camada(lugares: list[dict]) -> dict[str, list[dict]]:
    """Junta os lugares de todas as consultas num dicionário camada → lista
    (como um groupby), sem repetidos e já em ordem.

    Repetido acontece: um posto com cancela aparece na consulta dos postos e
    na dos pedágios, mas a classificar() manda os dois para o mesmo lugar.
    Fica uma cópia só, pelo id."""
    por_camada: dict[str, dict[str, dict]] = {c: {} for c in CAMADAS}
    for lugar in lugares:
        camada = lugar["_camada"]
        limpo = {k: v for k, v in lugar.items() if k != "_camada"}
        por_camada[camada][limpo["id"]] = limpo
    return {
        c: sorted(itens.values(), key=chave_ordem)
        for c, itens in por_camada.items()
    }


def montar_texto(uf: str, por_camada: dict[str, list[dict]]) -> str:
    """Escreve o conteúdo do arquivo do estado.

    É JSON normal, mas com UM LUGAR POR LINHA: no GitHub, a comparação entre
    um mês e outro mostra exatamente o que entrou e o que saiu (ex.: "+ um
    posto em Caruaru"), em vez de uma linha gigante trocada. Não tem data
    dentro (ela fica no indice.json): se nada mudou no estado, o arquivo sai
    idêntico, byte a byte."""
    def linha(obj) -> str:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))

    blocos = []
    for camada in CAMADAS:
        itens = por_camada.get(camada, [])
        if itens:
            corpo = ",\n".join(linha(i) for i in itens)
            blocos.append(f"{linha(camada)}:[\n{corpo}\n]")
        else:
            blocos.append(f"{linha(camada)}:[]")
    cabecalho = (
        f'{{"formato":{FORMATO},"uf":{linha(uf)},'
        f'"fonte":{linha(FONTE)},"licenca":{linha(LICENCA)},'
        '"camadas":{\n'
    )
    return cabecalho + ",\n".join(blocos) + "\n}}\n"


def contar(por_camada: dict[str, list[dict]]) -> dict[str, int]:
    """Quantos lugares há em cada camada (para o resumo e para a trava)."""
    return {c: len(por_camada.get(c, [])) for c in CAMADAS}


def ler_contagem_anterior(arquivo: Path) -> dict[str, int] | None:
    """A contagem por camada da versão que já está gravada (None se ainda
    não existe ou se o arquivo não puder ser lido)."""
    if not arquivo.exists():
        return None
    try:
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
        return {c: len(dados["camadas"].get(c, [])) for c in CAMADAS}
    except (OSError, ValueError, KeyError, AttributeError):
        return None


def problemas(novo: dict[str, int], anterior: dict[str, int] | None) -> list[str]:
    """A TRAVA: a lista de motivos para NÃO gravar o estado (vazia = ok).

    1) Nenhum posto: todo estado tem posto mapeado. Zero quer dizer que a
       área do estado não foi achada ou que a resposta veio vazia.
    2) Uma camada com mais de 30% a menos do que na versão anterior (só
       para camadas com pelo menos 20 lugares antes): provável resposta
       pela metade. Se a queda for real (uma limpeza no OpenStreetMap,
       por exemplo), dá para gravar com --forcar."""
    motivos = []
    if novo.get("postos", 0) == 0:
        motivos.append("nenhum posto (área do estado não achada ou resposta vazia)")
    if anterior:
        for camada, antes in anterior.items():
            agora = novo.get(camada, 0)
            if antes >= MINIMO_PARA_COMPARAR and agora < antes * (1 - QUEDA_MAXIMA):
                motivos.append(f"{camada} caiu de {antes} para {agora}")
    return motivos


def _tipo_certo(valor: object, tipo: type) -> bool:
    """Diz se [valor] é do [tipo] do contrato.

    Dois cuidados do Python:
      - True e False também contam como int (o bool é "filho" do int). Sem o
        cuidado, "vagas": true passaria como número;
      - lat, lon (float) aceitam número inteiro também: o app lê como "num",
        e o JSON escreve -8.0 e -8 do mesmo jeito para ele."""
    if tipo is bool:
        return isinstance(valor, bool)
    if isinstance(valor, bool):
        return False
    if tipo is float:
        return isinstance(valor, (int, float))
    return isinstance(valor, tipo)


def problemas_de_estrutura(dados: object, uf: str | None = None,
                           maximo: int = 10) -> list[str]:
    """A TRAVA DA ESTRUTURA: confere um arquivo de camadas (já lido do JSON)
    contra o CONTRATO com o app. Devolve os problemas em texto (lista vazia =
    o app sabe ler tudo). No máximo [maximo] linhas, com "… e mais N" no fim,
    para a tela não encher.

    Confere:
      1. o cabeçalho: formato (igual ao FORMATO), uf (a sigla, se for dada),
         fonte e licenca (textos) e camadas (um dicionário);
      2. as camadas: exatamente as de CAMADAS, na mesma ordem;
      3. cada lugar: id, lat e lon presentes; cada campo com o tipo do
         contrato (CAMPOS_DE_TODOS e CAMPOS_EXTRAS da camada); nenhum campo
         fora do contrato (um campo novo de propósito entra primeiro em
         CAMPOS_EXTRAS);
      4. os valores fechados: h24 e loja só aparecem como true, vagas é maior
         que zero, tipo é table ou cushion, o id é n/w/r + número, a lat fica
         entre -90 e 90 e a lon entre -180 e 180.

    Usada antes de gravar (conferir_e_gravar) e pelo comparar_camadas.py."""
    achados: list[str] = []
    if not isinstance(dados, dict):
        return ["o arquivo não é um objeto JSON"]
    if dados.get("formato") != FORMATO or isinstance(dados.get("formato"), bool):
        achados.append(f"formato {dados.get('formato')!r} (o app lê {FORMATO})")
    if uf is not None and dados.get("uf") != uf:
        achados.append(f"uf {dados.get('uf')!r} (esperado {uf!r})")
    for chave in ("fonte", "licenca"):
        if not isinstance(dados.get(chave), str):
            achados.append(f"{chave} ausente ou não é texto")
    camadas = dados.get("camadas")
    if not isinstance(camadas, dict):
        return achados + ["camadas ausente ou não é um objeto"]
    if list(camadas) != list(CAMADAS):
        achados.append(f"camadas {list(camadas)} (esperado {list(CAMADAS)})")

    for camada, itens in camadas.items():
        if camada not in CAMPOS_EXTRAS:
            continue  # já apontada acima
        if not isinstance(itens, list):
            achados.append(f"{camada}: não é uma lista")
            continue
        contrato = {**CAMPOS_DE_TODOS, **CAMPOS_EXTRAS[camada]}
        for lugar in itens:
            if not isinstance(lugar, dict):
                achados.append(f"{camada}: lugar que não é objeto ({lugar!r})")
                continue
            quem = f"{camada} {lugar.get('id', '?')}"
            for campo in CAMPOS_OBRIGATORIOS - lugar.keys():
                achados.append(f"{quem}: sem {campo}")
            for campo, valor in lugar.items():
                tipo = contrato.get(campo)
                if tipo is None:
                    achados.append(f"{quem}: campo fora do contrato {campo!r}")
                elif not _tipo_certo(valor, tipo):
                    achados.append(f"{quem}: {campo} = {valor!r} não é {tipo.__name__}")
                elif campo in SO_VERDADEIRO and valor is not True:
                    achados.append(f"{quem}: {campo} = {valor!r} (só pode ser true)")
                elif campo == "vagas" and valor < 1:
                    achados.append(f"{quem}: vagas = {valor!r}")
                elif campo == "tipo" and valor not in TIPOS_DE_LOMBADA_NO_ARQUIVO:
                    achados.append(f"{quem}: tipo = {valor!r}")
                elif campo == "id" and not _ID_OSM.match(valor):
                    achados.append(f"{quem}: id fora do padrão n/w/r + número")
                elif campo == "lat" and not -90 <= valor <= 90:
                    achados.append(f"{quem}: lat = {valor!r}")
                elif campo == "lon" and not -180 <= valor <= 180:
                    achados.append(f"{quem}: lon = {valor!r}")
    if len(achados) > maximo:
        return achados[:maximo] + [f"… e mais {len(achados) - maximo}"]
    return achados


def gravar(arquivo: Path, conteudo: str) -> None:
    """Grava o arquivo de um jeito seguro: escreve primeiro num .tmp e só
    então troca pelo definitivo. Se o script parar no meio (queda de luz,
    Ctrl+C), o arquivo antigo continua inteiro."""
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    temporario = arquivo.with_suffix(".json.tmp")
    temporario.write_text(conteudo, encoding="utf-8")
    temporario.replace(arquivo)


def gerar_uf(
    uf: str,
    pasta: Path = PASTA_CAMADAS,
    forcar: bool = False,
    baixar: Callable[[str], dict] = baixar_overpass,
    pausa: float = PAUSA_ENTRE_CONSULTAS,
) -> bool:
    """Gera (ou atualiza) o arquivo de UM estado. Devolve True se gravou ou
    se não havia nada novo; False se falhou ou se a trava segurou.

    Passos: uma consulta por camada (com pausa entre elas) → junta e separa
    por camada → conferir_e_gravar (a trava, a estrutura e a gravação).
    [baixar] e [pausa] podem ser trocados nos testes, para rodar sem
    internet e sem esperar."""
    print(f"\n{uf}", flush=True)
    lugares: list[dict] = []
    try:
        for i, camada in enumerate(CAMADAS):
            if i > 0:
                time.sleep(pausa)
            print(f"   {camada}…", flush=True)
            lugares.extend(ler_resposta(baixar(consulta_overpass(uf, camada))))
    except (RuntimeError, ValueError) as erro:
        print(f"   ✗ {uf} não gravado: {erro}", flush=True)
        return False
    return conferir_e_gravar(uf, separar_por_camada(lugares), pasta, forcar)


def conferir_e_gravar(
    uf: str,
    por_camada: dict[str, list[dict]],
    pasta: Path,
    forcar: bool,
) -> bool:
    """A parte final, igual nos dois caminhos (Overpass e Geofabrik).
    Devolve True se gravou ou se não havia nada novo; False se uma das travas
    segurou.

      1. imprime a tabela antes × agora;
      2. a trava das contagens (problemas): sem posto ou queda de mais de
         30% numa camada. O --forcar passa por cima desta;
      3. a trava da estrutura (problemas_de_estrutura): o arquivo tem que
         sair do jeito que o app publicado sabe ler. Esta, nem o --forcar
         passa;
      4. grava (ou avisa que nada mudou)."""
    novo = contar(por_camada)
    arquivo = pasta / f"{uf}.json"
    anterior = ler_contagem_anterior(arquivo)

    print(f"   {'camada':<20}{'antes':>8}{'agora':>8}", flush=True)
    for camada in CAMADAS:
        antes = "-" if anterior is None else anterior.get(camada, 0)
        print(f"   {camada:<20}{antes:>8}{novo[camada]:>8}", flush=True)

    motivos = problemas(novo, anterior)
    if motivos and not forcar:
        for m in motivos:
            print(f"   ✗ trava: {m}", flush=True)
        print(f"   ✗ {uf} não gravado (confira e, se estiver certo, rode com "
              "--forcar)", flush=True)
        return False

    conteudo = montar_texto(uf, por_camada)
    estrutura = problemas_de_estrutura(json.loads(conteudo), uf)
    if estrutura:
        for p in estrutura:
            print(f"   ✗ estrutura: {p}", flush=True)
        print(f"   ✗ {uf} não gravado: o arquivo sairia diferente do que o app "
              "sabe ler (nem o --forcar grava)", flush=True)
        return False

    if arquivo.exists() and arquivo.read_text(encoding="utf-8") == conteudo:
        print(f"   = {uf} sem mudanças", flush=True)
        return True
    gravar(arquivo, conteudo)
    # Tamanho em KB com ponto de milhar, do jeito brasileiro (1.234 KB).
    kb = f"{len(conteudo.encode('utf-8')) / 1024:,.0f}".replace(",", ".")
    print(f"   ✓ {arquivo} gravado ({kb} KB)", flush=True)
    return True


# ---------------------------------------------------------------------------
# O caminho da Geofabrik: um arquivo, todos os estados de uma vez
# ---------------------------------------------------------------------------


def separar_por_estado(
    lugares: list[dict],
    municipios: list[dict],
    ufs: list[str],
    brasil=None,
) -> tuple[dict[str, list[dict]], dict[str, int], dict[str, int]]:
    """Diz de qual ESTADO é cada lugar, pela malha municipal do IBGE (a
    mesma da busca), e separa os lugares dos estados pedidos.

    Para cada lugar, o gerar_busca.municipio_no_brasil:
      - dentro do contorno de um município: o estado dele;
      - fora de todos os contornos, a até 15 km da borda de algum município
        E dentro do contorno do Brasil ([brasil]): o estado do município mais
        perto. É o mirante numa ilhota, o posto num píer (o contorno do IBGE
        é simplificado);
      - até 15 km, mas fora do Brasil: o lado de lá da fronteira (o arquivo
        da Geofabrik traz uma faixa dos países vizinhos: Rivera, Pedro Juan
        Caballero, o lado argentino das Cataratas). Fica de fora (decisão de
        08/12), como no Overpass. Sem o contorno do Brasil, esses e os da
        costa ficam de fora, para não entrar nada de país vizinho;
      - mais longe que isso: fica de fora.

    Devolve:
      - os lugares de cada estado pedido;
      - a contagem geral para a tela: dentro, perto (pelo mais perto),
        outros (de estados não pedidos), vizinho (outro país) e fora;
      - por estado, quantos vieram pelo município mais perto."""
    import gerar_busca as gb  # aqui dentro: o gerar_busca importa este arquivo

    indice = gb.IndiceMunicipios(municipios)
    por_uf: dict[str, list[dict]] = {uf: [] for uf in ufs}
    perto_por_uf = {uf: 0 for uf in ufs}
    contagem = {"dentro": 0, "perto": 0, "outros": 0, "vizinho": 0, "fora": 0}
    for lugar in lugares:
        municipio, situacao = gb.municipio_no_brasil(
            indice, lugar["lat"], lugar["lon"], brasil)
        if municipio is None:
            contagem[situacao] += 1
        elif municipio["uf"] not in por_uf:
            contagem["outros"] += 1
        else:
            contagem[situacao] += 1
            if situacao == "perto":
                perto_por_uf[municipio["uf"]] += 1
            por_uf[municipio["uf"]].append(lugar)
    return por_uf, contagem, perto_por_uf


def gerar_pelo_pbf(
    ufs: list[str],
    pbf: Path,
    pasta: Path = PASTA_CAMADAS,
    forcar: bool = False,
    baixar_ibge: Callable[[str], list[dict]] | None = None,
    extrair: Callable[[Path, list[str]], list[dict]] | None = None,
    contorno: Callable[[Path], object] | None = None,
) -> list[str]:
    """Gera os estados pedidos a partir de UM arquivo .osm.pbf da Geofabrik
    (o Brasil inteiro ou uma região), sem o Overpass. Devolve a lista dos
    estados que falharam (vazia = todos certos).

    Passos (o mesmo molde do gerar_busca.gerar_pelo_pbf):
      1. os municípios do Brasil inteiro (IBGE: 54 pedidos, um ou dois min);
      2. o osmium filtra o arquivo (FILTROS_OSMIUM) e devolve os lugares,
         inclusive os conjuntos que não são área (relacoes_soltas);
      3. ler_resposta classifica cada lugar, igual ao Overpass;
      4. o contorno do Brasil, do mesmo arquivo (contorno_do_brasil);
      5. separar_por_estado diz o estado de cada um e tira os de fora do
         Brasil;
      6. cada estado pedido passa pelo conferir_e_gravar (travas e gravação).

    Se o IBGE ou o osmium falharem, nenhum estado é gravado (a versão
    anterior continua valendo). [baixar_ibge], [extrair] e [contorno] são
    trocados nos testes."""
    import gerar_busca as gb  # aqui dentro: o gerar_busca importa este arquivo

    if baixar_ibge is None:
        baixar_ibge = gb.baixar_municipios
    if extrair is None or contorno is None:
        import fonte_geofabrik as fg

        def extrair_com_conjuntos(arquivo: Path, filtros: list[str]) -> list[dict]:
            return fg.elementos_do_pbf(arquivo, filtros, relacoes_soltas=True)

        extrair = extrair or extrair_com_conjuntos
        contorno = contorno or fg.contorno_do_brasil

    inicio = time.monotonic()
    print(f"\nArquivo: {pbf}", flush=True)
    try:
        print("   municípios do IBGE (os 27 estados, para saber de qual estado "
              "é cada ponto)…", flush=True)
        municipios = gb.baixar_municipios_do_brasil(baixar_ibge)
        print(f"   {len(municipios)} municípios", flush=True)
        lugares = ler_resposta({"elements": extrair(pbf, FILTROS_OSMIUM)})
    except (RuntimeError, ValueError) as erro:
        print(f"   ✗ nada gravado: {erro}", flush=True)
        return list(ufs)
    brasil = contorno(pbf)

    print(f"   {len(lugares)} lugares das camadas no arquivo; separando por "
          "estado…", flush=True)
    por_uf, contagem, perto_por_uf = separar_por_estado(lugares, municipios, ufs, brasil)
    print(f"   {contagem['dentro'] + contagem['perto']} dos estados pedidos "
          f"({contagem['perto']} fora do contorno do IBGE, pelo município mais "
          f"perto), {contagem['outros']} de outros estados, {contagem['vizinho']} "
          f"do outro lado da fronteira, {contagem['fora']} longe de tudo · "
          f"{gb.minutos_desde(inicio)} min até aqui", flush=True)
    if brasil is None and contagem["vizinho"]:
        print(f"   ! sem o contorno do Brasil, os {contagem['vizinho']} lugares "
              "fora dos contornos do IBGE ficaram de fora", flush=True)

    falharam: list[str] = []
    for uf in ufs:
        print(f"\n{uf}", flush=True)
        if perto_por_uf[uf]:
            print(f"   {perto_por_uf[uf]} lugares fora do contorno do IBGE "
                  "(ficaram com o município mais perto, dentro do Brasil)", flush=True)
        if not conferir_e_gravar(uf, separar_por_camada(por_uf[uf]), pasta, forcar):
            falharam.append(uf)
    print(f"\nTempo total: {gb.minutos_desde(inicio)} min", flush=True)
    return falharam


class PedidoParaParar(Exception):
    """Lançada quando o script recebe o sinal SIGTERM (o "Terminado" do
    terminal): o sistema, outro programa ou o GitHub pedindo para parar."""


def _ao_pedirem_para_parar(numero_sinal, quadro) -> None:
    """Chamada pelo Python quando chega o SIGTERM. Vira uma exceção, que o
    principal() pega para explicar o que aconteceu antes de sair."""
    raise PedidoParaParar()


def principal(argumentos: list[str] | None = None) -> int:
    """Lê a linha de comando e gera os estados pedidos. Devolve o código de
    saída: 0 = tudo certo; 1 = algum estado falhou (os outros foram
    gravados mesmo assim). O código 1 é o que faz a tarefa mensal do
    GitHub, no futuro, avisar por e-mail que algo deu errado."""
    leitor = argparse.ArgumentParser(
        description="Gera camadas/UF.json a partir do OpenStreetMap.")
    leitor.add_argument("ufs", nargs="*", help="siglas dos estados (ex.: PE PB)")
    leitor.add_argument("--regiao", choices=sorted(REGIOES),
                        help="os estados de uma região")
    leitor.add_argument("--todos", action="store_true", help="os 27 estados")
    leitor.add_argument("--forcar", action="store_true",
                        help="grava mesmo se a trava apontar queda grande")
    leitor.add_argument("--pasta", type=Path, default=PASTA_CAMADAS,
                        help="onde gravar (padrão: camadas/). Use uma pasta fora "
                             "do repositório para uma rodada de teste.")
    leitor.add_argument("--pbf", type=Path,
                        help="lê de um arquivo .osm.pbf da Geofabrik (Brasil ou "
                             "região) em vez do Overpass. Precisa do osmium.")
    args = leitor.parse_args(argumentos)

    if args.todos:
        ufs = UFS
    elif args.regiao:
        ufs = REGIOES[args.regiao]
    else:
        ufs = [u.upper() for u in args.ufs]
    invalidas = [u for u in ufs if u not in UFS]
    if not ufs or invalidas:
        leitor.error(f"estados inválidos: {invalidas}" if invalidas
                     else "diga os estados (ex.: PE), uma --regiao ou --todos")

    # expanduser: transforma o "~" de "~/camadas_teste" na pasta pessoal.
    pasta = args.pasta.expanduser()

    # Se alguém (ou o sistema) mandar o script parar, avisa direito em vez de
    # sumir com "Terminado". Os estados já gravados continuam inteiros: a
    # gravação é segura (gravar) e o estado em andamento simplesmente não
    # é gravado.
    signal.signal(signal.SIGTERM, _ao_pedirem_para_parar)

    falharam = []
    try:
        if args.pbf:
            # O caminho da Geofabrik: um arquivo, todos os estados de uma vez.
            falharam = gerar_pelo_pbf(ufs, args.pbf.expanduser(), pasta=pasta,
                                      forcar=args.forcar)
        else:
            # O caminho do Overpass: um estado por vez, consulta por consulta.
            for i, uf in enumerate(ufs):
                if i > 0:
                    time.sleep(PAUSA_ENTRE_CONSULTAS)
                if not gerar_uf(uf, pasta=pasta, forcar=args.forcar):
                    falharam.append(uf)
    except (KeyboardInterrupt, PedidoParaParar) as motivo:
        origem = ("Ctrl+C" if isinstance(motivo, KeyboardInterrupt)
                  else "um pedido de fora para parar (sinal SIGTERM)")
        print(f"\n\nInterrompido por {origem}. O estado em andamento não foi "
              "gravado; os anteriores continuam como estavam.")
        return 130

    print()
    if falharam:
        print(f"Falharam: {', '.join(falharam)} (a versão anterior deles "
              "continua valendo).")
        return 1
    if pasta.resolve() == PASTA_CAMADAS.resolve():
        print("Pronto. Agora rode: python3 scripts/atualizar_indice.py")
    else:
        print(f"Pronto (rodada de teste em {pasta}: o índice não muda).")
    return 0


if __name__ == "__main__":
    sys.exit(principal())
