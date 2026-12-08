#!/usr/bin/env python3
"""
scripts/fonte_geofabrik.py

Lê lugares do OpenStreetMap a partir de um arquivo .osm.pbf, em vez de
perguntar aos servidores públicos do Overpass.

Os arquivos .osm.pbf são os extratos que a Geofabrik publica todo dia, de
graça, sob a mesma licença do OpenStreetMap (ODbL):

    Brasil inteiro:  https://download.geofabrik.de/south-america/brazil-latest.osm.pbf
    Uma região:      https://download.geofabrik.de/south-america/brazil/nordeste-latest.osm.pbf
                     (também centro-oeste, norte, sudeste e sul)

Por que: na rodada real de PE pelo Overpass (01/12), cinco das seis
consultas bateram em erro 502/504 antes de responder, e o estado levou
22,8 min. Com o arquivo no computador (ou no GitHub), não há fila nem
servidor sobrecarregado: o trabalho é local e leva minutos.

O trabalho pesado é do programa osmium (osmium-tool), instalado à parte:

    Fedora:                          sudo dnf install osmium-tool
    Ubuntu (e o GitHub Actions):     sudo apt-get install osmium-tool

São dois comandos, os dois numa pasta temporária que some no fim:

    1. osmium tags-filter: do arquivo grande, fica só o que interessa (por
       exemplo, tudo com place=city,town,...). O arquivo filtrado é pequeno;
    2. osmium export: transforma o filtrado em GeoJSON, uma feição por linha
       (geojsonseq), já com a forma de cada área montada.

Depois, o Python lê as linhas e devolve os elementos NO MESMO FORMATO da
resposta do Overpass ("type", "id", "tags" e "lat"/"lon" nos pontos ou
"center" nas áreas). Assim, o resto do gerador (ler_resposta, classificar,
município, trava, gravação) funciona igual para as duas fontes.

CONJUNTOS QUE NÃO SÃO ÁREA (opcional, relacoes_soltas=True; as camadas usam):
o osmium export só monta conjuntos (relations) do tipo multipolygon ou
boundary. Um posto desenhado como type=site (o terreno e a loja juntos), por
exemplo, sai do export sem nada, e o Overpass o entregava com o centro. Para
não perder esses, um terceiro passo lê o arquivo filtrado em texto (osmium
cat no formato OPL) e calcula o centro de cada conjunto pelos membros dele
(ver relacoes_sem_area).

Só usa a biblioteca padrão do Python (o osmium é chamado como programa).
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

# O nome do programa. Fica numa constante para os testes poderem trocar.
OSMIUM = "osmium"

# --- O contorno do Brasil (ver contorno_do_brasil) ---
# O país pela etiqueta oficial do OpenStreetMap (código ISO de 2 letras). O
# osmium procura pelas duas formas em que a etiqueta aparece.
PAIS = "BR"
# A altura de cada faixa do índice do contorno, em graus de latitude (uns
# 5,5 km): ver Contorno.
FAIXA_CONTORNO = 0.05
# A conferência do contorno montado: Brasília tem que estar dentro, e o
# retângulo tem que ir de Roraima ao Chuí e do Acre ao litoral. Um contorno
# que falhe nisso veio quebrado e não é usado.
BRASILIA = (-15.7939, -47.8828)
RETANGULO_MINIMO = {"oeste": -73.5, "sul": -33.5, "leste": -35.0, "norte": 5.0}

# O geojsonseq do osmium começa cada linha com o caractere "separador de
# registro" (RS, código 30, que aparece como ^^ no terminal). Ele é tirado
# antes de ler o JSON.
SEPARADOR = "\x1e"

# Como avisar quando o osmium não está instalado.
COMO_INSTALAR = ("instale o osmium-tool (Fedora: sudo dnf install osmium-tool; "
                 "Ubuntu: sudo apt-get install osmium-tool)")


def conferir_osmium() -> str:
    """Confere se o osmium está instalado e devolve a versão dele (a
    primeira linha do "osmium --version"). Sem o osmium, lança RuntimeError
    explicando como instalar.

    shutil.which procura o programa nas pastas do PATH, como o "which" do
    terminal: devolve o caminho ou None."""
    if shutil.which(OSMIUM) is None:
        raise RuntimeError(f"o programa osmium não foi encontrado: {COMO_INSTALAR}")
    saida = _rodar(["--version"])
    return saida.splitlines()[0] if saida else "osmium"


def _rodar(argumentos: list[str]) -> str:
    """Roda o osmium com os argumentos dados e devolve o que ele escreveu.

    subprocess.run executa um programa do sistema como se fosse no
    terminal; capture_output=True guarda a saída em vez de jogar na tela, e
    check=True transforma um erro do programa em exceção. Essa exceção vira
    RuntimeError com o fim da mensagem do osmium, para o gerador tratar como
    qualquer outra falha (o estado não é gravado)."""
    try:
        resultado = subprocess.run([OSMIUM, *argumentos], capture_output=True,
                                   text=True, check=True)
    except FileNotFoundError as erro:
        raise RuntimeError(f"o programa osmium não foi encontrado: {COMO_INSTALAR}") from erro
    except subprocess.CalledProcessError as erro:
        mensagem = (erro.stderr or erro.stdout or "").strip()[-500:]
        raise RuntimeError(f"osmium {argumentos[0]} falhou: {mensagem}") from erro
    return resultado.stdout.strip()


def centro(coordenadas: object) -> tuple[float, float] | None:
    """O centro do retângulo (bbox) de qualquer geometria GeoJSON, como
    (lat, lon). Para um ponto, é o próprio ponto. É o mesmo critério do
    "out center" do Overpass, então uma área sai no mesmo lugar pelas duas
    fontes.

    As coordenadas do GeoJSON são listas dentro de listas (ponto: [lon, lat];
    linha: [[lon, lat], ...]; polígono: [[[lon, lat], ...]]; multipolígono:
    mais um nível). Em vez de tratar cada tipo, a função desce por todas as
    listas com uma pilha e guarda o menor e o maior valor de cada eixo.
    Sem nenhum par: None."""
    oeste = sul = float("inf")
    leste = norte = float("-inf")
    pilha = [coordenadas]
    while pilha:
        item = pilha.pop()
        if not isinstance(item, list) or not item:
            continue
        if isinstance(item[0], (int, float)) and len(item) >= 2:
            lon, lat = float(item[0]), float(item[1])
            oeste, leste = min(oeste, lon), max(leste, lon)
            sul, norte = min(sul, lat), max(norte, lat)
        else:
            pilha.extend(item)
    if oeste == float("inf"):
        return None
    return ((sul + norte) / 2, (oeste + leste) / 2)


def ler_elementos(caminho: Path) -> list[dict]:
    """Lê o geojsonseq do osmium export e devolve os elementos no formato
    do Overpass:

        ponto:  {"type": "node", "id": 1, "tags": {...}, "lat": .., "lon": ..}
        área:   {"type": "way", "id": 2, "tags": {...},
                 "center": {"lat": .., "lon": ..}}

    O tipo e o número vêm das propriedades "@type" e "@id" (o export é
    rodado com --attributes type,id). Uma área fechada sai duas vezes do
    osmium (como linha e como polígono, com o mesmo retângulo): fica a
    primeira. Linha estragada ou sem tipo/número é pulada."""
    vistos: set[tuple[str, int]] = set()
    elementos: list[dict] = []
    with open(caminho, encoding="utf-8") as arquivo:
        for linha in arquivo:
            linha = linha.strip(" \t\r\n" + SEPARADOR)
            if not linha:
                continue
            try:
                feicao = json.loads(linha)
            except json.JSONDecodeError:
                continue
            propriedades = dict(feicao.get("properties") or {})
            tipo = propriedades.pop("@type", None)
            numero = propriedades.pop("@id", None)
            if tipo not in ("node", "way", "relation") or not isinstance(numero, int):
                continue
            if (tipo, numero) in vistos:
                continue
            posicao = centro((feicao.get("geometry") or {}).get("coordinates"))
            if posicao is None:
                continue
            vistos.add((tipo, numero))
            elemento = {"type": tipo, "id": numero,
                        "tags": {k: str(v) for k, v in propriedades.items()}}
            if tipo == "node":
                elemento["lat"], elemento["lon"] = posicao
            else:
                elemento["center"] = {"lat": posicao[0], "lon": posicao[1]}
            elementos.append(elemento)
    return elementos


# ---------------------------------------------------------------------------
# Conjuntos que não são área (type=site e parecidos), pelo formato OPL
# ---------------------------------------------------------------------------
#
# O OPL é o formato de TEXTO do osmium: um objeto por linha, campos separados
# por espaço, cada campo começando com uma letra que diz o que ele é:
#
#   n12 v1 dV c0 t i0 u Tamenity=fuel x-35.4 y-8.4      ponto: x = lon, y = lat
#   w102 v1 dV c0 t i0 u T Nn13,n14,n15                 via: N = os pontos dela
#   r200 v1 dV c0 t i0 u Ttype=site,name=Posto%20%A Mn12@,w102@outer
#                                                       conjunto: M = os membros
#
# Espaço, vírgula, "=" e "@" de dentro dos nomes vêm codificados (%20% é o
# espaço), então dá para separar os campos pelo espaço e as etiquetas pela
# vírgula sem medo.


def _decodificar_opl(texto: str) -> str:
    """Desfaz a codificação do OPL: cada %código% (o código Unicode do
    caractere, em hexadecimal) volta a ser o caractere. Ex.: "Posto%20%A" →
    "Posto A"; "%25%" → "%".

    re.sub com uma função: para cada pedaço que casa com o padrão, chama a
    função e põe o que ela devolver no lugar (chr(0x20) é o espaço)."""
    return re.sub(r"%([0-9a-fA-F]+)%", lambda m: chr(int(m.group(1), 16)), texto)


def _linha_opl(linha: str) -> tuple[str, int, dict[str, str]] | None:
    """Uma linha do OPL → (letra do tipo, número, campos por letra).

    Ex.: "r200 v1 dV c0 t i0 u Ttype=site Mn12@,w102@" →
         ("r", 200, {"v": "1", "d": "V", ..., "T": "type=site", "M": "n12@,w102@"})
    Linha que não começa com n, w ou r + número: None."""
    partes = linha.split()
    if not partes or partes[0][:1] not in ("n", "w", "r") or not partes[0][1:].isdigit():
        return None
    return partes[0][0], int(partes[0][1:]), {p[0]: p[1:] for p in partes[1:]}


def _etiquetas_opl(texto: str) -> dict[str, str]:
    """O campo T do OPL → as etiquetas. Ex.: "amenity=fuel,name=Posto%20%A"
    → {"amenity": "fuel", "name": "Posto A"}."""
    etiquetas = {}
    for par in texto.split(","):
        if "=" in par:
            chave, valor = par.split("=", 1)
            etiquetas[_decodificar_opl(chave)] = _decodificar_opl(valor)
    return etiquetas


def _membros_opl(texto: str) -> list[tuple[str, int]]:
    """O campo M (membros de um conjunto) → [(letra, número)].
    Ex.: "n12@,w102@outer" → [("n", 12), ("w", 102)]. O papel (depois do @)
    não interessa aqui."""
    membros = []
    for membro in texto.split(","):
        ref = membro.split("@", 1)[0]
        if ref[:1] in ("n", "w", "r") and ref[1:].isdigit():
            membros.append((ref[0], int(ref[1:])))
    return membros


def centros_pelos_membros(linhas_opl) -> dict[int, tuple[float, float]]:
    """De linhas OPL com os conjuntos, as vias e os pontos que eles usam, o
    centro (lat, lon) de cada conjunto, pelo retângulo de todos os pontos dos
    membros: o mesmo critério do "out center" do Overpass.

    Um membro que é outro conjunto também conta (o Overpass desce nele):
    a função "pontos" desce pelos conjuntos de dentro, com o "vistos" para
    nunca entrar em volta infinita (A dentro de B dentro de A). Conjunto sem
    nenhum ponto com posição fica de fora."""
    posicoes: dict[int, list[float]] = {}
    vias: dict[int, list[int]] = {}
    membros: dict[int, list[tuple[str, int]]] = {}
    for item in linhas_opl:
        if (lida := _linha_opl(item)) is None:
            continue
        tipo, numero, campos = lida
        if tipo == "n":
            try:
                posicoes[numero] = [float(campos["x"]), float(campos["y"])]
            except (KeyError, ValueError):
                continue  # ponto sem posição
        elif tipo == "w":
            vias[numero] = [ref for letra, ref in _membros_opl(campos.get("N", ""))
                            if letra == "n"]
        else:
            membros[numero] = _membros_opl(campos.get("M", ""))

    def pontos(conjunto: int, vistos: set[int]) -> list[list[float]]:
        vistos.add(conjunto)
        achados = []
        for letra, ref in membros.get(conjunto, []):
            if letra == "n" and ref in posicoes:
                achados.append(posicoes[ref])
            elif letra == "w":
                achados.extend(posicoes[p] for p in vias.get(ref, []) if p in posicoes)
            elif letra == "r" and ref not in vistos:
                achados.extend(pontos(ref, vistos))
        return achados

    centros = {}
    for conjunto in membros:
        if (posicao := centro(pontos(conjunto, set()))) is not None:
            centros[conjunto] = posicao
    return centros


def relacoes_sem_area(filtrado: Path, ja_lidas: set[int], temporaria: Path) -> list[dict]:
    """Os conjuntos (relations) COM etiquetas que o osmium export não montou
    como área, no formato do Overpass ({"type": "relation", "id", "tags",
    "center"}).

    Passos, todos no arquivo filtrado (pequeno):
      1. osmium cat -t relation: só os conjuntos, em OPL. Ficam os que têm
         etiquetas e que não estão em [ja_lidas] (os números que o export já
         trouxe);
      2. osmium getid -r: esses conjuntos e tudo o que eles usam (os membros
         e os pontos das vias), em OPL;
      3. centros_pelos_membros calcula o centro de cada um.

    O tags-filter já guarda os membros dos conjuntos que passam no filtro,
    então eles estão no arquivo filtrado."""
    so_conjuntos = temporaria / "conjuntos.opl"
    _rodar(["cat", str(filtrado), "-t", "relation", "-f", "opl",
            "-o", str(so_conjuntos), "--overwrite"])
    etiquetas: dict[int, dict[str, str]] = {}
    with open(so_conjuntos, encoding="utf-8") as arquivo:
        for linha in arquivo:
            lida = _linha_opl(linha)
            if lida is None or lida[1] in ja_lidas:
                continue
            if tags := _etiquetas_opl(lida[2].get("T", "")):
                etiquetas[lida[1]] = tags
    if not etiquetas:
        return []

    # O getid lê os números de um arquivo, um por linha, com a letra do tipo
    # na frente ("r200"); -r traz junto tudo o que eles usam.
    lista = temporaria / "conjuntos.txt"
    lista.write_text("".join(f"r{n}\n" for n in sorted(etiquetas)), encoding="utf-8")
    com_membros = temporaria / "conjuntos_e_membros.opl"
    _rodar(["getid", str(filtrado), "-i", str(lista), "-r", "-f", "opl",
            "-o", str(com_membros), "--overwrite"])
    with open(com_membros, encoding="utf-8") as arquivo:
        centros = centros_pelos_membros(arquivo)

    return [
        {"type": "relation", "id": n, "tags": etiquetas[n],
         "center": {"lat": centros[n][0], "lon": centros[n][1]}}
        for n in sorted(etiquetas) if n in centros
    ]


def elementos_do_pbf(pbf: Path, filtros: list[str],
                     relacoes_soltas: bool = False) -> list[dict]:
    """Do arquivo .osm.pbf, os elementos que passam nos [filtros] do osmium
    (ex.: ["nwr/place=city,town", "nwr/natural=beach"]), no formato do
    Overpass.

    Com [relacoes_soltas] (as camadas usam; a busca não), entram também os
    conjuntos que não são área, pelo centro dos membros (relacoes_sem_area).

    Lança RuntimeError se o arquivo não existir, se o osmium não estiver
    instalado ou se ele falhar (arquivo cortado no meio do download, por
    exemplo)."""
    if not pbf.is_file():
        raise RuntimeError(f"arquivo não encontrado: {pbf}")
    print(f"   {conferir_osmium()}", flush=True)
    inicio = time.monotonic()
    # TemporaryDirectory cria uma pasta temporária e apaga tudo dentro dela
    # quando o bloco "with" termina, mesmo se der erro no meio.
    with tempfile.TemporaryDirectory(prefix="rpm-osm-") as temporaria:
        filtrado = Path(temporaria) / "filtrado.osm.pbf"
        exportado = Path(temporaria) / "lugares.geojsonseq"
        print("   filtrando o arquivo (osmium tags-filter)…", flush=True)
        _rodar(["tags-filter", str(pbf), *filtros, "-o", str(filtrado), "--overwrite"])
        print("   montando as áreas (osmium export)…", flush=True)
        _rodar(["export", str(filtrado), "-f", "geojsonseq",
                "--attributes", "type,id", "-o", str(exportado), "--overwrite"])
        elementos = ler_elementos(exportado)
        if relacoes_soltas:
            ja_lidas = {e["id"] for e in elementos if e["type"] == "relation"}
            soltas = relacoes_sem_area(filtrado, ja_lidas, Path(temporaria))
            print(f"   {len(soltas)} conjuntos que não são área (ex.: type=site), "
                  "pelo centro dos membros", flush=True)
            elementos.extend(soltas)
    minutos = f"{(time.monotonic() - inicio) / 60:.1f}".replace(".", ",")
    print(f"   {len(elementos)} objetos lidos do arquivo em {minutos} min", flush=True)
    return elementos


# ---------------------------------------------------------------------------
# O contorno do Brasil: o que é do país e o que é do vizinho
# ---------------------------------------------------------------------------
#
# Por que (decisão de 08/12): o arquivo da Geofabrik traz uma faixa dos países
# vizinhos, e o IBGE só diz o município mais perto. Sem o contorno do país, um
# posto de Pedro Juan Caballero (Paraguai) entraria no MS, e um bairro de
# Rivera (Uruguai) apareceria na busca como "Santana do Livramento". O
# contorno vem do próprio arquivo: a relação do Brasil no OpenStreetMap
# (admin_level=2), que inclui o mar territorial e as ilhas oceânicas.


class Contorno:
    """Diz se um ponto está dentro de um contorno (um ou mais polígonos, com
    buracos), rápido mesmo com as centenas de milhares de pontos do contorno
    do Brasil.

    A regra é a do "raio", a mesma do ponto_no_anel da busca: uma linha do
    ponto para a direita cruza a borda um número ímpar de vezes = dentro.
    Vale para todos os anéis juntos (os de fora e os buracos).

    O ÍNDICE: em vez de olhar os lados da borda inteira a cada ponto, o mapa
    é cortado em faixas horizontais de FAIXA_CONTORNO graus, e cada lado da
    borda é guardado nas faixas que ele atravessa (como um groupby pela
    latitude). Um ponto só confere os lados da faixa dele: são os únicos que
    a linha para a direita pode cruzar.

    [poligonos]: lista de polígonos; cada polígono, uma lista de anéis; cada
    anel, uma lista de pontos (lon, lat), a ordem do GeoJSON."""

    def __init__(self, poligonos: list[list[list[tuple[float, float]]]]):
        self.faixas: dict[int, list[tuple[float, float, float, float]]] = {}
        self.pontos = 0
        oeste = sul = math.inf
        leste = norte = -math.inf
        for poligono in poligonos:
            for anel in poligono:
                if len(anel) < 3:
                    continue
                self.pontos += len(anel)
                fechado = anel if anel[0] == anel[-1] else [*anel, anel[0]]
                # zip(fechado, fechado[1:]) dá os pares de pontos seguidos:
                # cada par é um lado da borda.
                for (lon1, lat1), (lon2, lat2) in zip(fechado, fechado[1:]):
                    oeste, leste = min(oeste, lon1, lon2), max(leste, lon1, lon2)
                    sul, norte = min(sul, lat1, lat2), max(norte, lat1, lat2)
                    if lat1 == lat2:
                        continue  # lado horizontal: a linha nunca cruza
                    for faixa in range(_faixa(min(lat1, lat2)), _faixa(max(lat1, lat2)) + 1):
                        self.faixas.setdefault(faixa, []).append((lon1, lat1, lon2, lat2))
        self.retangulo = (oeste, sul, leste, norte)

    def contem(self, lat: float, lon: float) -> bool:
        """True se o ponto (lat, lon) está dentro do contorno."""
        oeste, sul, leste, norte = self.retangulo
        if not (oeste <= lon <= leste and sul <= lat <= norte):
            return False
        dentro = False
        for lon1, lat1, lon2, lat2 in self.faixas.get(_faixa(lat), []):
            if (lat1 > lat) != (lat2 > lat):
                corte = lon1 + (lat - lat1) * (lon2 - lon1) / (lat2 - lat1)
                if lon < corte:
                    dentro = not dentro
        return dentro


def _faixa(lat: float) -> int:
    """O número da faixa de FAIXA_CONTORNO graus onde a latitude cai
    (math.floor arredonda para baixo, também nos negativos)."""
    return math.floor(lat / FAIXA_CONTORNO)


def _poligonos(geometria: object) -> list[list[list[tuple[float, float]]]]:
    """A geometria GeoJSON (Polygon ou MultiPolygon) → a lista de polígonos
    do Contorno. Outro tipo de geometria: lista vazia."""
    if not isinstance(geometria, dict):
        return []
    tipo, coordenadas = geometria.get("type"), geometria.get("coordinates")
    lista = [coordenadas] if tipo == "Polygon" else coordenadas if tipo == "MultiPolygon" else []
    return [[[(float(p[0]), float(p[1])) for p in anel] for anel in poligono]
            for poligono in lista or []]


def ler_contorno(caminho: Path, pais: str = PAIS) -> tuple[list, list[int]]:
    """Do geojsonseq do osmium export, os polígonos do país e o número da
    relação (ou relações) de onde vieram.

    Só serve a relação de PAÍS: admin_level=2, boundary=administrative e o
    código do país numa das duas etiquetas (ISO3166-1 ou ISO3166-1:alpha2).
    Outras coisas com o mesmo código (uma área de terra, um território)
    ficam de fora."""
    poligonos: list = []
    relacoes: list[int] = []
    with open(caminho, encoding="utf-8") as arquivo:
        for linha in arquivo:
            linha = linha.strip(" \t\r\n" + SEPARADOR)
            if not linha:
                continue
            try:
                feicao = json.loads(linha)
            except json.JSONDecodeError:
                continue
            p = feicao.get("properties") or {}
            if (p.get("@type") == "relation" and p.get("admin_level") == "2"
                    and p.get("boundary") == "administrative"
                    and pais in (p.get("ISO3166-1"), p.get("ISO3166-1:alpha2"))):
                poligonos.extend(_poligonos(feicao.get("geometry")))
                relacoes.append(p.get("@id"))
    return poligonos, relacoes


def conferir_contorno(contorno: Contorno) -> str | None:
    """Confere se o contorno montado é mesmo o Brasil inteiro. Devolve o
    problema em texto, ou None se estiver certo (Brasília dentro e o
    retângulo cobrindo RETANGULO_MINIMO)."""
    if not contorno.contem(*BRASILIA):
        return "Brasília ficou fora do contorno"
    oeste, sul, leste, norte = contorno.retangulo
    m = RETANGULO_MINIMO
    if oeste > m["oeste"] or sul > m["sul"] or leste < m["leste"] or norte < m["norte"]:
        return (f"o contorno não cobre o Brasil inteiro (retângulo "
                f"{oeste:.1f}, {sul:.1f}, {leste:.1f}, {norte:.1f})")
    return None


def contorno_do_brasil(pbf: Path, conferir: bool = True) -> Contorno | None:
    """O contorno do Brasil tirado do próprio arquivo .osm.pbf, ou None (com
    um aviso na tela) se não der para montar.

    Passos: osmium tags-filter (só a relação do país e o que ela usa) →
    osmium export só dos polígonos → ler_contorno → Contorno →
    conferir_contorno ([conferir]=False só nos testes, com um país de
    mentira).

    Nunca lança erro: quem chama decide o que fazer sem o contorno (as
    camadas e a busca deixam de fora tudo o que não está dentro de um
    município do IBGE, para não entrar nada de país vizinho)."""
    try:
        with tempfile.TemporaryDirectory(prefix="rpm-pais-") as temporaria:
            filtrado = Path(temporaria) / "pais.osm.pbf"
            exportado = Path(temporaria) / "pais.geojsonseq"
            print("   contorno do Brasil (osmium tags-filter e export)…", flush=True)
            _rodar(["tags-filter", str(pbf), f"r/ISO3166-1={PAIS}",
                    f"r/ISO3166-1:alpha2={PAIS}", "-o", str(filtrado), "--overwrite"])
            _rodar(["export", str(filtrado), "-f", "geojsonseq", "--attributes",
                    "type,id", "--geometry-types", "polygon", "-o", str(exportado),
                    "--overwrite"])
            poligonos, relacoes = ler_contorno(exportado)
    except (RuntimeError, OSError) as erro:
        print(f"   ! contorno do Brasil não montado: {erro}", flush=True)
        return None
    if not poligonos:
        print("   ! contorno do Brasil não montado: a relação do país não veio "
              "inteira no arquivo", flush=True)
        return None
    contorno = Contorno(poligonos)
    problema = conferir_contorno(contorno) if conferir else None
    if problema:
        print(f"   ! contorno do Brasil descartado: {problema}", flush=True)
        return None
    print(f"   contorno do Brasil: relação {', '.join(f'r{r}' for r in relacoes)}, "
          f"{len(poligonos)} polígonos, {contorno.pontos} pontos", flush=True)
    return contorno
