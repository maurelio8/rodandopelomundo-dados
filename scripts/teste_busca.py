"""
scripts/teste_busca.py

Testes do gerador da busca (gerar_busca.py) e da parte da busca no índice,
sem internet (o Overpass e o IBGE são trocados por respostas falsas).

Rodar a partir da raiz do repositório (roda junto com os das camadas):

    python3 -m unittest discover -s scripts -p "teste_*.py" -v
"""

import io
import json
import tempfile
import unittest
import urllib.error
from datetime import datetime
from pathlib import Path
from unittest import mock

import atualizar_indice as indice
import gerar_busca as gb

# A área do estado, que toda resposta boa do Overpass traz.
AREA = {"type": "area", "id": 3600000001}


def no(id_, lat, lon, **tags):
    """Um ponto (node) falso do Overpass, com as etiquetas dadas."""
    return {"type": "node", "id": id_, "lat": lat, "lon": lon, "tags": tags}


def area(id_, lat, lon, **tags):
    """Uma área (way) falsa do Overpass: a posição vem no "center"."""
    return {"type": "way", "id": id_, "center": {"lat": lat, "lon": lon},
            "tags": tags}


class TesteClassificar(unittest.TestCase):

    def test_grupos_basicos(self):
        c = gb.classificar
        self.assertEqual(c({"place": "city", "name": "Recife"}), "cidades")
        self.assertEqual(c({"place": "town", "name": "Bezerros"}), "cidades")
        self.assertEqual(c({"place": "village", "name": "Porto de Galinhas"}), "distritos")
        self.assertEqual(c({"place": "hamlet", "name": "Sítio Novo"}), "povoados")
        self.assertEqual(c({"place": "locality", "name": "Alto da Serra"}), "localidades")
        self.assertEqual(c({"place": "suburb", "name": "Boa Viagem"}), "bairros")
        self.assertEqual(c({"place": "neighbourhood", "name": "Pina"}), "bairros")
        self.assertEqual(c({"natural": "beach", "name": "Praia de Carneiros"}), "praias")
        self.assertEqual(c({"waterway": "waterfall", "name": "Cachoeira do Urubu"}),
                         "cachoeiras")
        self.assertEqual(c({"tourism": "attraction", "name": "Marco Zero"}), "turismo")
        self.assertEqual(c({"tourism": "museum", "name": "Paço do Frevo"}), "turismo")

    def test_sem_nome_ou_fora_do_combinado(self):
        c = gb.classificar
        self.assertIsNone(c({"place": "city"}))                        # sem nome
        self.assertIsNone(c({"place": "city", "name": "   "}))         # nome vazio
        self.assertIsNone(c({"place": "isolated_dwelling", "name": "Casa"}))
        self.assertIsNone(c({"place": "farm", "name": "Fazenda X"}))
        self.assertIsNone(c({"tourism": "hotel", "name": "Hotel X"}))
        self.assertIsNone(c({"tourism": "viewpoint", "name": "Mirante"}))  # é camada

    def test_ordem_quando_tem_mais_de_uma_etiqueta(self):
        c = gb.classificar
        # Povoado que também é ponto turístico continua povoado.
        self.assertEqual(c({"place": "hamlet", "tourism": "attraction",
                            "name": "Vila X"}), "povoados")
        # Localidade que é praia vira praia.
        self.assertEqual(c({"place": "locality", "natural": "beach",
                            "name": "Praia Y"}), "praias")


class TestePopulacao(unittest.TestCase):

    def test_formatos(self):
        self.assertEqual(gb.populacao("1488920"), 1488920)
        self.assertEqual(gb.populacao("1.488.920"), 1488920)
        self.assertEqual(gb.populacao("1,488,920"), 1488920)
        self.assertEqual(gb.populacao(" 2500 "), 2500)

    def test_sem_numero_claro(self):
        for valor in (None, "", "0", "cerca de 2 mil", "2010: 1500", "12.5"):
            self.assertIsNone(gb.populacao(valor), valor)


class TesteNomeEDistancia(unittest.TestCase):

    def test_nome_normalizado(self):
        self.assertEqual(gb.nome_normalizado("São  José "), "sao jose")
        self.assertEqual(gb.nome_normalizado("CACHOEIRA DO URUBÚ"), "cachoeira do urubu")

    def test_distancia(self):
        # Marco Zero (Recife) até Boa Viagem: uns 8 km.
        d = gb.distancia_km(-8.0631, -34.8711, -8.1300, -34.9010)
        self.assertAlmostEqual(d, 8.1, delta=0.3)
        self.assertEqual(gb.distancia_km(-8, -35, -8, -35), 0)


class TesteResposta(unittest.TestCase):

    def test_le_ponto_area_e_populacao(self):
        lugares = gb.ler_resposta({"elements": [
            AREA,
            no(1, -8.0631234, -34.87, place="city", name="Recife",
               population="1.488.920"),
            area(2, -8.40, -35.06, natural="beach", name="Praia de Muro Alto"),
            no(3, -8.1, -35.0, place="hamlet", name="Sítio X", population="300"),
            no(4, -8.2, -35.1, place="city"),                      # sem nome
            {"type": "node", "id": 5, "tags": {"place": "city", "name": "Z"}},
        ]})
        self.assertEqual(len(lugares), 3)
        self.assertEqual(lugares[0], {"_grupo": "cidades", "id": "n1",
                                      "lat": -8.06312, "lon": -34.87,
                                      "nome": "Recife", "pop": 1488920})
        self.assertEqual(lugares[1]["id"], "w2")
        # Povoado não guarda população (só cidades e distritos).
        self.assertNotIn("pop", lugares[2])

    def test_resposta_pela_metade_lanca_erro(self):
        with self.assertRaises(ValueError):
            gb.ler_resposta({"remark": "runtime error: Query timed out",
                             "elements": []})

    def test_consultas(self):
        # Seis consultas pequenas (as grandes passaram do limite ou chegaram
        # perto dele nas rodadas reais de 22/11).
        self.assertEqual(list(gb.CONSULTAS),
                         ["cidades e vilas", "povoados e localidades", "bairros",
                          "praias", "cachoeiras", "turismo"])
        consulta = gb.consulta_overpass("PE", gb.CONSULTAS["cidades e vilas"])
        self.assertIn('area["ISO3166-2"="BR-PE"]->.uf;', consulta)
        self.assertIn(".uf out ids;", consulta)
        for valor in ("city", "town", "village"):
            self.assertIn(f'nwr["place"="{valor}"]["name"](area.uf);', consulta)
        self.assertNotIn("hamlet", consulta)
        consulta = gb.consulta_overpass("PE", gb.CONSULTAS["povoados e localidades"])
        for valor in ("hamlet", "locality"):
            self.assertIn(f'nwr["place"="{valor}"]["name"](area.uf);', consulta)
        self.assertNotIn("isolated_dwelling", consulta)
        consulta = gb.consulta_overpass("PE", gb.CONSULTAS["bairros"])
        for valor in ("suburb", "quarter", "neighbourhood"):
            self.assertIn(f'nwr["place"="{valor}"]["name"](area.uf);', consulta)
        self.assertIn('nwr["natural"="beach"]["name"](area.uf);',
                      gb.consulta_overpass("PE", gb.CONSULTAS["praias"]))
        self.assertIn('nwr["waterway"="waterfall"]["name"](area.uf);',
                      gb.consulta_overpass("PE", gb.CONSULTAS["cachoeiras"]))
        consulta = gb.consulta_overpass("PE", gb.CONSULTAS["turismo"])
        for valor in ("attraction", "museum", "theme_park", "zoo"):
            self.assertIn(f'nwr["tourism"="{valor}"]["name"](area.uf);', consulta)

    def test_sem_filtro_por_padrao(self):
        # Nenhuma consulta usa o "~" (padrão): só valores exatos, que o
        # servidor acha direto no índice.
        for filtros in gb.CONSULTAS.values():
            for filtro in filtros:
                self.assertNotIn("~", filtro)

    def test_cada_place_em_uma_consulta_so(self):
        # Todo valor de place que o classificar() conhece é pedido em
        # exatamente uma consulta: nenhum some ao dividir, nenhum vem dobrado.
        for valor in gb.PLACE_PARA_GRUPO:
            filtro = f'nwr["place"="{valor}"]["name"]'
            vezes = sum(filtros.count(filtro) for filtros in gb.CONSULTAS.values())
            self.assertEqual(vezes, 1, valor)

    def test_consulta_com_retangulo(self):
        consulta = gb.consulta_overpass(
            "PE", gb.CONSULTAS["praias"], (-9.58, -41.46, -3.73, -32.29))
        self.assertIn('nwr["natural"="beach"]["name"]'
                      "(area.uf)(-9.5800,-41.4600,-3.7300,-32.2900);", consulta)
        # A área do estado continua sem retângulo (é ela que prova que o
        # servidor achou o estado).
        self.assertIn('area["ISO3166-2"="BR-PE"]->.uf;', consulta)


def quadrado(codigo, nome, sul, oeste, norte, leste):
    """Um município falso do IBGE em forma de retângulo: a linha da lista de
    municípios e a feição da malha (GeoJSON, com o código em codarea)."""
    anel = [[oeste, sul], [leste, sul], [leste, norte], [oeste, norte], [oeste, sul]]
    return ({"id": codigo, "nome": nome},
            {"type": "Feature", "properties": {"codarea": str(codigo)},
             "geometry": {"type": "Polygon", "coordinates": [anel]}})


def municipios(*quadrados):
    """Monta a lista de municípios pelo mesmo caminho do IBGE de verdade
    (ler_municipios), a partir de retângulos falsos."""
    lista = [q[0] for q in quadrados]
    malha = {"type": "FeatureCollection", "features": [q[1] for q in quadrados]}
    return gb.ler_municipios(lista, malha)


# Um pedaço de PE de mentira, só com retângulos. O ponto de Jaboatão fica de
# propósito MAIS PERTO de Boa Viagem que o de Recife (no Marco Zero): é o caso
# que a "sede mais perto" errava.
RECIFE = quadrado(2611606, "Recife", -8.16, -35.02, -7.93, -34.86)
JABOATAO = quadrado(2607901, "Jaboatão dos Guararapes", -8.35, -35.10, -8.16, -34.90)
IPOJUCA = quadrado(2607208, "Ipojuca", -8.60, -35.20, -8.35, -34.95)
CARUARU = quadrado(2604106, "Caruaru", -8.45, -36.20, -8.10, -35.80)
PE_FALSO = municipios(RECIFE, JABOATAO, IPOJUCA, CARUARU)


class TesteIBGE(unittest.TestCase):

    def test_le_lista_e_malha(self):
        self.assertEqual([m["nome"] for m in PE_FALSO],
                         ["Recife", "Jaboatão dos Guararapes", "Ipojuca", "Caruaru"])
        self.assertEqual(PE_FALSO[0]["codigo"], "2611606")
        self.assertEqual(PE_FALSO[0]["bbox"], (-35.02, -8.16, -34.86, -7.93))

    def test_multipolygon_e_buraco(self):
        # Um município com duas partes (continente e ilha) e um buraco no
        # continente (outro município encravado).
        continente = [[-35, -8], [-34, -8], [-34, -7], [-35, -7], [-35, -8]]
        buraco = [[-34.6, -7.6], [-34.4, -7.6], [-34.4, -7.4], [-34.6, -7.4], [-34.6, -7.6]]
        ilha = [[-33, -8], [-32.8, -8], [-32.8, -7.8], [-33, -7.8], [-33, -8]]
        malha = {"type": "FeatureCollection", "features": [{
            "type": "Feature", "properties": {"codarea": "1"},
            "geometry": {"type": "MultiPolygon",
                         "coordinates": [[continente, buraco], [ilha]]}}]}
        m = gb.ler_municipios([{"id": 1, "nome": "X"}], malha)[0]
        self.assertTrue(gb.ponto_no_municipio(-34.8, -7.8, m))    # continente
        self.assertFalse(gb.ponto_no_municipio(-34.5, -7.5, m))   # no buraco
        self.assertTrue(gb.ponto_no_municipio(-32.9, -7.9, m))    # na ilha
        self.assertFalse(gb.ponto_no_municipio(-33.5, -7.5, m))   # no mar, no meio

    def test_formato_inesperado_explica_o_que_veio(self):
        lista = [{"id": 1, "nome": "X"}]
        with self.assertRaisesRegex(RuntimeError, "GeoJSON"):
            gb.ler_municipios(lista, {"type": "Topology"})
        malha = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"cod": "1"}, "geometry": None}]}
        with self.assertRaisesRegex(RuntimeError, "propriedades"):
            gb.ler_municipios(lista, malha)
        with self.assertRaisesRegex(RuntimeError, "vazia"):
            gb.ler_municipios([], {"type": "FeatureCollection", "features": []})

    def test_enderecos_do_ibge(self):
        enderecos = []

        def baixar_json_falso(url):
            enderecos.append(url)
            if "localidades" in url:
                return [RECIFE[0]]
            return {"type": "FeatureCollection", "features": [RECIFE[1]]}

        with mock.patch.object(gb, "baixar_json", baixar_json_falso):
            self.assertEqual(gb.baixar_municipios("PE")[0]["nome"], "Recife")
        self.assertEqual(
            enderecos[0],
            "https://servicodados.ibge.gov.br/api/v1/localidades/estados/PE/municipios")
        self.assertTrue(enderecos[1].startswith(
            "https://servicodados.ibge.gov.br/api/v3/malhas/estados/26?"))
        self.assertIn("intrarregiao=municipio", enderecos[1])
        # O "+" do formato vai como %2B; um "+" solto viraria espaço.
        self.assertIn("vnd.geo%2Bjson", enderecos[1])
        self.assertNotIn("+", enderecos[1])

    def test_retangulo_do_estado(self):
        # Junta os quatro municípios falsos: sul de Ipojuca (-8.60), oeste
        # de Caruaru (-36.20), norte de Recife (-7.93), leste de Recife
        # (-34.86), com 0,1° de folga, na ordem do Overpass.
        self.assertEqual(gb.retangulo_do_estado(PE_FALSO),
                         (-8.70, -36.30, -7.83, -34.76))

    def test_todos_os_estados_tem_codigo(self):
        self.assertEqual(sorted(gb.UF_CODIGO_IBGE), sorted(gb.gc.UFS))

    def test_baixar_json_tenta_de_novo(self):
        resposta = mock.MagicMock(__enter__=lambda *a: io.BytesIO(b'[{"id": 1}]'),
                                  __exit__=lambda *a: False)
        erro = urllib.error.HTTPError("https://ibge.falso", 503, "Indisponível", None, None)
        with mock.patch.object(gb.urllib.request, "urlopen",
                               side_effect=[erro, resposta]), \
                mock.patch.object(gb.time, "sleep") as dormir:
            self.assertEqual(gb.baixar_json("https://ibge.falso/x"), [{"id": 1}])
        dormir.assert_called_once_with(gb.ESPERA_IBGE)

    def test_baixar_json_desiste(self):
        erro = urllib.error.HTTPError("https://ibge.falso", 503, "Indisponível", None, None)
        with mock.patch.object(gb.urllib.request, "urlopen", side_effect=erro), \
                mock.patch.object(gb.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "IBGE indisponível: HTTP 503"):
                gb.baixar_json("https://ibge.falso/x")


class TesteArrumar(unittest.TestCase):

    def lugar(self, grupo, id_, lat, lon, nome):
        return {"_grupo": grupo, "id": id_, "lat": lat, "lon": lon, "nome": nome}

    def arrumar(self, *lugares):
        por_grupo, self.resumo = gb.arrumar(list(lugares), PE_FALSO)
        return por_grupo

    def test_municipio_pelo_contorno_e_nao_pela_sede_mais_perto(self):
        por_grupo = self.arrumar(
            self.lugar("cidades", "n1", -8.063, -34.871, "Recife"),
            self.lugar("cidades", "n2", -8.170, -34.920, "Jaboatão dos Guararapes"),
            self.lugar("bairros", "n3", -8.130, -34.900, "Boa Viagem"),
        )
        # Jaboatão está mais perto de Boa Viagem, mas Boa Viagem é de Recife.
        self.assertLess(gb.distancia_km(-8.13, -34.9, -8.17, -34.92),
                        gb.distancia_km(-8.13, -34.9, -8.063, -34.871))
        self.assertEqual(por_grupo["bairros"][0]["municipio"], "Recife")

    def test_sedes_pelo_ibge(self):
        por_grupo = self.arrumar(
            # Porto de Galinhas está como town no OpenStreetMap, mas é
            # distrito de Ipojuca.
            self.lugar("cidades", "n1", -8.507, -35.004, "Porto de Galinhas"),
            # A sede de Ipojuca marcada como village.
            self.lugar("distritos", "n2", -8.400, -35.063, "Ipojuca"),
            # Sede com o nome em maiúsculas e sem acento: casa assim mesmo.
            self.lugar("cidades", "n3", -8.283, -35.976, "CARUARU"),
        )
        self.assertEqual([c["nome"] for c in por_grupo["cidades"]], ["Ipojuca", "CARUARU"])
        self.assertEqual(por_grupo["distritos"][0]["nome"], "Porto de Galinhas")
        self.assertEqual(por_grupo["distritos"][0]["municipio"], "Ipojuca")
        # Cidade não repete o município (é o próprio nome).
        for cidade in por_grupo["cidades"]:
            self.assertNotIn("municipio", cidade)
        self.assertEqual(self.resumo["sedes"], 2)
        self.assertEqual(self.resumo["municipios"], 4)

    def test_praias_mesmo_nome_mesmo_municipio(self):
        por_grupo = self.arrumar(
            # Serrambi em três pedaços, a até 10 km, todos em Ipojuca.
            self.lugar("praias", "w30", -8.40, -35.00, "Serrambi"),
            self.lugar("praias", "w10", -8.49, -35.00, "Serrambi"),
            self.lugar("praias", "w20", -8.58, -35.00, "serrambi"),
            # Mesmo nome em outro município: fica.
            self.lugar("praias", "w40", -8.00, -34.87, "Serrambi"),
        )
        self.assertEqual([p["id"] for p in por_grupo["praias"]], ["w10", "w40"])

    def test_repetidos_nos_outros_grupos_so_ate_3_km(self):
        por_grupo = self.arrumar(
            # Dois "Centro" de municípios diferentes: ficam os dois.
            self.lugar("bairros", "n1", -8.06, -34.88, "Centro"),
            self.lugar("bairros", "n2", -8.28, -35.97, "Centro"),
            # Dois "Agrovila" no mesmo município, a 5 km: ficam os dois.
            self.lugar("povoados", "n3", -8.40, -35.10, "Agrovila"),
            self.lugar("povoados", "n4", -8.445, -35.10, "Agrovila"),
            # O mesmo bairro desenhado duas vezes, a 1 km: fica um.
            self.lugar("bairros", "n5", -8.10, -34.95, "Pina"),
            self.lugar("bairros", "w6", -8.109, -34.95, "Pina"),
        )
        self.assertEqual(len(por_grupo["bairros"]), 3)
        self.assertEqual(len(por_grupo["povoados"]), 2)

    def test_fora_do_contorno(self):
        por_grupo = self.arrumar(
            # Praia uns 300 m dentro do mar, a leste de Recife: fica Recife.
            self.lugar("praias", "w1", -7.93, -34.857, "Praia X"),
            # Noronha sem contorno no PE falso: longe de tudo, sem município.
            self.lugar("turismo", "n2", -3.85, -32.42, "Mirante Y"),
        )
        self.assertEqual(por_grupo["praias"][0]["municipio"], "Recife")
        self.assertNotIn("municipio", por_grupo["turismo"][0])
        self.assertEqual(self.resumo["sem_municipio"], 1)

    def test_mesmo_id_nas_duas_consultas_sai_uma_vez(self):
        x = self.lugar("povoados", "n5", -8.1, -35.0, "Vila X")
        por_grupo = self.arrumar(x, dict(x))
        self.assertEqual(len(por_grupo["povoados"]), 1)


# Municípios falsos para as sedes com outro nome (os casos reais de PE).
SAO_CAITANO = quadrado(2613107, "São Caitano", -8.40, -36.20, -8.25, -36.05)
NORONHA = quadrado(2605459, "Fernando de Noronha", -3.90, -32.50, -3.80, -32.35)
SEM_NADA = quadrado(2600001, "Município Vazio", -9.00, -37.00, -8.90, -36.90)


class TesteCompletarSedes(unittest.TestCase):

    def lugar(self, grupo, id_, lat, lon, nome, pop=None):
        lugar = {"_grupo": grupo, "id": id_, "lat": lat, "lon": lon, "nome": nome}
        if pop:
            lugar["pop"] = pop
        return lugar

    def arrumar(self, *lugares):
        return gb.arrumar(list(lugares), municipios(SAO_CAITANO, NORONHA, SEM_NADA))

    def test_nome_parecido_e_lugar_mais_populoso(self):
        por_grupo, resumo = self.arrumar(
            # São Caitano: a sede está como "São Caetano" no OpenStreetMap.
            self.lugar("distritos", "n10", -8.33, -36.13, "São Caetano", 25000),
            self.lugar("distritos", "n11", -8.30, -36.10, "Tapiraim", 900),
            # Noronha: a vila principal tem outro nome.
            self.lugar("distritos", "n20", -3.842, -32.411, "Vila dos Remédios", 3167),
            self.lugar("povoados", "n21", -3.85, -32.42, "Vila do Boldró"),
        )
        cidades = {c["nome"]: c for c in por_grupo["cidades"]}
        self.assertEqual(sorted(cidades), ["Fernando de Noronha", "São Caitano"])
        # Nome oficial do IBGE, posição e população do distrito escolhido,
        # id "m" + código do IBGE.
        self.assertEqual(cidades["São Caitano"],
                         {"id": "m2613107", "lat": -8.33, "lon": -36.13,
                          "nome": "São Caitano", "pop": 25000})
        self.assertEqual(cidades["Fernando de Noronha"]["id"], "m2605459")
        self.assertEqual(cidades["Fernando de Noronha"]["lat"], -3.842)
        # Os distritos continuam: os dois nomes acham o lugar.
        self.assertIn("São Caetano", [d["nome"] for d in por_grupo["distritos"]])
        self.assertIn("Vila dos Remédios", [d["nome"] for d in por_grupo["distritos"]])
        # O resumo da tela.
        self.assertEqual(resumo["sedes"], 0)  # pelo nome exato, nenhuma
        self.assertEqual(resumo["pelo_nome"], ["São Caitano (no OpenStreetMap: São Caetano)"])
        self.assertEqual(resumo["pelo_maior"], ["Fernando de Noronha (em Vila dos Remédios)"])
        self.assertEqual(resumo["sem_sede"], ["Município Vazio"])

    def test_nome_pouco_parecido_nao_vira_sede(self):
        # Só "Tapiraim" (nada a ver com São Caitano) e sem população: não
        # inventa a cidade, só avisa.
        por_grupo, resumo = self.arrumar(
            self.lugar("distritos", "n11", -8.30, -36.10, "Tapiraim"))
        self.assertEqual(por_grupo["cidades"], [])
        self.assertIn("São Caitano", resumo["sem_sede"])

    def test_sede_achada_pelo_nome_nao_duplica(self):
        por_grupo, resumo = self.arrumar(
            self.lugar("cidades", "n10", -8.33, -36.13, "São Caitano"))
        self.assertEqual([c["id"] for c in por_grupo["cidades"]], ["n10"])
        self.assertEqual(resumo["pelo_nome"], [])

    def test_semelhanca(self):
        self.assertGreaterEqual(gb.semelhanca("São Caitano", "São Caetano"),
                                gb.SEMELHANCA_MINIMA)
        self.assertLess(gb.semelhanca("São Caitano", "Tapiraim"), gb.SEMELHANCA_MINIMA)


class TesteSedeRepetida(unittest.TestCase):
    """Os casos reais da rodada dos 27 (01/12): a mesma sede desenhada duas
    vezes dentro do município."""

    def lugar(self, id_, lat, lon, nome="São Caitano"):
        return {"_grupo": "cidades", "id": id_, "lat": lat, "lon": lon, "nome": nome}

    def arrumar(self, *lugares):
        return gb.arrumar(list(lugares), municipios(SAO_CAITANO))

    def test_ponto_ganha_do_contorno(self):
        # Passa Sete/RS, Rafard/SP: o conjunto (r) é o contorno do município,
        # com o centro longe da cidade; fica o ponto (n), mesmo com número maior.
        por_grupo, resumo = self.arrumar(self.lugar("r242319", -8.36, -36.12),
                                         self.lugar("n415523755", -8.33, -36.13))
        self.assertEqual([c["id"] for c in por_grupo["cidades"]], ["n415523755"])
        # O descartado não vira distrito.
        self.assertEqual(por_grupo["distritos"], [])
        self.assertEqual(len(resumo["sedes_repetidas"]), 1)
        self.assertIn("São Caitano (r242319, a ", resumo["sedes_repetidas"][0])
        self.assertIn("km da sede n415523755)", resumo["sedes_repetidas"][0])

    def test_entre_dois_pontos_fica_o_mais_antigo(self):
        # Cacoal/RO: dois pontos; o de número menor é o original.
        por_grupo, resumo = self.arrumar(self.lugar("n4544910356", -8.26, -36.06),
                                         self.lugar("n318863255", -8.33, -36.13))
        self.assertEqual([c["id"] for c in por_grupo["cidades"]], ["n318863255"])
        self.assertIn("n4544910356", resumo["sedes_repetidas"][0])

    def test_sede_unica_sem_aviso(self):
        por_grupo, resumo = self.arrumar(self.lugar("n1", -8.33, -36.13))
        self.assertEqual([c["id"] for c in por_grupo["cidades"]], ["n1"])
        self.assertEqual(resumo["sedes_repetidas"], [])

    def test_prioridade(self):
        ordem = sorted([{"id": "r5"}, {"id": "w9"}, {"id": "n70"}, {"id": "n8"}],
                       key=gb.prioridade_de_sede)
        self.assertEqual([i["id"] for i in ordem], ["n8", "n70", "w9", "r5"])


class TesteIndiceMunicipios(unittest.TestCase):

    def test_dentro_fora_e_beira(self):
        indice = gb.IndiceMunicipios(PE_FALSO)
        self.assertEqual(indice.achar(-8.13, -34.90)["nome"], "Recife")
        self.assertEqual(indice.achar(-8.30, -36.00)["nome"], "Caruaru")
        # Uns 300 m no mar, a leste de Recife: fica Recife.
        self.assertEqual(indice.achar(-7.93, -34.857)["nome"], "Recife")
        # Noronha (sem contorno no PE falso): longe demais, None.
        self.assertIsNone(indice.achar(-3.85, -32.42))

    def test_uf_pelo_codigo(self):
        self.assertEqual(PE_FALSO[0]["uf"], "PE")
        pb = municipios(quadrado(2507507, "João Pessoa", -7.25, -34.95, -7.05, -34.79))
        self.assertEqual(pb[0]["uf"], "PB")

    def test_municipio_grande_em_varias_celulas(self):
        # Um município de 3° x 3° passa por várias células de 0,5°: o ponto
        # é achado em qualquer uma delas.
        grande = municipios(quadrado(1500000, "Grande", -6.0, -55.0, -3.0, -52.0))
        indice = gb.IndiceMunicipios(grande)
        for lat, lon in ((-5.9, -54.9), (-3.1, -52.1), (-4.5, -53.5)):
            self.assertEqual(indice.achar(lat, lon)["nome"], "Grande")


class TesteFiltrosOsmium(unittest.TestCase):

    def test_mesmos_lugares_das_consultas(self):
        # Cada par chave=valor das consultas do Overpass aparece nos filtros
        # do osmium, e vice-versa: as duas fontes pedem os mesmos lugares.
        def pares_overpass():
            pares = set()
            for filtros in gb.CONSULTAS.values():
                for filtro in filtros:
                    chave, valor = filtro.split('"')[1], filtro.split('"')[3]
                    pares.add((chave, valor))
            return pares

        pares_osmium = set()
        for filtro in gb.FILTROS_OSMIUM:
            chave, valores = filtro.removeprefix("nwr/").split("=")
            pares_osmium |= {(chave, v) for v in valores.split(",")}
        self.assertEqual(pares_osmium, pares_overpass())


class BrasilFalso:
    """Um contorno do Brasil de mentira: tudo a leste da longitude -36,20 (a
    borda oeste de Caruaru no IBGE falso) é Brasil, inclusive o mar."""

    def contem(self, lat, lon):
        return lon > -36.20


class TesteMunicipioNoBrasil(unittest.TestCase):

    def test_dentro_perto_vizinho_e_fora(self):
        indice = gb.IndiceMunicipios(PE_FALSO)
        brasil = BrasilFalso()
        m, situacao = gb.municipio_no_brasil(indice, -8.13, -34.90, brasil)
        self.assertEqual((m["nome"], situacao), ("Recife", "dentro"))
        m, situacao = gb.municipio_no_brasil(indice, -7.93, -34.857, brasil)
        self.assertEqual((m["nome"], situacao), ("Recife", "perto"))
        self.assertEqual(gb.municipio_no_brasil(indice, -8.12, -36.23, brasil),
                         (None, "vizinho"))
        self.assertEqual(gb.municipio_no_brasil(indice, -3.85, -32.42, brasil),
                         (None, "fora"))
        # Sem o contorno do Brasil, o "perto" vira "vizinho" (fica de fora).
        self.assertEqual(gb.municipio_no_brasil(indice, -7.93, -34.857, None),
                         (None, "vizinho"))

    def test_localizar_diz_se_e_dentro_ou_perto(self):
        indice = gb.IndiceMunicipios(PE_FALSO)
        self.assertEqual(indice.localizar(-8.13, -34.90)[1], True)
        self.assertEqual(indice.localizar(-7.93, -34.857)[1], False)
        self.assertEqual(indice.localizar(-3.85, -32.42), (None, False))


class TesteGeofabrik(unittest.TestCase):
    """O caminho do arquivo .osm.pbf, com o IBGE, o osmium e o contorno do
    Brasil falsos."""

    def setUp(self):
        self.pasta = Path(tempfile.mkdtemp()) / "busca"
        self.pe = municipios(RECIFE, JABOATAO, IPOJUCA, CARUARU)
        self.pb = municipios(quadrado(2507507, "João Pessoa", -7.25, -34.95, -7.05, -34.79))
        self.elementos = [
            no(1, -8.06, -34.88, place="city", name="Recife", population="1488920"),
            no(2, -8.17, -34.92, place="city", name="Jaboatão dos Guararapes"),
            no(3, -8.40, -35.06, place="town", name="Ipojuca"),
            no(4, -8.28, -35.97, place="city", name="Caruaru"),
            no(5, -8.13, -34.90, place="suburb", name="Boa Viagem"),
            area(6, -8.50, -35.00, natural="beach", name="Porto de Galinhas"),
            # Da Paraíba: fica fora do arquivo de PE.
            no(7, -7.12, -34.86, place="city", name="João Pessoa"),
            # Longe de tudo (no meio do mar): fora do Brasil.
            no(8, -5.00, -30.00, place="locality", name="Alto-mar"),
        ]

    def ibge_falso(self, uf):
        return {"PE": self.pe, "PB": self.pb}.get(uf, [])

    def extrair_falso(self, pbf, filtros):
        self.filtros_pedidos = filtros
        return self.elementos

    def gerar(self, ufs=("PE",), **kw):
        return gb.gerar_pelo_pbf(list(ufs), Path("/tmp/falso.osm.pbf"), pasta=self.pasta,
                                 baixar_ibge=kw.pop("baixar_ibge", self.ibge_falso),
                                 extrair=kw.pop("extrair", self.extrair_falso),
                                 contorno=kw.pop("contorno", lambda pbf: BrasilFalso()),
                                 **kw)

    def test_lado_de_la_da_fronteira_nao_entra(self):
        # Um bairro uns 4 km a oeste de Caruaru, no "país vizinho" do
        # BrasilFalso: perto de um município do IBGE, mas fora do Brasil.
        # Antes de 08/12, ele entrava como bairro de Caruaru.
        self.elementos.append(no(9, -8.12, -36.23, place="suburb", name="Barrio Vecino"))
        self.elementos.append(no(10, -8.13, -34.855, place="locality", name="Pedra no Mar"))
        falharam, _ = self.gerar()
        self.assertEqual(falharam, [])
        texto = (self.pasta / "PE.json").read_text(encoding="utf-8")
        self.assertNotIn("Barrio Vecino", texto)
        # Um ponto no mar, uns 500 m a leste de Recife, é do Brasil: entra.
        self.assertIn("Pedra no Mar", texto)

    def ler(self, uf="PE"):
        return json.loads((self.pasta / f"{uf}.json").read_text(encoding="utf-8"))

    def test_separa_os_estados_pelo_ibge(self):
        falharam, total = self.gerar()
        self.assertEqual(falharam, [])
        self.assertGreater(total, 0)
        lugares = self.ler()["lugares"]
        self.assertEqual(sorted(c["nome"] for c in lugares["cidades"]),
                         ["Caruaru", "Ipojuca", "Jaboatão dos Guararapes", "Recife"])
        self.assertEqual(lugares["bairros"][0]["municipio"], "Recife")
        self.assertEqual(lugares["praias"][0]["municipio"], "Ipojuca")
        # João Pessoa e o ponto no mar não entram no arquivo de PE.
        texto = (self.pasta / "PE.json").read_text(encoding="utf-8")
        self.assertNotIn("João Pessoa", texto)
        self.assertNotIn("Alto-mar", texto)
        self.assertFalse((self.pasta / "PB.json").exists())
        # Pede ao osmium os filtros da busca.
        self.assertEqual(self.filtros_pedidos, gb.FILTROS_OSMIUM)

    def test_dois_estados_de_uma_vez(self):
        falharam, _ = self.gerar(ufs=("PE", "PB"))
        self.assertEqual(falharam, [])
        self.assertEqual([c["nome"] for c in self.ler("PB")["lugares"]["cidades"]],
                         ["João Pessoa"])

    def test_estado_sem_lugares_cai_na_trava(self):
        # Pedir AL com um arquivo sem nada de AL: nenhuma cidade, não grava.
        falharam, _ = self.gerar(ufs=("PE", "AL"))
        self.assertEqual(falharam, ["AL"])
        self.assertTrue((self.pasta / "PE.json").exists())
        self.assertFalse((self.pasta / "AL.json").exists())

    def test_ibge_ou_osmium_fora_nao_grava_nada(self):
        def ibge_quebrado(uf):
            raise RuntimeError("IBGE indisponível: HTTP 503")

        def osmium_quebrado(pbf, filtros):
            raise RuntimeError("osmium tags-filter falhou: arquivo cortado")

        for kw in ({"baixar_ibge": ibge_quebrado}, {"extrair": osmium_quebrado}):
            falharam, total = self.gerar(ufs=("PE", "PB"), **kw)
            self.assertEqual((falharam, total), (["PE", "PB"], 0))
            self.assertFalse(self.pasta.exists())

    def test_ibge_dos_27_estados(self):
        pedidos = []

        def ibge_contando(uf):
            pedidos.append(uf)
            return self.ibge_falso(uf)

        self.gerar(baixar_ibge=ibge_contando)
        self.assertEqual(sorted(pedidos), sorted(gb.gc.UFS))


class TesteArquivo(unittest.TestCase):

    def setUp(self):
        self.pasta = Path(tempfile.mkdtemp()) / "busca"
        # 30 municípios em faixas de 0,1° de latitude; 25 deles com a sede
        # mapeada, mais 30 povoados (um por faixa) e uma praia.
        self.municipios = municipios(*[
            quadrado(2600000 + i, f"Cidade {i}", -8.05 - i / 10, -35.5,
                     -7.95 - i / 10, -34.5) for i in range(30)])
        self.cidades = [no(100 + i, -8.0 - i / 10, -35.0, place="town",
                           name=f"Cidade {i}") for i in range(25)]
        self.povoados = [no(500 + i, -8.0 - i / 10, -35.2, place="hamlet",
                            name=f"Povoado {i}") for i in range(30)]
        self.praias = [area(900, -8.4, -35.06, natural="beach", name="Praia A")]

    def baixar_falso(self, consulta):
        """Devolve a resposta da consulta pedida, como o servidor faria: as
        cidades na de cidades e vilas, os povoados na de povoados, as praias
        na de praias; as outras vêm vazias, só com a área do estado."""
        if '"place"="town"' in consulta:
            return {"elements": [AREA] + self.cidades}
        if '"place"="hamlet"' in consulta:
            return {"elements": [AREA] + self.povoados}
        if '"natural"="beach"' in consulta:
            return {"elements": [AREA] + self.praias}
        return {"elements": [AREA]}

    def gerar(self, **kw):
        return gb.gerar_uf("PE", pasta=self.pasta, baixar=self.baixar_falso,
                           pausa=0, baixar_ibge=lambda uf: self.municipios,
                           espera_extra=0, **kw)

    def ler(self):
        return json.loads((self.pasta / "PE.json").read_text(encoding="utf-8"))

    def test_seis_consultas_com_o_retangulo(self):
        consultas = []

        def baixar_contando(consulta):
            consultas.append(consulta)
            return self.baixar_falso(consulta)

        gb.gerar_uf("PE", pasta=self.pasta, baixar=baixar_contando, pausa=0,
                    baixar_ibge=lambda uf: self.municipios, espera_extra=0)
        self.assertEqual(len(consultas), 6)
        # Os 30 municípios falsos vão de -10.95 a -7.95 de latitude e de
        # -35.5 a -34.5 de longitude; com a folga de 0,1°:
        for consulta in consultas:
            self.assertIn("(area.uf)(-11.0500,-35.6000,-7.8500,-34.4000);", consulta)

    def test_rodada_extra_salva_o_estado(self):
        # Todos os servidores falham na primeira vez (internet caiu) e
        # respondem na rodada extra: o estado é gravado.
        falhas = {"cidades e vilas": 1}

        def baixar_instavel(consulta):
            if '"place"="town"' in consulta and falhas["cidades e vilas"]:
                falhas["cidades e vilas"] -= 1
                raise RuntimeError("Overpass indisponível: Temporary failure "
                                   "in name resolution")
            return self.baixar_falso(consulta)

        with mock.patch.object(gb.time, "sleep") as dormir:
            tamanho = gb.gerar_uf("PE", pasta=self.pasta, baixar=baixar_instavel,
                                  pausa=0, baixar_ibge=lambda uf: self.municipios)
        self.assertIsNotNone(tamanho)
        self.assertEqual(len(self.ler()["lugares"]["cidades"]), 25)
        dormir.assert_any_call(gb.ESPERA_RODADA_EXTRA)
        self.assertEqual(gb.ESPERA_RODADA_EXTRA, 120)

    def test_rodada_extra_desiste_na_segunda_falha(self):
        chamadas = []

        def baixar_quebrado(consulta):
            chamadas.append(consulta)
            raise RuntimeError("Overpass indisponível: HTTP 504")

        self.assertIsNone(gb.gerar_uf("PE", pasta=self.pasta, baixar=baixar_quebrado,
                                      pausa=0, baixar_ibge=lambda uf: self.municipios,
                                      espera_extra=0))
        # A primeira consulta foi tentada duas vezes (normal + rodada
        # extra), e as outras nem chegaram a ser pedidas.
        self.assertEqual(len(chamadas), 2)
        self.assertFalse((self.pasta / "PE.json").exists())

    def test_gera_json_valido(self):
        tamanho = self.gerar()
        self.assertIsNotNone(tamanho)
        self.assertEqual((self.pasta / "PE.json").stat().st_size, tamanho)
        dados = self.ler()
        self.assertEqual(dados["formato"], 1)
        self.assertEqual(dados["uf"], "PE")
        self.assertIn("OpenStreetMap", dados["fonte"])
        self.assertIn("IBGE", dados["fonte"])
        self.assertEqual(list(dados["lugares"]), gb.GRUPOS)
        self.assertEqual(len(dados["lugares"]["cidades"]), 25)
        self.assertEqual(len(dados["lugares"]["povoados"]), 30)
        self.assertEqual(dados["lugares"]["praias"][0]["municipio"], "Cidade 4")
        self.assertEqual(dados["lugares"]["povoados"][29]["municipio"], "Cidade 29")
        self.assertEqual(dados["lugares"]["bairros"], [])

    def test_um_lugar_por_linha(self):
        self.gerar()
        linhas = (self.pasta / "PE.json").read_text(encoding="utf-8").splitlines()
        self.assertEqual(sum(1 for l in linhas if l.startswith('{"id":')), 25 + 30 + 1)

    def test_mesmo_conteudo_mesmo_arquivo(self):
        self.gerar()
        primeiro = (self.pasta / "PE.json").read_bytes()
        self.gerar()
        self.assertEqual((self.pasta / "PE.json").read_bytes(), primeiro)

    def test_trava_sem_cidades(self):
        self.cidades = []
        self.assertIsNone(self.gerar())
        self.assertFalse((self.pasta / "PE.json").exists())

    def test_trava_queda_grande_e_forcar(self):
        self.gerar()
        self.povoados = self.povoados[:10]  # 30 → 10 povoados
        self.assertIsNone(self.gerar())
        self.assertEqual(len(self.ler()["lugares"]["povoados"]), 30)  # antigo intacto
        self.assertIsNotNone(self.gerar(forcar=True))
        self.assertEqual(len(self.ler()["lugares"]["povoados"]), 10)

    def test_resposta_ruim_nao_grava(self):
        def baixar_quebrado(consulta):
            raise RuntimeError("Overpass indisponível: HTTP 504")
        self.assertIsNone(gb.gerar_uf("PE", pasta=self.pasta, baixar=baixar_quebrado,
                                      pausa=0, baixar_ibge=lambda uf: self.municipios,
                                      espera_extra=0))
        self.assertFalse((self.pasta / "PE.json").exists())

    def test_ibge_fora_nem_consulta_o_overpass(self):
        def ibge_quebrado(uf):
            raise RuntimeError("IBGE indisponível: HTTP 503")
        overpass = mock.MagicMock()
        self.assertIsNone(gb.gerar_uf("PE", pasta=self.pasta, baixar=overpass,
                                      pausa=0, baixar_ibge=ibge_quebrado,
                                      espera_extra=0))
        overpass.assert_not_called()
        self.assertFalse((self.pasta / "PE.json").exists())


class TesteLinhaDeComando(unittest.TestCase):

    def test_regiao_e_total(self):
        with mock.patch.object(gb, "gerar_uf", return_value=1024) as gerar, \
                mock.patch.object(gb.time, "sleep"):
            self.assertEqual(gb.principal(["--regiao", "sul"]), 0)
        self.assertEqual([c.args[0] for c in gerar.call_args_list], ["PR", "RS", "SC"])

    def test_falha_devolve_1(self):
        with mock.patch.object(gb, "gerar_uf", side_effect=[1024, None]), \
                mock.patch.object(gb.time, "sleep"):
            self.assertEqual(gb.principal(["PE", "PB"]), 1)

    def test_pasta_de_teste(self):
        pasta = Path(tempfile.mkdtemp())
        with mock.patch.object(gb, "gerar_uf", return_value=1024) as gerar, \
                mock.patch.object(gb.time, "sleep"):
            gb.principal(["PE", "--pasta", str(pasta)])
        self.assertEqual(gerar.call_args.kwargs["pasta"], pasta)

    def test_pbf_usa_o_caminho_da_geofabrik(self):
        with mock.patch.object(gb, "gerar_pelo_pbf", return_value=([], 2048)) as pbf, \
                mock.patch.object(gb, "gerar_uf") as overpass:
            self.assertEqual(gb.principal(["--regiao", "sul", "--pbf", "~/osm/sul.osm.pbf"]), 0)
        overpass.assert_not_called()
        self.assertEqual(pbf.call_args.args[0], ["PR", "RS", "SC"])
        # O "~" vira a pasta pessoal.
        self.assertEqual(pbf.call_args.args[1], Path("~/osm/sul.osm.pbf").expanduser())

    def test_pbf_com_falha_devolve_1(self):
        with mock.patch.object(gb, "gerar_pelo_pbf", return_value=(["AL"], 2048)):
            self.assertEqual(gb.principal(["PE", "AL", "--pbf", "/tmp/x.osm.pbf"]), 1)


class TesteIndiceComBusca(unittest.TestCase):
    """O atualizar_indice.py passa a olhar a pasta busca/ também."""

    def test_busca_entra_sem_bbox(self):
        raiz = Path(tempfile.mkdtemp())
        (raiz / "busca").mkdir()
        (raiz / "busca" / "PE.json").write_text(
            '{"formato":1,"lugares":{"cidades":[]}}', encoding="utf-8")
        indice.atualizar(raiz, datetime(2026, 11, 22, 12, 0, tzinfo=indice.BRASILIA))
        arquivos = json.loads((raiz / "indice.json").read_text(encoding="utf-8"))["arquivos"]
        self.assertEqual(arquivos["busca/PE.json"]["versao"], 202611221200)
        self.assertNotIn("bbox", arquivos["busca/PE.json"])


if __name__ == "__main__":
    unittest.main()
