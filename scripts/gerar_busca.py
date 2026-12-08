#!/usr/bin/env python3
"""
scripts/gerar_busca.py

Gera os arquivos busca/UF.json (um por estado) com os LUGARES da busca sem
internet do app Rodando Pelo Mundo (RPM), extraídos do OpenStreetMap pelo
servidor público Overpass:

    cidades, distritos, povoados, localidades, bairros,
    praias, cachoeiras e pontos turísticos.

É o "nível 1" da busca do app (card "Busca em três níveis"): o celular
guarda estes arquivos e acha os lugares enquanto a pessoa digita, mesmo sem
sinal. Postos, oficinas, pedágios, borracharias e mirantes NÃO entram aqui:
eles já estão nas camadas (camadas/UF.json), e o app busca neles também.

O MUNICÍPIO de cada lugar vem do IBGE (a malha municipal oficial, pela API
pública servicodados.ibge.gov.br): o script vê dentro de qual contorno de
município cada ponto cai. É o que diferencia lugares de mesmo nome
("Centro · Caruaru") e diz quais pontos são sedes de município.

DUAS FONTES para os mesmos lugares (o resto do caminho é igual):

  - o arquivo .osm.pbf da Geofabrik, com --pbf (o caminho principal desde
    01/12): o osmium filtra o arquivo no próprio computador, sem fila nem
    servidor público, e o IBGE diz de qual estado é cada ponto (desde 08/12,
    o contorno do Brasil, do mesmo arquivo, tira o lado de lá da
    fronteira). Ver fonte_geofabrik.py;
  - o servidor público Overpass, sem --pbf: seis consultas por estado. Na
    rodada real de PE (01/12), 5 das 6 bateram em 502/504 antes de
    responder, e o estado levou 22,8 min. Fica como reserva.

Uso (sempre a partir da raiz do repositório):

    python3 scripts/gerar_busca.py --todos --pbf ~/osm/brazil-latest.osm.pbf
    python3 scripts/gerar_busca.py --regiao nordeste --pbf ~/osm/nordeste-latest.osm.pbf
    python3 scripts/gerar_busca.py PE --pbf ~/osm/nordeste-latest.osm.pbf --pasta ~/busca_teste
    python3 scripts/gerar_busca.py PE                        # pelo Overpass
    python3 scripts/gerar_busca.py PE --forcar               # grava mesmo com queda grande
    python3 scripts/gerar_busca.py PE --pasta ~/busca_teste  # rodada de teste, fora do repositório

Depois de gerar na pasta busca/, rode o scripts/atualizar_indice.py.

O download do Overpass (servidores, espera de vaga, novas tentativas), a
gravação segura e a lista de estados e regiões vêm do gerar_camadas.py: as
duas pontas funcionam igual e uma correção lá vale aqui também. Daqui são
só o retângulo do estado nas consultas e a rodada extra depois de 2 min
(ESPERA_RODADA_EXTRA). Só usa a biblioteca padrão do Python.
"""

from __future__ import annotations

import argparse
import difflib
import json
import math
import re
import signal
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

# O outro gerador mora na mesma pasta (scripts/). A linha do sys.path garante
# que o Python procure nessa pasta, de onde quer que o script seja chamado.
# "gc" é só um apelido curto.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import gerar_camadas as gc  # noqa: E402 (import depois do sys.path, de propósito)

# ---------------------------------------------------------------------------
# Configuração
# ---------------------------------------------------------------------------

# A versão do formato do arquivo (mesma regra das camadas: só sobe se a
# estrutura mudar de um jeito que o app antigo não consiga ler).
FORMATO = 1

# Pasta padrão dos arquivos: busca/, ao lado de camadas/ e eventos/.
PASTA_BUSCA = gc.RAIZ / "busca"

# A origem dos dados, gravada no arquivo (os lugares são do OpenStreetMap; o
# município de cada um, do IBGE).
FONTE = "© colaboradores do OpenStreetMap; municípios: IBGE"

# --- IBGE ---
# O código de cada estado no IBGE (os dois primeiros dígitos do código de
# todo município dele: Recife é 2611606, PE é 26).
UF_CODIGO_IBGE = {
    "RO": 11, "AC": 12, "AM": 13, "RR": 14, "PA": 15, "AP": 16, "TO": 17,
    "MA": 21, "PI": 22, "CE": 23, "RN": 24, "PB": 25, "PE": 26, "AL": 27,
    "SE": 28, "BA": 29, "MG": 31, "ES": 32, "RJ": 33, "SP": 35, "PR": 41,
    "SC": 42, "RS": 43, "MS": 50, "MT": 51, "GO": 52, "DF": 53,
}
# A lista de municípios do estado (código e nome).
URL_MUNICIPIOS = "https://servicodados.ibge.gov.br/api/v1/localidades/estados/{uf}/municipios"
# O contorno dos municípios do estado (a "malha"), em GeoJSON. Qualidade
# intermediária: contorno simplificado, bem mais leve que o completo e
# preciso o bastante para dizer em qual município um ponto está.
URL_MALHA = "https://servicodados.ibge.gov.br/api/v3/malhas/estados/{codigo}"
PARAMETROS_MALHA = {
    "intrarregiao": "municipio",
    "qualidade": "intermediaria",
    "formato": "application/vnd.geo+json",
}
# O caminho de volta: os dois primeiros dígitos do código do município → a
# sigla do estado (26 → PE). É o dicionário de cima com chave e valor
# trocados.
UF_POR_CODIGO = {codigo: uf for uf, codigo in UF_CODIGO_IBGE.items()}
# Tentativas, espera entre elas e tempo máximo de cada pedido ao IBGE.
TENTATIVAS_IBGE = 3
ESPERA_IBGE = 10
TEMPO_IBGE = 90
# Ponto que não cai em nenhum contorno (uma praia no limite do mar, uma
# ilhota): fica com o município de borda mais perto, até esta distância.
# Mais longe que isso, fica sem município.
MAX_KM_FORA = 15.0
# A GRADE do índice de municípios: o mapa é dividido em quadrados de 0,5°
# (uns 55 km), e cada quadrado guarda a lista dos municípios que passam por
# ele. Para achar o município de um ponto, o script só olha os municípios do
# quadrado do ponto, e não os 5.570 do Brasil (ver IndiceMunicipios).
TAMANHO_CELULA = 0.5

# SEDE COM OUTRO NOME: município do IBGE sem nenhum lugar com o nome dele.
# Se algum distrito do município tiver um nome PARECIDO (pelo menos 80% igual,
# sem acento e sem maiúscula), ele é a sede escrita de outro jeito: em PE,
# "São Caetano" no OpenStreetMap, "São Caitano" no IBGE.
SEMELHANCA_MINIMA = 0.8

# Os GRUPOS do arquivo, na ordem em que aparecem nele. O nome do grupo já diz
# o tipo do lugar, então cada lugar não precisa repetir um campo "tipo"
# (economiza bytes em dezenas de milhares de linhas).
GRUPOS = [
    "cidades",      # SEDES de município, conferidas pelo IBGE (ver separar_sedes
                    # e completar_sedes)
    "distritos",    # vilas, sedes de distrito e cidades que não são sede
    "povoados",     # povoados rurais (place=hamlet)
    "localidades",  # lugar com nome e sem população (place=locality)
    "bairros",      # place=suburb, quarter ou neighbourhood
    "praias",       # natural=beach
    "cachoeiras",   # waterway=waterfall
    "turismo",      # tourism=attraction, museum, theme_park ou zoo
]

# Qual valor de place=* vai para qual grupo, na PRIMEIRA separação. Depois,
# com o município de cada ponto em mãos, o separar_sedes() acerta cidades e
# distritos: no OpenStreetMap, Porto de Galinhas (distrito de Ipojuca) está
# como town, e algumas sedes pequenas estão como village.
# Ficam de fora de propósito: isolated_dwelling e farm (casa ou sítio
# isolado: milhares, e quase nunca é destino de passeio) e island (fora do
# combinado do card; dá para incluir depois, se fizer falta).
PLACE_PARA_GRUPO = {
    "city": "cidades",
    "town": "cidades",
    "village": "distritos",
    "hamlet": "povoados",
    "locality": "localidades",
    "suburb": "bairros",
    "quarter": "bairros",
    "neighbourhood": "bairros",
}

# Os valores de tourism=* que contam como ponto turístico.
TURISMO = {"attraction", "museum", "theme_park", "zoo"}

# Os grupos que guardam a população (quando o OpenStreetMap tem), para o app
# pôr a cidade grande antes da pequena com o mesmo começo de nome.
GRUPOS_COM_POPULACAO = {"cidades", "distritos"}


def _filtros(chave: str, valores: list[str]) -> list[str]:
    """Um filtro EXATO por valor, todos exigindo nome:
    _filtros("place", ["city", "town"]) →
        ['nwr["place"="city"]["name"]', 'nwr["place"="town"]["name"]']"""
    return [f'nwr["{chave}"="{valor}"]["name"]' for valor in valores]


# As consultas ao Overpass: SEIS por estado (as camadas fazem sete). Cada
# filtro já exige nome (["name"]): lugar sem nome não tem como ser buscado.
#   - nwr = node, way ou relation (ponto, área ou conjunto). Praias costumam
#     ser áreas; cidades, pontos.
#
# Por que seis consultas pequenas, e não uma ou duas grandes: nas rodadas
# reais de PE (22/11), as consultas grandes passaram do limite ou chegaram
# perto dele. Praias, cachoeiras e turismo juntas deram HTTP 504 e tempo
# esgotado em todos os servidores; os lugares habitados juntos (os oito
# valores de place) levaram 164 s, com o servidor desistindo em 180 s.
# Separadas, cada uma é leve, e se uma falhar a tela mostra qual foi.
#
# Filtros EXATOS, um por valor (["place"="city"], ["place"="town"]...), e não
# um padrão (["place"~"^(city|town|...)$"]). Com o padrão, o servidor confere
# TUDO o que tem a etiqueta (no caso do tourism: hotéis, pousadas, placas,
# obras de arte...) para ver quem combina; com o valor exato, ele vai direto
# ao índice daquele valor. Na segunda rodada de PE (22/11), a consulta de
# turismo com padrão falhou em todos os servidores, nas duas voltas.
CONSULTAS: dict[str, list[str]] = {
    "cidades e vilas": _filtros("place", ["city", "town", "village"]),
    "povoados e localidades": _filtros("place", ["hamlet", "locality"]),
    "bairros": _filtros("place", ["suburb", "quarter", "neighbourhood"]),
    "praias": _filtros("natural", ["beach"]),
    "cachoeiras": _filtros("waterway", ["waterfall"]),
    "turismo": _filtros("tourism", sorted(TURISMO)),
}

# Os MESMOS lugares das CONSULTAS acima, escritos para o osmium, quando a
# fonte é o arquivo da Geofabrik (--pbf). "nwr/place=city,town,..." = ponto,
# área ou conjunto com place igual a um desses valores. O osmium não sabe
# exigir o nome junto; quem descarta os sem nome é o classificar().
FILTROS_OSMIUM = [
    "nwr/place=" + ",".join(sorted(PLACE_PARA_GRUPO)),
    "nwr/natural=beach",
    "nwr/waterway=waterfall",
    "nwr/tourism=" + ",".join(sorted(TURISMO)),
]

# O RETÂNGULO DO ESTADO, tirado dos contornos do IBGE, vai em todos os
# filtros, além da área do estado: (area.uf)(sul,oeste,norte,leste). O
# servidor começa pelo índice espacial e só confere a área nos pontos que já
# estão dentro do retângulo. A folga (0,1°, uns 11 km para cada lado) cobre
# o contorno simplificado do IBGE e as praias e ilhotas desenhadas um pouco
# para dentro do mar: quem decide de verdade o que é do estado continua
# sendo a área.
FOLGA_RETANGULO = 0.1

# Se a consulta falhar em todos os servidores, nas duas voltas do
# gerar_camadas (queda da internet de casa, servidores com 502/504), o script
# espera 2 min e tenta UMA rodada a mais antes de desistir do estado. Na
# rodada de 22/11, a internet caiu no meio ("Temporary failure in name
# resolution"), e as duas voltas se gastaram em segundos.
ESPERA_RODADA_EXTRA = 120

# Dois lugares do MESMO grupo, com o MESMO nome e a menos de 3 km um do
# outro, são o mesmo lugar desenhado duas vezes (uma cidade como ponto e como
# área). Fica um só. Nas praias vale mais: mesmo nome no mesmo município é a
# mesma praia, a qualquer distância (no PE, Serrambi veio em três pedaços,
# a até 10 km um do outro).
RAIO_REPETIDO_KM = 3.0
GRUPOS_REPETIDO_POR_MUNICIPIO = {"praias"}

# O raio médio da Terra, para as distâncias.
RAIO_TERRA_KM = 6371.0


# ---------------------------------------------------------------------------
# Regras: etiquetas do OpenStreetMap → grupo e campos
# ---------------------------------------------------------------------------


def classificar(tags: dict) -> str | None:
    """Diz em qual grupo um lugar entra, pelas etiquetas dele (None = em
    nenhum).

    A ordem dos testes decide os casos com mais de uma etiqueta:
      1) place (menos locality): um povoado que também é ponto turístico
         continua povoado, porque é o nome do lugar habitado que a pessoa
         procura para ir;
      2) praia, cachoeira e turismo;
      3) locality por último: um ponto com natural=beach e place=locality é
         mais útil como praia.
    Sem nome, nunca entra."""
    if not gc.texto(tags, "name"):
        return None
    place = tags.get("place")
    if place in PLACE_PARA_GRUPO and place != "locality":
        return PLACE_PARA_GRUPO[place]
    if tags.get("natural") == "beach":
        return "praias"
    if tags.get("waterway") == "waterfall":
        return "cachoeiras"
    if tags.get("tourism") in TURISMO:
        return "turismo"
    if place == "locality":
        return "localidades"
    return None


def populacao(valor: str | None) -> int | None:
    """Lê a população do jeito que aparece no OpenStreetMap: "1488920",
    "1.488.920" ou "1,488,920" → 1488920. Devolve None para o resto
    ("cerca de 2 mil", "2010: 1500"...) e para zero.

    Diferente do numero() das camadas: lá "850.5" é meio metro a mais; aqui
    o ponto é separador de milhar (o jeito brasileiro de escrever)."""
    if not valor:
        return None
    v = valor.strip().replace(" ", "")
    if re.fullmatch(r"\d+", v):
        n = int(v)
    elif re.fullmatch(r"\d{1,3}([.,]\d{3})+", v):
        n = int(re.sub(r"[.,]", "", v))
    else:
        return None
    return n if n > 0 else None


def nome_normalizado(nome: str) -> str:
    """O nome em minúsculas, sem acentos e com um espaço só entre as
    palavras: "São  José" → "sao jose". Serve para achar os repetidos
    (o arquivo guarda o nome original, com acentos).

    unicodedata.normalize("NFD") separa a letra do acento ("ã" vira "a" +
    "~"); os acentos soltos são da categoria "Mn" e são jogados fora."""
    sem_acento = "".join(
        c for c in unicodedata.normalize("NFD", nome)
        if unicodedata.category(c) != "Mn"
    )
    return " ".join(sem_acento.lower().split())


def distancia_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distância aproximada em km entre dois pontos.

    Usa a conta "plana" (equirretangular): a diferença de longitude é
    encolhida pelo cosseno da latitude, porque os meridianos se aproximam
    longe do Equador. Para distâncias de poucas dezenas de km (a borda de
    município mais perto, juntar repetidos) o erro é desprezível, e a conta é
    bem mais leve que a fórmula completa (haversine)."""
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    y = math.radians(lat2 - lat1)
    return RAIO_TERRA_KM * math.hypot(x, y)


# ---------------------------------------------------------------------------
# Overpass: a consulta e a leitura da resposta
# ---------------------------------------------------------------------------


def consulta_overpass(
    uf: str,
    filtros: list[str],
    retangulo: tuple[float, float, float, float] | None = None,
) -> str:
    """Monta a pergunta ao Overpass para UMA consulta de UM estado, no mesmo
    molde das camadas (ver gc.consulta_overpass):

      [out:json][timeout:180]    resposta em JSON; o servidor desiste em 180 s
      area["ISO3166-2"="BR-PE"]  a área do estado
      .uf out ids;               devolve a própria área: prova de que o
                                 servidor achou o estado
      ( ... (area.uf)(s,o,n,l); ) os filtros, só dentro do estado e do
                                 retângulo dele (quando houver retângulo)
      out center tags qt;        etiquetas e, das áreas, o ponto central

    [retangulo] vem de retangulo_do_estado(), já na ordem que o Overpass
    pede: (sul, oeste, norte, leste)."""
    caixa = ""
    if retangulo is not None:
        # :.4f = 4 casas decimais (uns 10 m), o bastante para um retângulo
        # com 11 km de folga.
        caixa = "(" + ",".join(f"{v:.4f}" for v in retangulo) + ")"
    linhas = "\n".join(f"  {f}(area.uf){caixa};" for f in filtros)
    return (
        f"[out:json][timeout:{gc.TEMPO_SERVIDOR}];\n"
        f'area["ISO3166-2"="BR-{uf}"]->.uf;\n'
        ".uf out ids;\n"
        f"(\n{linhas}\n);\n"
        "out center tags qt;"
    )


def baixar_com_rodada_extra(
    consulta: str,
    baixar: Callable[[str], dict] = gc.baixar_overpass,
    espera: float = ESPERA_RODADA_EXTRA,
) -> dict:
    """Pede a consulta ao Overpass e, se todos os servidores falharem (o
    baixar lança RuntimeError depois das duas voltas), espera [espera]
    segundos e tenta UMA rodada a mais. Se falhar de novo, o RuntimeError
    sobe e o estado não é gravado.

    A segunda chamada fica fora do try de propósito: se ela também falhar,
    o erro dela sobe sozinho, sem precisar de um "raise" no fim."""
    try:
        return baixar(consulta)
    except RuntimeError as erro:
        print(f"      {erro}", flush=True)
        print(f"      esperando {espera / 60:.0f} min para uma rodada a mais…",
              flush=True)
        time.sleep(espera)
        return baixar(consulta)


def ler_resposta(json_resposta: dict) -> list[dict]:
    """Transforma a resposta do Overpass na lista de lugares.

    Cada lugar sai assim (só o que existir):
        {"_grupo": "cidades", "id": "n123", "lat": -8.05, "lon": -34.88,
         "nome": "Recife", "pop": 1488920}
    A chave "_grupo" é interna (sai na hora de gravar).

    - id, lat e lon seguem a regra das camadas (letra do tipo + número; 5
      casas, cerca de 1 m; área vira o ponto central);
    - "pop" só nos grupos de GRUPOS_COM_POPULACAO;
    - lugar sem posição, sem nome ou de nenhum grupo fica de fora.

    Resposta com aviso de erro no meio (o "remark") veio PELA METADE: lança
    ValueError, para nada disso ser gravado."""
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
        fonte = el if el.get("type") == "node" else el.get("center")
        if not isinstance(fonte, dict):
            continue
        lat, lon = fonte.get("lat"), fonte.get("lon")
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            continue
        grupo = classificar(tags)
        if grupo is None:
            continue
        letra = {"node": "n", "way": "w"}.get(el.get("type"), "r")
        lugar = {
            "_grupo": grupo,
            "id": f"{letra}{el['id']}",
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "nome": gc.texto(tags, "name"),
        }
        if grupo in GRUPOS_COM_POPULACAO:
            if (pop := populacao(gc.texto(tags, "population"))) is not None:
                lugar["pop"] = pop
        lugares.append(lugar)
    return lugares


# ---------------------------------------------------------------------------
# IBGE: os municípios do estado (nome e contorno)
# ---------------------------------------------------------------------------


def baixar_json(url: str) -> object:
    """Baixa um endereço do IBGE e devolve o JSON já lido. Tenta
    TENTATIVAS_IBGE vezes, com ESPERA_IBGE segundos entre elas; se todas
    falharem, lança RuntimeError (o estado não é gravado e a versão anterior
    continua valendo, como nas falhas do Overpass)."""
    ultimo_erro = ""
    for tentativa in range(1, TENTATIVAS_IBGE + 1):
        pedido = urllib.request.Request(url, headers={"User-Agent": gc.IDENTIFICACAO})
        try:
            with urllib.request.urlopen(pedido, timeout=TEMPO_IBGE) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as erro:
            ultimo_erro = f"HTTP {erro.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as erro:
            ultimo_erro = str(erro)
        except json.JSONDecodeError:
            ultimo_erro = "resposta que não é JSON"
        if tentativa < TENTATIVAS_IBGE:
            print(f"      IBGE falhou ({ultimo_erro}); tentando de novo em "
                  f"{ESPERA_IBGE} s", flush=True)
            time.sleep(ESPERA_IBGE)
    raise RuntimeError(f"IBGE indisponível: {ultimo_erro}")


def poligonos_da_geometria(geometria: object) -> list[list[list[tuple[float, float]]]]:
    """Transforma a geometria GeoJSON de um município numa lista de
    polígonos. Cada polígono é uma lista de anéis: o primeiro é o contorno de
    fora, os outros são buracos (um município dentro do outro). Cada anel é
    uma lista de pontos (lon, lat). No GeoJSON a ordem é sempre longitude
    primeiro.

    "Polygon" é um polígono só; "MultiPolygon" são vários (um município com
    ilhas, por exemplo)."""
    if not isinstance(geometria, dict):
        return []
    tipo, coords = geometria.get("type"), geometria.get("coordinates")
    if tipo == "Polygon":
        lista = [coords]
    elif tipo == "MultiPolygon":
        lista = coords
    else:
        return []
    return [[[(float(p[0]), float(p[1])) for p in anel] for anel in poligono]
            for poligono in lista]


def ler_municipios(lista: object, malha: object) -> list[dict]:
    """Junta as duas respostas do IBGE numa lista de municípios:

        {"codigo": "2611606", "nome": "Recife", "uf": "PE",
         "bbox": (oeste, sul, leste, norte),
         "poligonos": [...]}

    A "uf" sai dos dois primeiros dígitos do código (26 → PE); código
    estranho fica com None.

    - lista: [{"id": 2611606, "nome": "Recife", ...}, ...] (a lista do estado)
    - malha: GeoJSON FeatureCollection; cada feição traz o código do
      município em properties.codarea e o contorno em geometry.

    O bbox (o retângulo em volta do município) serve de atalho: um ponto
    fora do retângulo nem precisa da conta completa.

    Se o formato não for o esperado, lança RuntimeError dizendo o que veio:
    o IBGE pode mudar a API, e a mensagem mostra o que ajustar."""
    if not isinstance(lista, list) or not lista:
        raise RuntimeError("IBGE: a lista de municípios veio vazia")
    nomes = {str(m["id"]): m["nome"] for m in lista
             if isinstance(m, dict) and "id" in m and "nome" in m}
    if not isinstance(malha, dict) or malha.get("type") != "FeatureCollection":
        tipo = malha.get("type") if isinstance(malha, dict) else type(malha).__name__
        raise RuntimeError(f"IBGE: a malha não veio em GeoJSON (type={tipo})")

    municipios = []
    for feicao in malha.get("features", []):
        propriedades = feicao.get("properties") or {}
        codigo = str(propriedades.get("codarea", ""))
        if codigo not in nomes:
            raise RuntimeError(
                "IBGE: feição da malha sem código conhecido (propriedades: "
                f"{sorted(propriedades)}, codarea={codigo!r})")
        poligonos = poligonos_da_geometria(feicao.get("geometry"))
        pontos = [p for poligono in poligonos for p in poligono[0]]
        if not pontos:
            continue
        lons = [p[0] for p in pontos]
        lats = [p[1] for p in pontos]
        municipios.append({
            "codigo": codigo,
            "nome": nomes[codigo],
            "uf": UF_POR_CODIGO.get(int(codigo[:2])) if codigo[:2].isdigit() else None,
            "bbox": (min(lons), min(lats), max(lons), max(lats)),
            "poligonos": poligonos,
        })
    if not municipios:
        raise RuntimeError("IBGE: a malha veio sem nenhum município")
    return municipios


def baixar_municipios(uf: str) -> list[dict]:
    """Os municípios de UM estado, do IBGE: a lista (nomes) e a malha
    (contornos). São dois pedidos por estado, bem mais leves que as consultas
    ao Overpass."""
    lista = baixar_json(URL_MUNICIPIOS.format(uf=uf))
    # urlencode monta o "?intrarregiao=municipio&..." e troca o "+" do
    # formato por "%2B" (sem isso, o "+" viraria um espaço no endereço).
    endereco = (URL_MALHA.format(codigo=UF_CODIGO_IBGE[uf]) + "?"
                + urllib.parse.urlencode(PARAMETROS_MALHA))
    malha = baixar_json(endereco)
    return ler_municipios(lista, malha)


def retangulo_do_estado(municipios: list[dict]) -> tuple[float, float, float, float]:
    """O retângulo em volta do estado inteiro, juntando os retângulos de
    todos os municípios, com FOLGA_RETANGULO para cada lado.

    Devolve na ordem que o Overpass pede: (sul, oeste, norte, leste). Os
    retângulos dos municípios estão na ordem do GeoJSON (oeste, sul, leste,
    norte), por isso a troca. Em PE, Fernando de Noronha estica o retângulo
    até o meio do oceano: não tem problema, a área do estado continua
    filtrando."""
    oeste = min(m["bbox"][0] for m in municipios) - FOLGA_RETANGULO
    sul = min(m["bbox"][1] for m in municipios) - FOLGA_RETANGULO
    leste = max(m["bbox"][2] for m in municipios) + FOLGA_RETANGULO
    norte = max(m["bbox"][3] for m in municipios) + FOLGA_RETANGULO
    return (round(sul, 4), round(oeste, 4), round(norte, 4), round(leste, 4))


def ponto_no_anel(lon: float, lat: float, anel: list[tuple[float, float]]) -> bool:
    """Diz se o ponto está dentro de um anel (contorno fechado), pela regra
    do "raio": traça uma linha do ponto para a direita e conta quantas vezes
    ela cruza o contorno. Número ímpar de cruzamentos = dentro.

    Para cada lado do contorno (do ponto j ao ponto i): se o lado passa pela
    altura (latitude) do ponto, calcula em que longitude ele cruza essa
    altura; se o cruzamento fica à direita do ponto, conta."""
    dentro = False
    j = len(anel) - 1
    for i in range(len(anel)):
        lon_i, lat_i = anel[i]
        lon_j, lat_j = anel[j]
        if (lat_i > lat) != (lat_j > lat):
            lon_corte = lon_i + (lat - lat_i) * (lon_j - lon_i) / (lat_j - lat_i)
            if lon < lon_corte:
                dentro = not dentro
        j = i
    return dentro


def ponto_no_municipio(lon: float, lat: float, municipio: dict) -> bool:
    """Dentro do município = dentro do contorno de fora de algum polígono
    dele e fora de todos os buracos desse polígono. Antes da conta, o atalho
    do retângulo (bbox)."""
    oeste, sul, leste, norte = municipio["bbox"]
    if not (oeste <= lon <= leste and sul <= lat <= norte):
        return False
    for poligono in municipio["poligonos"]:
        fora, buracos = poligono[0], poligono[1:]
        if ponto_no_anel(lon, lat, fora) and not any(
                ponto_no_anel(lon, lat, b) for b in buracos):
            return True
    return False


def _celula(valor: float) -> int:
    """O número da faixa de 0,5° onde a latitude ou longitude cai
    (math.floor arredonda para baixo, também nos negativos: -8,2 → faixa -17)."""
    return math.floor(valor / TAMANHO_CELULA)


class IndiceMunicipios:
    """Acha em qual município cai um ponto, rápido o bastante para o Brasil
    inteiro (5.570 municípios e centenas de milhares de lugares).

    Na montagem, cada município entra em todos os quadrados de 0,5° que o
    retângulo dele toca (como um groupby ao contrário: um município, vários
    quadrados). Na busca, o ponto só é conferido contra os municípios do
    quadrado dele, em vez de contra todos.

    Serve aos dois jeitos de gerar: com o Overpass (só os municípios de um
    estado) e com o arquivo da Geofabrik (os do Brasil inteiro, para saber
    também de qual ESTADO é cada ponto)."""

    def __init__(self, municipios: list[dict]):
        self.celulas: dict[tuple[int, int], list[dict]] = {}
        for m in municipios:
            oeste, sul, leste, norte = m["bbox"]
            for cx in range(_celula(oeste), _celula(leste) + 1):
                for cy in range(_celula(sul), _celula(norte) + 1):
                    self.celulas.setdefault((cx, cy), []).append(m)

    def _vizinhos(self, lat: float, lon: float, folga: float) -> list[dict]:
        """Os municípios dos quadrados que tocam o ponto com [folga] graus
        para cada lado, sem repetir (o mesmo município aparece em vários
        quadrados). O dicionário pelo código tira os repetidos e mantém a
        ordem em que apareceram."""
        achados: dict[str, dict] = {}
        for cx in range(_celula(lon - folga), _celula(lon + folga) + 1):
            for cy in range(_celula(lat - folga), _celula(lat + folga) + 1):
                for m in self.celulas.get((cx, cy), []):
                    achados.setdefault(m["codigo"], m)
        return list(achados.values())

    def achar(self, lat: float, lon: float) -> dict | None:
        """O município (o dicionário inteiro, com nome e uf) onde o ponto cai.

        Se não cair em nenhum (uma praia desenhada um pouco dentro do mar, já
        que o contorno é simplificado; uma ilhota), fica com o município cuja
        borda está mais perto, até MAX_KM_FORA. Mais longe que isso: None.
        Ver localizar, que diz também qual dos dois casos foi."""
        return self.localizar(lat, lon)[0]

    def localizar(self, lat: float, lon: float) -> tuple[dict | None, bool]:
        """O município do ponto e se ele está DENTRO do contorno (True) ou só
        PERTO dele (False: o mais perto, até MAX_KM_FORA). Mais longe que
        isso: (None, False).

        A borda mais perto só é procurada nos municípios a até 0,2° (uns
        22 km) do ponto, e só nos vértices do contorno de fora: com o
        contorno intermediário do IBGE, o erro é pequeno perto dos 15 km."""
        for m in self._vizinhos(lat, lon, 0.0):
            if ponto_no_municipio(lon, lat, m):
                return m, True

        melhor, menor = None, MAX_KM_FORA
        folga = 0.2
        for m in self._vizinhos(lat, lon, folga):
            oeste, sul, leste, norte = m["bbox"]
            if not (oeste - folga <= lon <= leste + folga
                    and sul - folga <= lat <= norte + folga):
                continue
            for poligono in m["poligonos"]:
                for v_lon, v_lat in poligono[0]:
                    d = distancia_km(lat, lon, v_lat, v_lon)
                    if d < menor:
                        melhor, menor = m, d
        return melhor, False


def municipio_no_brasil(indice: IndiceMunicipios, lat: float, lon: float,
                        brasil) -> tuple[dict | None, str]:
    """O município de um ponto do arquivo da Geofabrik, tirando o que é de
    país vizinho. Usado pelas camadas e pela busca (decisão de 08/12).

    Devolve (município, situação):
      - (m, "dentro"): dentro do contorno de um município do IBGE;
      - (m, "perto"): fora dos contornos, até 15 km de um município, e dentro
        do contorno do Brasil no OpenStreetMap ([brasil]: o mar territorial,
        uma ilhota, um píer, uma praia na beira do mar);
      - (None, "vizinho"): até 15 km de um município, mas fora do Brasil (o
        lado de lá da fronteira, como Rivera ou Pedro Juan Caballero). Sem o
        contorno do Brasil ([brasil] None), todo ponto "perto" vira
        "vizinho": na dúvida, fica de fora;
      - (None, "fora"): mais de 15 km de qualquer município.

    [brasil] é um fonte_geofabrik.Contorno (qualquer coisa com contem(lat,
    lon) serve, como nos testes)."""
    municipio, dentro = indice.localizar(lat, lon)
    if municipio is None:
        return None, "fora"
    if dentro:
        return municipio, "dentro"
    if brasil is not None and brasil.contem(lat, lon):
        return municipio, "perto"
    return None, "vizinho"


# ---------------------------------------------------------------------------
# Arrumar: município, sedes, repetidos e ordem
# ---------------------------------------------------------------------------


def separar_por_grupo(lugares: list[dict]) -> dict[str, list[dict]]:
    """Junta os lugares das seis consultas num dicionário grupo → lista,
    sem o mesmo id duas vezes (um lugar com place e tourism aparece em duas
    consultas, mas o classificar() manda os dois para o mesmo grupo)."""
    por_grupo: dict[str, dict[str, dict]] = {g: {} for g in GRUPOS}
    for lugar in lugares:
        grupo = lugar["_grupo"]
        # As chaves que começam com "_" são internas (o grupo) e não vão
        # para o arquivo.
        limpo = {k: v for k, v in lugar.items() if not k.startswith("_")}
        por_grupo[grupo][limpo["id"]] = limpo
    return {g: list(itens.values()) for g, itens in por_grupo.items()}


def marcar_municipios(por_grupo: dict[str, list[dict]], municipios: list[dict]) -> int:
    """Põe em cada lugar o campo "municipio" (o nome, do IBGE). Altera as
    listas no lugar e devolve quantos ficaram sem município (para o resumo
    da tela)."""
    indice = IndiceMunicipios(municipios)
    sem_municipio = 0
    for itens in por_grupo.values():
        for item in itens:
            m = indice.achar(item["lat"], item["lon"])
            if m is None:
                sem_municipio += 1
            else:
                item["municipio"] = m["nome"]
    return sem_municipio


def prioridade_de_sede(item: dict) -> tuple[int, int]:
    """Quando há mais de um candidato a sede no mesmo município, qual fica.

    Primeiro o PONTO (n), depois a área (w), por último o conjunto (r): o
    conjunto com place=* costuma ser o contorno do município inteiro, e o
    centro dele cai no meio do território, longe da cidade (Passa Sete/RS,
    Rafard/SP: 4 a 9 km). Entre dois do mesmo tipo, o de número menor, que
    é o mais antigo no OpenStreetMap (Cacoal/RO: o ponto original está na
    cidade; o mais novo, a 37 km, é um erro de mapeamento)."""
    tipo = {"n": 0, "w": 1, "r": 2}.get(item["id"][0], 3)
    return (tipo, int(item["id"][1:]))


def separar_sedes(por_grupo: dict[str, list[dict]]) -> list[str]:
    """Acerta os grupos cidades e distritos pelo IBGE: CIDADE é o lugar
    (city, town ou village) cujo nome é o do município onde ele está, ou
    seja, a sede. O resto vai para distritos.

    Exemplos do PE: Porto de Galinhas (town no OpenStreetMap, distrito de
    Ipojuca) vira distrito; uma sede pequena marcada como village vira
    cidade. Nome escrito diferente do IBGE (sem acento, "do" no lugar de
    "de") não casa, e a sede fica para o completar_sedes.

    UMA sede por município: se houver mais de um candidato, fica o da
    prioridade_de_sede, e os outros são DESCARTADOS (não viram distrito,
    porque são a mesma cidade desenhada de novo, num lugar pior). Devolve a
    lista dos descartados para a tela, com a distância até a sede que
    ficou, para quem quiser corrigir no OpenStreetMap."""
    candidatos: dict[str, list[dict]] = {}
    distritos = []
    for item in por_grupo["cidades"] + por_grupo["distritos"]:
        municipio = item.get("municipio")
        if municipio and nome_normalizado(item["nome"]) == nome_normalizado(municipio):
            candidatos.setdefault(municipio, []).append(item)
        else:
            distritos.append(item)

    cidades, descartados = [], []
    for municipio, itens in candidatos.items():
        itens.sort(key=prioridade_de_sede)
        sede = itens[0]
        cidades.append(sede)
        for outro in itens[1:]:
            km = distancia_km(sede["lat"], sede["lon"], outro["lat"], outro["lon"])
            km_texto = f"{km:.1f}".replace(".", ",")
            descartados.append(f"{municipio} ({outro['id']}, a {km_texto} km "
                               f"da sede {sede['id']})")
    por_grupo["cidades"], por_grupo["distritos"] = cidades, distritos
    return descartados


def semelhanca(a: str, b: str) -> float:
    """Quanto dois nomes se parecem, de 0 a 1, sem acento e sem maiúscula.
    O SequenceMatcher (biblioteca padrão, difflib) conta os pedaços em comum:
    "sao caetano" × "sao caitano" dá 0,91; "sao caitano" × "tapiraim", 0,21."""
    return difflib.SequenceMatcher(None, nome_normalizado(a), nome_normalizado(b)).ratio()


def completar_sedes(por_grupo: dict[str, list[dict]], municipios: list[dict]) -> dict:
    """Cria a CIDADE dos municípios do IBGE que ficaram sem sede achada pelo
    nome (depois do separar_sedes). Altera por_grupo["cidades"] no lugar.

    Para cada município sem sede, procura nos distritos DELE:
      1. um nome parecido (SEMELHANCA_MINIMA): é a sede escrita de outro
         jeito. PE: "São Caetano" (OpenStreetMap) = São Caitano (IBGE);
      2. se não houver, o distrito com mais população: é a vila principal
         com outro nome. PE: Vila dos Remédios, em Fernando de Noronha;
      3. se não houver nenhum com população, o município fica sem cidade e
         aparece na lista da tela (escolher um ponto qualquer seria pior).

    A cidade nova tem o NOME OFICIAL do IBGE, a posição (e a população, se
    houver) do distrito escolhido, e o id "m" + código do IBGE (m2605459):
    não é um id do OpenStreetMap, mas é fixo de um mês para o outro. O
    distrito escolhido continua nos distritos, então os dois nomes acham o
    lugar no app.

    Devolve as listas para o resumo da tela: pelo_nome, pelo_maior e
    sem_sede."""
    achadas = {nome_normalizado(c["nome"]) for c in por_grupo["cidades"]}
    resumo: dict[str, list[str]] = {"pelo_nome": [], "pelo_maior": [], "sem_sede": []}
    # A ordem fixa (pelo id) garante que, num empate, o escolhido seja
    # sempre o mesmo.
    distritos = sorted(por_grupo["distritos"], key=gc.chave_ordem)
    for m in municipios:
        if nome_normalizado(m["nome"]) in achadas:
            continue
        candidatos = [d for d in distritos if d.get("municipio") == m["nome"]]
        parecido = max(candidatos, key=lambda d: semelhanca(m["nome"], d["nome"]),
                       default=None)
        com_populacao = [d for d in candidatos if "pop" in d]
        if parecido and semelhanca(m["nome"], parecido["nome"]) >= SEMELHANCA_MINIMA:
            escolhido = parecido
            resumo["pelo_nome"].append(f"{m['nome']} (no OpenStreetMap: {parecido['nome']})")
        elif com_populacao:
            escolhido = max(com_populacao, key=lambda d: d["pop"])
            resumo["pelo_maior"].append(f"{m['nome']} (em {escolhido['nome']})")
        else:
            resumo["sem_sede"].append(m["nome"])
            continue
        cidade = {"id": f"m{m['codigo']}", "lat": escolhido["lat"],
                  "lon": escolhido["lon"], "nome": m["nome"]}
        if "pop" in escolhido:
            cidade["pop"] = escolhido["pop"]
        por_grupo["cidades"].append(cidade)
        achadas.add(nome_normalizado(m["nome"]))
    return resumo


def remover_repetidos(itens: list[dict], por_municipio: bool = False) -> list[dict]:
    """Tira os repetidos de UM grupo: mesmo nome (sem acento e sem
    maiúscula) e a menos de RAIO_REPETIDO_KM de um que já ficou. Com
    [por_municipio] (as praias), basta o mesmo nome no mesmo município, a
    qualquer distância.

    Quem fica é o primeiro pela ordem fixa do id (ponto antes de conjunto
    antes de área, e o número menor primeiro), para o resultado ser sempre o
    mesmo de um mês para o outro. Dois "Centro" de cidades diferentes ficam
    os dois.

    Passos: agrupa por nome normalizado (como um groupby); dentro de cada
    nome, percorre na ordem fixa e só guarda quem não repete nenhum dos já
    guardados."""
    por_nome: dict[str, list[dict]] = {}
    for item in sorted(itens, key=gc.chave_ordem):
        por_nome.setdefault(nome_normalizado(item["nome"]), []).append(item)

    def repete(a: dict, b: dict) -> bool:
        if por_municipio and a.get("municipio") and a.get("municipio") == b.get("municipio"):
            return True
        return distancia_km(a["lat"], a["lon"], b["lat"], b["lon"]) < RAIO_REPETIDO_KM

    ficam = []
    for mesmos in por_nome.values():
        guardados: list[dict] = []
        for item in mesmos:
            if not any(repete(item, g) for g in guardados):
                guardados.append(item)
        ficam.extend(guardados)
    return ficam


def arrumar(
    lugares: list[dict],
    municipios: list[dict],
    marcar: bool = True,
) -> tuple[dict[str, list[dict]], dict]:
    """Todos os passos de arrumação, na ordem:

      1. separa por grupo;
      2. marca o município de cada lugar (IBGE). Com marcar=False, pula: os
         lugares já chegam com o "municipio" (o caminho da Geofabrik marca
         o Brasil inteiro de uma vez, para separar os estados);
      3. acerta cidades × distritos pelas sedes (uma por município);
      4. cria a cidade dos municípios sem sede achada pelo nome;
      5. tira os repetidos de cada grupo;
      6. nas cidades, apaga o "municipio" (é o próprio nome: economiza bytes);
      7. ordena pelo id (ordem fixa = mesmo conteúdo, mesmo arquivo).

    Devolve os grupos e um resumo para a tela: quantos municípios o IBGE
    tem no estado, quantas sedes foram achadas pelo nome, quantos lugares
    ficaram sem município e as listas do completar_sedes."""
    por_grupo = separar_por_grupo(lugares)
    sem_municipio = marcar_municipios(por_grupo, municipios) if marcar else 0
    repetidas = separar_sedes(por_grupo)
    sedes_pelo_nome = len({nome_normalizado(c["nome"]) for c in por_grupo["cidades"]})
    completadas = completar_sedes(por_grupo, municipios)
    por_grupo = {
        g: remover_repetidos(itens, por_municipio=g in GRUPOS_REPETIDO_POR_MUNICIPIO)
        for g, itens in por_grupo.items()
    }
    for cidade in por_grupo["cidades"]:
        cidade.pop("municipio", None)
    resumo = {
        "municipios": len(municipios),
        "sedes": sedes_pelo_nome,
        "sem_municipio": sem_municipio,
        **completadas,  # pelo_nome, pelo_maior e sem_sede
        "sedes_repetidas": repetidas,
    }
    return {g: sorted(itens, key=gc.chave_ordem) for g, itens in por_grupo.items()}, resumo


# ---------------------------------------------------------------------------
# Montar, conferir e gravar o arquivo do estado
# ---------------------------------------------------------------------------


def montar_texto(uf: str, por_grupo: dict[str, list[dict]]) -> str:
    """Escreve o conteúdo do arquivo do estado, no mesmo estilo das camadas:
    JSON com UM LUGAR POR LINHA (a comparação de um mês para o outro no
    GitHub mostra só o que entrou e saiu) e sem data dentro.

        {"formato":1,"uf":"PE","fonte":"…","licenca":"…","lugares":{
        "cidades":[
        {"id":"n123","lat":-8.05,"lon":-34.88,"nome":"Recife","pop":1488920},
        …
        ],
        "distritos":[
        {"id":"n456","lat":-8.50,"lon":-35.00,"nome":"Porto de Galinhas",
         "municipio":"Ipojuca"},
        …
        }}"""
    def linha(obj) -> str:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))

    blocos = []
    for grupo in GRUPOS:
        itens = por_grupo.get(grupo, [])
        if itens:
            corpo = ",\n".join(linha(i) for i in itens)
            blocos.append(f"{linha(grupo)}:[\n{corpo}\n]")
        else:
            blocos.append(f"{linha(grupo)}:[]")
    cabecalho = (
        f'{{"formato":{FORMATO},"uf":{linha(uf)},'
        f'"fonte":{linha(FONTE)},"licenca":{linha(gc.LICENCA)},'
        '"lugares":{\n'
    )
    return cabecalho + ",\n".join(blocos) + "\n}}\n"


def contar(por_grupo: dict[str, list[dict]]) -> dict[str, int]:
    """Quantos lugares há em cada grupo (para o resumo e para a trava)."""
    return {g: len(por_grupo.get(g, [])) for g in GRUPOS}


def ler_contagem_anterior(arquivo: Path) -> dict[str, int] | None:
    """A contagem por grupo da versão já gravada (None se não existe ou não
    pode ser lida)."""
    if not arquivo.exists():
        return None
    try:
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
        return {g: len(dados["lugares"].get(g, [])) for g in GRUPOS}
    except (OSError, ValueError, KeyError, AttributeError):
        return None


def problemas(novo: dict[str, int], anterior: dict[str, int] | None) -> list[str]:
    """A TRAVA (a mesma ideia das camadas): os motivos para NÃO gravar.

    1) Nenhuma cidade: todo estado tem sede de município mapeada. Zero quer
       dizer área do estado não achada ou resposta vazia.
    2) Um grupo com mais de 30% a menos que na versão anterior (só para
       grupos com 20 ou mais lugares antes): provável resposta pela metade.
       Se a queda for real, grave com --forcar."""
    motivos = []
    if novo.get("cidades", 0) == 0:
        motivos.append("nenhuma cidade (área do estado não achada ou resposta vazia)")
    if anterior:
        for grupo, antes in anterior.items():
            agora = novo.get(grupo, 0)
            if antes >= gc.MINIMO_PARA_COMPARAR and agora < antes * (1 - gc.QUEDA_MAXIMA):
                motivos.append(f"{grupo} caiu de {antes} para {agora}")
    return motivos


def kb(n_bytes: int) -> str:
    """Bytes em KB com ponto de milhar, do jeito brasileiro (1.234 KB)."""
    return f"{n_bytes / 1024:,.0f}".replace(",", ".")


def gerar_uf(
    uf: str,
    pasta: Path = PASTA_BUSCA,
    forcar: bool = False,
    baixar: Callable[[str], dict] = gc.baixar_overpass,
    pausa: float = gc.PAUSA_ENTRE_CONSULTAS,
    baixar_ibge: Callable[[str], list[dict]] = baixar_municipios,
    espera_extra: float = ESPERA_RODADA_EXTRA,
) -> int | None:
    """Gera (ou atualiza) o arquivo de UM estado.

    Devolve o tamanho do arquivo em bytes (gravado agora ou já igual ao que
    estava), ou None se falhou ou se a trava segurou. O tamanho serve para o
    total no fim da rodada.

    Passos: os municípios do IBGE (primeiro, porque é rápido: se o IBGE
    estiver fora, nem gasta as consultas do Overpass) → o retângulo do
    estado → as seis consultas (com pausa entre elas e uma rodada extra se
    todos os servidores falharem) → arruma (município, sedes, repetidos,
    ordem) → confere com a versão anterior (a trava) → grava → imprime o
    resumo e quanto tempo o estado levou.
    [baixar], [pausa], [baixar_ibge] e [espera_extra] são trocados nos
    testes, para rodar sem internet e sem esperar."""
    print(f"\n{uf}", flush=True)
    # time.monotonic() é um relógio que só anda para a frente (não muda se o
    # relógio do computador for acertado no meio): serve para medir tempo.
    inicio = time.monotonic()
    lugares: list[dict] = []
    try:
        print("   municípios do IBGE…", flush=True)
        municipios = baixar_ibge(uf)
        retangulo = retangulo_do_estado(municipios)
        print(f"   {len(municipios)} municípios; retângulo do estado "
              f"(sul, oeste, norte, leste): {retangulo}", flush=True)
        for i, (nome_consulta, filtros) in enumerate(CONSULTAS.items()):
            if i > 0:
                time.sleep(pausa)
            print(f"   {nome_consulta}…", flush=True)
            consulta = consulta_overpass(uf, filtros, retangulo)
            resposta = baixar_com_rodada_extra(consulta, baixar, espera_extra)
            lugares.extend(ler_resposta(resposta))
    except (RuntimeError, ValueError) as erro:
        print(f"   ✗ {uf} não gravado: {erro}", flush=True)
        return None
    print(f"   consultas de {uf} concluídas em {minutos_desde(inicio)} min", flush=True)

    por_grupo, resumo = arrumar(lugares, municipios)
    return conferir_e_gravar(uf, por_grupo, resumo, pasta, forcar)


def minutos_desde(inicio: float) -> str:
    """Os minutos passados desde [inicio] (um time.monotonic()), com uma
    casa e vírgula: "22,8"."""
    return f"{(time.monotonic() - inicio) / 60:.1f}".replace(".", ",")


def conferir_e_gravar(
    uf: str,
    por_grupo: dict[str, list[dict]],
    resumo: dict,
    pasta: Path,
    forcar: bool,
) -> int | None:
    """A parte final, igual nos dois caminhos (Overpass e Geofabrik):
    imprime a tabela antes × agora e o resumo do IBGE, confere com a versão
    anterior (a trava) e grava. Devolve o tamanho em bytes, ou None se a
    trava segurou."""
    novo = contar(por_grupo)
    arquivo = pasta / f"{uf}.json"
    anterior = ler_contagem_anterior(arquivo)

    print(f"   {'grupo':<14}{'antes':>8}{'agora':>8}", flush=True)
    for grupo in GRUPOS:
        antes = "-" if anterior is None else anterior.get(grupo, 0)
        print(f"   {grupo:<14}{antes:>8}{novo[grupo]:>8}", flush=True)
    print(f"   IBGE: {resumo['sedes']} sedes achadas pelo nome de "
          f"{resumo['municipios']} municípios · {resumo['sem_municipio']} "
          "lugares sem município", flush=True)
    for texto in resumo.get("pelo_nome", []):
        print(f"   + sede pelo nome parecido: {texto}", flush=True)
    for texto in resumo.get("pelo_maior", []):
        print(f"   + sede no lugar mais populoso: {texto}", flush=True)
    for texto in resumo.get("sedes_repetidas", []):
        print(f"   - sede repetida descartada: {texto}", flush=True)
    if resumo.get("sem_sede"):
        print(f"   ! sem sede (nenhum distrito com população): "
              f"{', '.join(resumo['sem_sede'])}", flush=True)

    motivos = problemas(novo, anterior)
    if motivos and not forcar:
        for m in motivos:
            print(f"   ✗ trava: {m}", flush=True)
        print(f"   ✗ {uf} não gravado (confira e, se estiver certo, rode com "
              "--forcar)", flush=True)
        return None

    conteudo = montar_texto(uf, por_grupo)
    tamanho = len(conteudo.encode("utf-8"))
    if arquivo.exists() and arquivo.read_text(encoding="utf-8") == conteudo:
        print(f"   = {uf} sem mudanças ({kb(tamanho)} KB)", flush=True)
        return tamanho
    gc.gravar(arquivo, conteudo)
    print(f"   ✓ {arquivo} gravado ({kb(tamanho)} KB)", flush=True)
    return tamanho


def baixar_municipios_do_brasil(
    baixar_ibge: Callable[[str], list[dict]] = baixar_municipios,
) -> list[dict]:
    """Os municípios dos 27 estados (54 pedidos ao IBGE, um ou dois minutos).

    Mesmo gerando só PE, o caminho da Geofabrik precisa de todos: o arquivo
    da região traz uma faixa dos estados vizinhos, e é o contorno deles que
    diz que um ponto na divisa é da Paraíba, e não de Pernambuco."""
    municipios: list[dict] = []
    for uf in gc.UFS:
        municipios.extend(baixar_ibge(uf))
    return municipios


def gerar_pelo_pbf(
    ufs: list[str],
    pbf: Path,
    pasta: Path = PASTA_BUSCA,
    forcar: bool = False,
    baixar_ibge: Callable[[str], list[dict]] = baixar_municipios,
    extrair: Callable[[Path, list[str]], list[dict]] | None = None,
    contorno: Callable[[Path], object] | None = None,
) -> tuple[list[str], int]:
    """Gera os estados pedidos a partir de UM arquivo .osm.pbf da Geofabrik
    (o Brasil inteiro ou uma região), sem o Overpass.

    Passos:
      1. os municípios do Brasil inteiro (IBGE) e o índice deles;
      2. o osmium filtra o arquivo e devolve os lugares (fonte_geofabrik);
      3. o contorno do Brasil, do mesmo arquivo (fonte_geofabrik.
         contorno_do_brasil);
      4. cada lugar ganha o município e o estado (municipio_no_brasil); os de
         outros estados ficam de fora, e os fora do Brasil também: mais de
         15 km de qualquer município, ou do outro lado da fronteira (desde
         08/12, um bairro de Rivera não vira mais "Santana do Livramento");
      5. cada estado pedido segue o mesmo caminho do Overpass: arruma, trava
         e grava (conferir_e_gravar).

    Devolve (estados que falharam, total de bytes). Se o IBGE ou o osmium
    falharem, nenhum estado é gravado. [baixar_ibge], [extrair] e
    [contorno] são trocados nos testes."""
    if extrair is None or contorno is None:
        import fonte_geofabrik as fg  # mora na mesma pasta (scripts/)
        extrair = extrair or fg.elementos_do_pbf
        contorno = contorno or fg.contorno_do_brasil
    inicio = time.monotonic()
    print(f"\nArquivo: {pbf}", flush=True)
    try:
        print("   municípios do IBGE (os 27 estados, para saber de qual estado "
              "é cada ponto)…", flush=True)
        municipios = baixar_municipios_do_brasil(baixar_ibge)
        print(f"   {len(municipios)} municípios", flush=True)
        lugares = ler_resposta({"elements": extrair(pbf, FILTROS_OSMIUM)})
    except (RuntimeError, ValueError) as erro:
        print(f"   ✗ nada gravado: {erro}", flush=True)
        return list(ufs), 0
    brasil = contorno(pbf)

    indice = IndiceMunicipios(municipios)
    por_uf: dict[str, list[dict]] = {uf: [] for uf in ufs}
    contagem = {"dentro": 0, "perto": 0, "outros": 0, "vizinho": 0, "fora": 0}
    for lugar in lugares:
        m, situacao = municipio_no_brasil(indice, lugar["lat"], lugar["lon"], brasil)
        if m is None:
            contagem[situacao] += 1
        elif m["uf"] in por_uf:
            contagem[situacao] += 1
            lugar["municipio"] = m["nome"]
            por_uf[m["uf"]].append(lugar)
        else:
            contagem["outros"] += 1
    print(f"   {len(lugares)} lugares com nome no arquivo: "
          f"{contagem['dentro'] + contagem['perto']} dos estados pedidos "
          f"({contagem['perto']} pelo município mais perto), "
          f"{contagem['outros']} de outros estados, {contagem['vizinho']} do "
          f"outro lado da fronteira, {contagem['fora']} longe de tudo", flush=True)
    if brasil is None and contagem["vizinho"]:
        print(f"   ! sem o contorno do Brasil, os {contagem['vizinho']} lugares "
              "fora dos contornos do IBGE ficaram de fora", flush=True)

    falharam: list[str] = []
    total = 0
    for uf in ufs:
        print(f"\n{uf}", flush=True)
        municipios_uf = [m for m in municipios if m["uf"] == uf]
        por_grupo, resumo = arrumar(por_uf[uf], municipios_uf, marcar=False)
        tamanho = conferir_e_gravar(uf, por_grupo, resumo, pasta, forcar)
        if tamanho is None:
            falharam.append(uf)
        else:
            total += tamanho
    print(f"\nTempo total: {minutos_desde(inicio)} min", flush=True)
    return falharam, total


def principal(argumentos: list[str] | None = None) -> int:
    """Lê a linha de comando e gera os estados pedidos. Devolve o código de
    saída: 0 = tudo certo; 1 = algum estado falhou (os outros foram
    gravados mesmo assim; é o 1 que faz a tarefa mensal mandar e-mail);
    130 = interrompido."""
    leitor = argparse.ArgumentParser(
        description="Gera busca/UF.json a partir do OpenStreetMap.")
    leitor.add_argument("ufs", nargs="*", help="siglas dos estados (ex.: PE PB)")
    leitor.add_argument("--regiao", choices=sorted(gc.REGIOES),
                        help="os estados de uma região")
    leitor.add_argument("--todos", action="store_true", help="os 27 estados")
    leitor.add_argument("--forcar", action="store_true",
                        help="grava mesmo se a trava apontar queda grande")
    leitor.add_argument("--pasta", type=Path, default=PASTA_BUSCA,
                        help="onde gravar (padrão: busca/). Use uma pasta fora "
                             "do repositório para uma rodada de teste.")
    leitor.add_argument("--pbf", type=Path,
                        help="lê de um arquivo .osm.pbf da Geofabrik (Brasil ou "
                             "região) em vez do Overpass. Precisa do osmium.")
    args = leitor.parse_args(argumentos)

    if args.todos:
        ufs = gc.UFS
    elif args.regiao:
        ufs = gc.REGIOES[args.regiao]
    else:
        ufs = [u.upper() for u in args.ufs]
    invalidas = [u for u in ufs if u not in gc.UFS]
    if not ufs or invalidas:
        leitor.error(f"estados inválidos: {invalidas}" if invalidas
                     else "diga os estados (ex.: PE), uma --regiao ou --todos")

    # expanduser: transforma o "~" de "~/busca_teste" na pasta pessoal.
    pasta = args.pasta.expanduser()

    # Pedido de parar (SIGTERM) vira exceção, como nas camadas.
    signal.signal(signal.SIGTERM, gc._ao_pedirem_para_parar)

    falharam = []
    total = 0
    try:
        if args.pbf:
            # O caminho da Geofabrik: um arquivo, todos os estados de uma vez.
            falharam, total = gerar_pelo_pbf(ufs, args.pbf.expanduser(),
                                             pasta=pasta, forcar=args.forcar)
        else:
            # O caminho do Overpass: um estado por vez, consulta por consulta.
            for i, uf in enumerate(ufs):
                if i > 0:
                    time.sleep(gc.PAUSA_ENTRE_CONSULTAS)
                tamanho = gerar_uf(uf, pasta=pasta, forcar=args.forcar)
                if tamanho is None:
                    falharam.append(uf)
                else:
                    total += tamanho
    except (KeyboardInterrupt, gc.PedidoParaParar) as motivo:
        origem = ("Ctrl+C" if isinstance(motivo, KeyboardInterrupt)
                  else "um pedido de fora para parar (sinal SIGTERM)")
        print(f"\n\nInterrompido por {origem}. O estado em andamento não foi "
              "gravado; os anteriores continuam como estavam.")
        return 130

    print(f"\nTotal desta rodada: {kb(total)} KB "
          f"({len(ufs) - len(falharam)} de {len(ufs)} estados).")
    if falharam:
        print(f"Falharam: {', '.join(falharam)} (a versão anterior deles "
              "continua valendo).")
        return 1
    if pasta.resolve() == PASTA_BUSCA.resolve():
        print("Pronto. Agora rode: python3 scripts/atualizar_indice.py")
    else:
        print(f"Pronto (rodada de teste em {pasta}: o índice não muda).")
    return 0


if __name__ == "__main__":
    sys.exit(principal())
