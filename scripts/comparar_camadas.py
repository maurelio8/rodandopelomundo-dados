#!/usr/bin/env python3
"""
scripts/comparar_camadas.py

Compara duas pastas de arquivos de camadas (camadas/UF.json): a versão
publicada (ANTES) e uma rodada nova (DEPOIS). Serve para conferir uma troca
de fonte, como a do Overpass para o arquivo da Geofabrik (card "Camadas pelo
arquivo da Geofabrik", 08/12), antes de publicar. Serve também para a busca
(busca/UF.json): os grupos dela entram no lugar das camadas, e a parte da
estrutura fica só nos campos e tipos (o contrato daqui é o das camadas).

Uso (a partir da raiz do repositório):

    python3 scripts/comparar_camadas.py camadas ~/camadas_teste
    python3 scripts/comparar_camadas.py camadas ~/camadas_teste | tee ~/camadas_teste/comparacao.txt
    python3 scripts/comparar_camadas.py busca ~/busca_teste

O relatório tem quatro partes:

  1. ESTRUTURA: cada arquivo novo contra o contrato com o app
     (gerar_camadas.problemas_de_estrutura) e, camada por camada, os campos e
     tipos que existiam antes e sumiram, ou que apareceram. É a parte que
     protege o app que já está na loja: campo sumido ou com outro tipo é
     informação que some da tela de todo mundo.
  2. CONTAGENS: o total de cada estado e de cada camada, antes e depois.
  3. LUGARES: comparando pelo id do OpenStreetMap, no Brasil inteiro (um
     lugar que só mudou de arquivo não conta como sumido): os que saíram e
     os que entraram (por tipo: n ponto, w área, r conjunto), os que mudaram
     de estado, de camada ou de posição (mais de 100 m), e quantos tiveram
     algum campo mudado (nome, marca...), com exemplos e o link de cada um no
     OpenStreetMap para conferir.
  4. ARQUIVOS IGUAIS: arquivo novo idêntico ao antigo, byte a byte, quase
     sempre quer dizer que o estado não foi regenerado (a trava segurou: veja
     a saída da geração).

Devolve o código 1 se algum arquivo novo tiver problema de estrutura, e 0 no
resto (as diferenças de contagem são para olhar, não travam nada aqui).

Só usa a biblioteca padrão do Python.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

# O outro script mora na mesma pasta: o contrato e a distância vêm de lá.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import gerar_camadas as gc  # noqa: E402

# Quantos exemplos mostrar em cada lista.
EXEMPLOS = 5
# A partir de quantos metros uma mudança de posição aparece no relatório.
METROS_PARA_AVISAR = 100
# O endereço de cada tipo de objeto no site do OpenStreetMap.
TIPO_NO_SITE = {"n": "node", "w": "way", "r": "relation"}


def carregar(pasta: Path) -> dict[str, tuple[dict, bytes]]:
    """Os arquivos de camadas de uma pasta: sigla → (JSON lido, bytes).
    Os bytes servem para achar os arquivos idênticos. Arquivo que não abre
    ou não é JSON fica de fora, com um aviso."""
    arquivos = {}
    for caminho in sorted(pasta.glob("*.json")):
        uf = caminho.stem
        if len(uf) != 2 or not uf.isupper():
            continue  # saída de outra coisa na mesma pasta
        try:
            conteudo = caminho.read_bytes()
            arquivos[uf] = (json.loads(conteudo.decode("utf-8")), conteudo)
        except (OSError, ValueError) as erro:
            print(f"! {caminho}: não deu para ler ({erro})")
    return arquivos


def grupos(dados: dict) -> dict:
    """Os grupos do arquivo: as camadas ("camadas") ou os grupos da busca
    ("lugares"). Arquivo sem nenhum dos dois: vazio."""
    return dados.get("camadas") or dados.get("lugares") or {}


def e_camadas(dados: dict) -> bool:
    """True se o arquivo é de camadas (tem o contrato do app para conferir)."""
    return isinstance(dados.get("camadas"), dict)


def indexar(arquivos: dict[str, tuple[dict, bytes]]) -> dict[str, list[tuple[str, str, dict]]]:
    """Todos os lugares do Brasil pelo id: id → [(uf, camada, lugar), ...].
    É uma lista porque um ponto exatamente na divisa podia sair em dois
    estados no Overpass (em 07/11 eram 2, entre PR e SC)."""
    por_id: dict[str, list[tuple[str, str, dict]]] = defaultdict(list)
    for uf, (dados, _) in arquivos.items():
        for camada, itens in grupos(dados).items():
            for lugar in itens if isinstance(itens, list) else []:
                if isinstance(lugar, dict) and "id" in lugar:
                    por_id[lugar["id"]].append((uf, camada, lugar))
    return por_id


def tipos_dos_campos(arquivos: dict[str, tuple[dict, bytes]]) -> dict[str, Counter]:
    """Camada → quantas vezes aparece cada (campo, tipo). Ex.:
    {"postos": Counter({("marca", "str"): 239, ("h24", "bool"): 14, ...})}.
    O tipo é o nome do tipo do Python (int, float, str, bool)."""
    vistos: dict[str, Counter] = defaultdict(Counter)
    for dados, _ in arquivos.values():
        for camada, itens in grupos(dados).items():
            for lugar in itens if isinstance(itens, list) else []:
                if isinstance(lugar, dict):
                    for campo, valor in lugar.items():
                        vistos[camada][(campo, type(valor).__name__)] += 1
    return vistos


def comparar(antes: dict[str, tuple[dict, bytes]],
             depois: dict[str, tuple[dict, bytes]]) -> dict:
    """Junta tudo o que o relatório mostra num dicionário (testável sem
    imprimir nada)."""
    r: dict = {}

    # 1. Estrutura.
    r["estrutura"] = {uf: gc.problemas_de_estrutura(dados, uf) if e_camadas(dados) else []
                      for uf, (dados, _) in depois.items()}
    r["e_camadas"] = all(e_camadas(dados) for dados, _ in depois.values())
    tipos_antes, tipos_depois = tipos_dos_campos(antes), tipos_dos_campos(depois)
    r["campos_sumiram"] = {c: sorted(set(tipos_antes[c]) - set(tipos_depois.get(c, {})))
                           for c in tipos_antes}
    r["campos_novos"] = {c: sorted(set(tipos_depois[c]) - set(tipos_antes.get(c, {})))
                         for c in tipos_depois}
    r["cabecalho"] = []
    for uf in sorted(antes.keys() & depois.keys()):
        a, d = antes[uf][0], depois[uf][0]
        for chave in sorted((a.keys() | d.keys()) - {"camadas", "lugares"}):
            if a.get(chave) != d.get(chave):
                r["cabecalho"].append(f"{uf}: {chave} {a.get(chave)!r} → {d.get(chave)!r}")

    # 2. Contagens.
    def contar(arquivos):
        return {uf: {c: len(i) for c, i in grupos(dados).items()
                     if isinstance(i, list)}
                for uf, (dados, _) in arquivos.items()}
    r["contagem_antes"], r["contagem_depois"] = contar(antes), contar(depois)
    r["so_antes_ufs"] = sorted(antes.keys() - depois.keys())
    r["so_depois_ufs"] = sorted(depois.keys() - antes.keys())

    # 3. Lugares, pelo id, no Brasil inteiro. Só entram os estados que estão
    #    nas DUAS pastas: um estado que falhou na rodada nova não faz todos os
    #    lugares dele parecerem "sumidos".
    comuns = antes.keys() & depois.keys()
    id_antes = indexar({uf: antes[uf] for uf in comuns})
    id_depois = indexar({uf: depois[uf] for uf in comuns})
    saiu: dict[str, list] = defaultdict(list)
    entrou: dict[str, list] = defaultdict(list)
    mudou_estado: Counter = Counter()
    exemplos_estado: list = []
    mudou_camada: Counter = Counter()
    exemplos_camada: list = []
    andou: list = []
    campos_mudados: Counter = Counter()
    for id_, registros in id_antes.items():
        if id_ not in id_depois:
            uf, camada, lugar = registros[0]
            saiu[camada].append((id_, uf, lugar))
    for id_, registros in id_depois.items():
        uf_d, camada_d, lugar_d = registros[0]
        if id_ not in id_antes:
            entrou[camada_d].append((id_, uf_d, lugar_d))
            continue
        ufs_a = {uf for uf, _, _ in id_antes[id_]}
        uf_a, camada_a, lugar_a = id_antes[id_][0]
        if uf_d not in ufs_a:
            mudou_estado[f"{'/'.join(sorted(ufs_a))} → {uf_d}"] += 1
            exemplos_estado.append((id_, f"{uf_a} → {uf_d}", lugar_d))
        if camada_d != camada_a:
            mudou_camada[f"{camada_a} → {camada_d}"] += 1
            exemplos_camada.append((id_, f"{camada_a} → {camada_d}", lugar_d))
        metros = 1000 * _distancia_km(lugar_a, lugar_d)
        if metros > METROS_PARA_AVISAR:
            andou.append((id_, metros, lugar_d))
        for campo in (lugar_a.keys() | lugar_d.keys()) - {"id", "lat", "lon"}:
            if lugar_a.get(campo) != lugar_d.get(campo):
                campos_mudados[campo] += 1
    r.update(saiu=dict(saiu), entrou=dict(entrou), mudou_estado=mudou_estado,
             exemplos_estado=exemplos_estado, mudou_camada=mudou_camada,
             exemplos_camada=exemplos_camada, andou=andou,
             campos_mudados=campos_mudados,
             duplicados_antes=sum(1 for v in id_antes.values() if len(v) > 1),
             duplicados_depois=sum(1 for v in id_depois.values() if len(v) > 1))

    # 4. Arquivos idênticos.
    r["iguais"] = sorted(uf for uf in comuns if antes[uf][1] == depois[uf][1])
    return r


def _distancia_km(a: dict, b: dict) -> float:
    """A distância entre dois lugares, pela mesma conta da busca."""
    import gerar_busca as gb  # carrega só aqui (ele importa o gerar_camadas)
    return gb.distancia_km(a["lat"], a["lon"], b["lat"], b["lon"])


def _link(id_: str) -> str:
    """O endereço do lugar no OpenStreetMap: n123 → .../node/123."""
    return f"https://www.openstreetmap.org/{TIPO_NO_SITE.get(id_[0], 'node')}/{id_[1:]}"


def _porcento(antes: int, depois: int) -> str:
    """A variação em %, com sinal ("+3%", "-12%"); "novo" se antes era 0."""
    if antes == 0:
        return "novo" if depois else "0%"
    return f"{(depois - antes) / antes * 100:+.0f}%"


def _por_tipo(itens: list) -> str:
    """Quantos de cada tipo de id: "n 120 · w 30 · r 2"."""
    contagem = Counter(id_[0] for id_, _, _ in itens)
    return " · ".join(f"{t} {contagem[t]}" for t in "nwr" if contagem[t])


def _exemplos(itens: list, quantos: int = EXEMPLOS) -> list[str]:
    """As primeiras linhas de exemplo: id, detalhe, nome e o link."""
    linhas = []
    for id_, detalhe, lugar in itens[:quantos]:
        nome = lugar.get("nome", "(sem nome)")
        linhas.append(f"      {id_} · {detalhe} · {nome} · {_link(id_)}")
    return linhas


def relatorio(r: dict) -> str:
    """O texto do relatório, a partir do comparar()."""
    l: list[str] = []
    # Os grupos na ordem em que aparecem nos arquivos (as camadas ou os
    # grupos da busca). dict.fromkeys tira os repetidos e guarda a ordem.
    camadas = list(dict.fromkeys(
        c for contagem in (*r["contagem_antes"].values(), *r["contagem_depois"].values())
        for c in contagem))

    l.append("1. ESTRUTURA (o contrato com o app)")
    ruins = {uf: p for uf, p in r["estrutura"].items() if p}
    if ruins:
        for uf, problemas in sorted(ruins.items()):
            l.append(f"   ✗ {uf}:")
            l.extend(f"      {p}" for p in problemas)
    elif r.get("e_camadas", True):
        l.append(f"   ✓ os {len(r['estrutura'])} arquivos novos seguem o contrato")
    else:
        l.append("   (busca: só a comparação de campos e tipos abaixo)")
    sumiram = {c: v for c, v in r["campos_sumiram"].items() if v}
    novos = {c: v for c, v in r["campos_novos"].items() if v}
    for c, v in sorted(sumiram.items()):
        l.append(f"   ✗ {c}: sumiram {', '.join(f'{k} ({t})' for k, t in v)}")
    for c, v in sorted(novos.items()):
        l.append(f"   ! {c}: apareceram {', '.join(f'{k} ({t})' for k, t in v)}")
    if not sumiram and not novos:
        l.append("   ✓ mesmos campos e tipos em todas as camadas")
    for linha in r["cabecalho"][:10]:
        l.append(f"   ! cabeçalho {linha}")
    if len(r["cabecalho"]) > 10:
        l.append(f"   ! … e mais {len(r['cabecalho']) - 10} diferenças de cabeçalho")

    l.append("")
    l.append("2. CONTAGENS")
    ca, cd = r["contagem_antes"], r["contagem_depois"]
    l.append(f"   {'UF':<4}{'antes':>9}{'depois':>9}{'':>7}  camadas com mais de 10% de diferença")
    for uf in sorted(ca.keys() | cd.keys()):
        ta, td = sum(ca.get(uf, {}).values()), sum(cd.get(uf, {}).values())
        destaques = []
        for c in camadas:
            a, d = ca.get(uf, {}).get(c, 0), cd.get(uf, {}).get(c, 0)
            if (a or d) and (a == 0 or abs(d - a) / a > 0.10):
                destaques.append(f"{c} {a}→{d} ({_porcento(a, d)})")
        l.append(f"   {uf:<4}{ta:>9}{td:>9}{_porcento(ta, td):>7}  {' · '.join(destaques)}")
    l.append("")
    l.append(f"   {'grupo' if not r.get('e_camadas', True) else 'camada':<20}"
             f"{'antes':>9}{'depois':>9}{'':>7}")
    for c in camadas:
        a = sum(v.get(c, 0) for v in ca.values())
        d = sum(v.get(c, 0) for v in cd.values())
        l.append(f"   {c:<20}{a:>9}{d:>9}{_porcento(a, d):>7}")
    if r["so_antes_ufs"]:
        l.append(f"   ✗ estados só na pasta antiga (falharam na rodada nova?): "
                 f"{', '.join(r['so_antes_ufs'])}")
    if r["so_depois_ufs"]:
        l.append(f"   ! estados só na pasta nova: {', '.join(r['so_depois_ufs'])}")

    l.append("")
    l.append("3. LUGARES (pelo id do OpenStreetMap, no Brasil inteiro)")
    for c in camadas:
        saiu, entrou = r["saiu"].get(c, []), r["entrou"].get(c, [])
        if not saiu and not entrou:
            continue
        l.append(f"   {c}: saíram {len(saiu)} ({_por_tipo(saiu) or '-'}), "
                 f"entraram {len(entrou)} ({_por_tipo(entrou) or '-'})")
        if saiu:
            l.append("    saíram, por exemplo:")
            l.extend(_exemplos([(i, uf, x) for i, uf, x in saiu]))
        if entrou:
            l.append("    entraram, por exemplo:")
            l.extend(_exemplos([(i, uf, x) for i, uf, x in entrou]))
    total_estado = sum(r["mudou_estado"].values())
    l.append(f"   mudaram de estado: {total_estado}"
             + (f" ({', '.join(f'{k}: {v}' for k, v in r['mudou_estado'].most_common(8))})"
                if total_estado else ""))
    l.extend(_exemplos(r["exemplos_estado"]))
    total_camada = sum(r["mudou_camada"].values())
    l.append(f"   mudaram de camada: {total_camada}"
             + (f" ({', '.join(f'{k}: {v}' for k, v in r['mudou_camada'].most_common())})"
                if total_camada else ""))
    l.extend(_exemplos(r["exemplos_camada"]))
    l.append(f"   andaram mais de {METROS_PARA_AVISAR} m: {len(r['andou'])}")
    # Os que mais andaram primeiro; os metros com ponto de milhar (1.234 m).
    maiores = sorted(r["andou"], key=lambda x: -x[1])
    l.extend(_exemplos([(i, f"{m:,.0f} m".replace(",", "."), x) for i, m, x in maiores]))
    mudados = r["campos_mudados"]
    l.append("   com algum campo diferente: "
             + (", ".join(f"{k} {v}" for k, v in mudados.most_common()) or "nenhum"))
    l.append(f"   no mesmo id em dois estados: antes {r['duplicados_antes']}, "
             f"depois {r['duplicados_depois']}")

    l.append("")
    l.append("4. ARQUIVOS IGUAIS AO ANTIGO")
    l.append(f"   {', '.join(r['iguais']) if r['iguais'] else 'nenhum'}"
             + ("  (não foram regenerados? veja a saída da geração)" if r["iguais"] else ""))
    return "\n".join(l)


def principal(argumentos: list[str] | None = None) -> int:
    leitor = argparse.ArgumentParser(
        description="Compara duas pastas de camadas/UF.json (antes e depois).")
    leitor.add_argument("antes", type=Path, help="a pasta publicada (ex.: camadas)")
    leitor.add_argument("depois", type=Path, help="a rodada nova (ex.: ~/camadas_teste)")
    args = leitor.parse_args(argumentos)
    antes = carregar(args.antes.expanduser())
    depois = carregar(args.depois.expanduser())
    if not antes or not depois:
        print("Uma das pastas não tem nenhum arquivo UF.json.")
        return 1
    r = comparar(antes, depois)
    print(f"Antes: {args.antes} ({len(antes)} estados) · depois: {args.depois} "
          f"({len(depois)} estados)\n")
    print(relatorio(r))
    return 1 if any(r["estrutura"].values()) else 0


if __name__ == "__main__":
    sys.exit(principal())
