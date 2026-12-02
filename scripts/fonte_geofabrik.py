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

Só usa a biblioteca padrão do Python (o osmium é chamado como programa).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

# O nome do programa. Fica numa constante para os testes poderem trocar.
OSMIUM = "osmium"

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


def elementos_do_pbf(pbf: Path, filtros: list[str]) -> list[dict]:
    """Do arquivo .osm.pbf, os elementos que passam nos [filtros] do osmium
    (ex.: ["nwr/place=city,town", "nwr/natural=beach"]), no formato do
    Overpass.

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
    minutos = f"{(time.monotonic() - inicio) / 60:.1f}".replace(".", ",")
    print(f"   {len(elementos)} objetos lidos do arquivo em {minutos} min", flush=True)
    return elementos
