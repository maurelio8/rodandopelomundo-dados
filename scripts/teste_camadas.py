"""
scripts/teste_camadas.py

Testes dos dois scripts, sem internet (o Overpass é trocado por respostas
falsas). Usa o unittest, que já vem com o Python.

Rodar a partir da raiz do repositório:

    python3 -m unittest discover -s scripts -p "teste_*.py" -v
"""

import io
import json
import re
import tempfile
import unittest
import urllib.error
from unittest import mock
from datetime import datetime
from pathlib import Path

import atualizar_indice as indice
import comparar_camadas as cc
import gerar_camadas as g


def no(id_, lat, lon, **tags):
    """Um ponto (node) falso do Overpass, com as etiquetas dadas."""
    return {"type": "node", "id": id_, "lat": lat, "lon": lon, "tags": tags}


def area(id_, lat, lon, **tags):
    """Uma área (way) falsa do Overpass: a posição vem no "center"."""
    return {"type": "way", "id": id_, "center": {"lat": lat, "lon": lon},
            "tags": tags}


class TesteClassificar(unittest.TestCase):
    """As mesmas regras do app (test/camadas_osm_test.dart), mais as
    borracharias."""

    def test_camadas_basicas(self):
        self.assertEqual(g.classificar({"barrier": "toll_booth"}), "pedagios")
        self.assertEqual(g.classificar({"amenity": "fuel"}), "postos")
        self.assertEqual(g.classificar({"shop": "motorcycle"}), "oficinasMoto")
        self.assertEqual(g.classificar({"shop": "motorcycle_repair"}), "oficinasMoto")
        self.assertEqual(g.classificar({"amenity": "motorcycle_parking"}),
                         "estacionamentoMoto")
        self.assertEqual(
            g.classificar({"amenity": "parking", "motorcycle": "designated"}),
            "estacionamentoMoto")
        self.assertEqual(g.classificar({"tourism": "viewpoint"}), "mirantes")
        self.assertEqual(g.classificar({"traffic_calming": "bump"}), "lombadas")

    def test_pedagio_ganha_do_posto(self):
        self.assertEqual(
            g.classificar({"amenity": "fuel", "barrier": "toll_booth"}), "pedagios")

    def test_fora_das_camadas(self):
        self.assertIsNone(g.classificar({"traffic_calming": "rumble_strip"}))
        self.assertIsNone(g.classificar({"amenity": "parking"}))
        self.assertIsNone(g.classificar({"shop": "car_repair", "name": "Auto Center"}))

    def test_borracharias(self):
        self.assertEqual(g.classificar({"shop": "tyres"}), "borracharias")
        self.assertEqual(
            g.classificar({"shop": "car_repair", "name": "BORRACHARIA DO ZÉ"}),
            "borracharias")
        # Oficina de moto com "borracharia" no nome continua oficina de moto.
        self.assertEqual(
            g.classificar({"shop": "motorcycle_repair", "name": "Borracharia Moto"}),
            "oficinasMoto")


class TesteExtras(unittest.TestCase):

    def test_posto_24h_pelo_horario_e_pelo_nome(self):
        self.assertEqual(
            g.extras("postos", {"brand": "Shell", "opening_hours": "24/7"}),
            {"marca": "Shell", "h24": True})
        self.assertEqual(g.extras("postos", {"name": "Posto 24 Horas"}), {"h24": True})
        self.assertEqual(g.extras("postos", {"opening_hours": "Mo-Sa 06:00-22:00"}), {})

    def test_borracharia_24h(self):
        self.assertEqual(g.extras("borracharias", {"name": "Borracharia 24h"}),
                         {"h24": True})
        self.assertEqual(g.extras("borracharias", {"name": "Borracharia 2400"}), {})

    def test_estacionamento(self):
        self.assertEqual(
            g.extras("estacionamentoMoto", {"capacity": "20", "fee": "yes"}),
            {"vagas": 20, "pago": True})
        self.assertEqual(g.extras("estacionamentoMoto", {"fee": "no"}), {"pago": False})
        self.assertEqual(g.extras("estacionamentoMoto", {"capacity": "muitas"}), {})

    def test_mirante_altitude_solta(self):
        self.assertEqual(g.extras("mirantes", {"ele": "850 m"}), {"altitude": 850})
        self.assertEqual(g.extras("mirantes", {"ele": "1012,6"}), {"altitude": 1013})
        self.assertEqual(g.extras("mirantes", {"ele": "alto"}), {})

    def test_lombada_so_tipos_especiais(self):
        self.assertEqual(g.extras("lombadas", {"traffic_calming": "table"}),
                         {"tipo": "table"})
        self.assertEqual(g.extras("lombadas", {"traffic_calming": "bump"}), {})

    def test_oficina_loja(self):
        self.assertEqual(g.extras("oficinasMoto", {"shop": "motorcycle"}), {"loja": True})
        self.assertEqual(g.extras("oficinasMoto", {"shop": "motorcycle_repair"}), {})


class TesteResposta(unittest.TestCase):

    def test_le_ponto_e_area(self):
        lugares = g.ler_resposta({"elements": [
            no(1, -8.051234567, -34.9, amenity="fuel", name=" Posto A "),
            area(2, -8.2, -35.0, amenity="motorcycle_parking"),
            {"type": "node", "id": 3, "tags": {"amenity": "fuel"}},  # sem posição
            no(4, -8.3, -35.1, amenity="bench"),                       # nenhuma camada
        ]})
        self.assertEqual(len(lugares), 2)
        self.assertEqual(lugares[0], {"_camada": "postos", "id": "n1",
                                      "lat": -8.05123, "lon": -34.9,
                                      "nome": "Posto A"})
        self.assertEqual(lugares[1]["id"], "w2")

    def test_resposta_pela_metade_lanca_erro(self):
        with self.assertRaises(ValueError):
            g.ler_resposta({"remark": "runtime error: Query timed out", "elements": []})

    def test_consulta_tem_area_do_estado(self):
        consulta = g.consulta_overpass("PE", "borracharias")
        self.assertIn('area["ISO3166-2"="BR-PE"]->.uf;', consulta)
        self.assertIn(".uf out ids;", consulta)
        self.assertIn('nwr["shop"="tyres"](area.uf);', consulta)
        self.assertIn('["name"~"borrach",i](area.uf);', consulta)


class TesteRegioes(unittest.TestCase):

    def test_cada_estado_em_uma_regiao(self):
        todos = [uf for ufs in g.REGIOES.values() for uf in ufs]
        self.assertEqual(sorted(todos), sorted(g.UFS))  # nenhum faltando ou repetido

    def test_linha_de_comando_com_regiao(self):
        with mock.patch.object(g, "gerar_uf", return_value=True) as gerar, \
                mock.patch.object(g.time, "sleep"):
            self.assertEqual(g.principal(["--regiao", "sul"]), 0)
        self.assertEqual([c.args[0] for c in gerar.call_args_list], ["PR", "RS", "SC"])


class TesteServidor(unittest.TestCase):
    """O download, com a internet trocada por respostas falsas."""

    AREA = {"type": "area", "id": 3600000001}

    def test_problema_na_resposta(self):
        ok = {"elements": [self.AREA]}
        self.assertIsNone(g.problema_na_resposta(ok))
        self.assertIn("área", g.problema_na_resposta({"elements": []}))
        self.assertIn("metade", g.problema_na_resposta(
            {"remark": "runtime error: Query timed out", "elements": [self.AREA]}))
        self.assertIsNotNone(g.problema_na_resposta([]))

    @staticmethod
    def resposta(dados):
        """Uma resposta HTTP falsa, que funciona no "with urlopen(...)"."""
        r = io.BytesIO(json.dumps(dados).encode("utf-8"))
        return mock.MagicMock(__enter__=lambda *a: r, __exit__=lambda *a: False)

    def test_502_e_sem_area_passam_para_o_proximo_servidor(self):
        boa = {"elements": [self.AREA, {"type": "node", "id": 1, "lat": 1.0,
                                        "lon": 2.0, "tags": {"amenity": "fuel"}}]}
        chamadas = [
            urllib.error.HTTPError(g.SERVIDORES[0], 502, "Bad Gateway", None, None),
            self.resposta({"elements": []}),   # espelho sem a área do estado
            self.resposta(boa),                # terceiro servidor responde certo
        ]

        def urlopen_falso(pedido, timeout):
            item = chamadas.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        with mock.patch.object(g, "esperar_vaga"), \
                mock.patch.object(g.urllib.request, "urlopen", urlopen_falso):
            self.assertEqual(g.baixar_overpass("consulta"), boa)
        self.assertEqual(chamadas, [])

    def test_esperar_vaga_usa_o_tempo_do_servidor(self):
        texto = b"Rate limit: 2\nSlot available after: 2026-11-06T19:00:12Z, in 7 seconds.\n"
        resposta = mock.MagicMock(__enter__=lambda *a: io.BytesIO(texto),
                                  __exit__=lambda *a: False)
        with mock.patch.object(g.urllib.request, "urlopen", return_value=resposta), \
                mock.patch.object(g.time, "sleep") as dormir:
            g.esperar_vaga(g.SERVIDORES[0])
        dormir.assert_called_once_with(8)

    def test_esperar_vaga_com_vaga_livre_nao_espera(self):
        texto = b"Rate limit: 2\n2 slots available now.\n"
        resposta = mock.MagicMock(__enter__=lambda *a: io.BytesIO(texto),
                                  __exit__=lambda *a: False)
        with mock.patch.object(g.urllib.request, "urlopen", return_value=resposta), \
                mock.patch.object(g.time, "sleep") as dormir:
            g.esperar_vaga(g.SERVIDORES[0])
        dormir.assert_not_called()


class TesteArquivo(unittest.TestCase):

    def setUp(self):
        self.pasta = Path(tempfile.mkdtemp()) / "camadas"
        # Uma resposta falsa por camada: alguns postos e um pedágio que
        # também é posto (aparece nas duas consultas e deve sair uma vez só).
        self.respostas = {
            "postos": [no(10 + i, -8.0 - i / 100, -35.0, amenity="fuel")
                       for i in range(30)]
                      + [no(99, -8.5, -35.5, amenity="fuel", barrier="toll_booth")],
            "pedagios": [no(99, -8.5, -35.5, amenity="fuel", barrier="toll_booth")],
        }

    def baixar_falso(self, consulta):
        """Devolve a resposta da camada que aparece na consulta."""
        for camada, filtros in g.CAMADAS.items():
            if filtros[0] in consulta:
                return {"elements": self.respostas.get(camada, [])}
        return {"elements": []}

    def gerar(self, **kw):
        return g.gerar_uf("PE", pasta=self.pasta, baixar=self.baixar_falso,
                          pausa=0, **kw)

    def ler(self):
        return json.loads((self.pasta / "PE.json").read_text(encoding="utf-8"))

    def test_gera_json_valido_sem_repetidos(self):
        self.assertTrue(self.gerar())
        dados = self.ler()
        self.assertEqual(dados["formato"], 1)
        self.assertEqual(list(dados["camadas"]), list(g.CAMADAS))
        self.assertEqual(len(dados["camadas"]["postos"]), 30)
        self.assertEqual([p["id"] for p in dados["camadas"]["pedagios"]], ["n99"])
        self.assertEqual(dados["camadas"]["borracharias"], [])

    def test_mesmo_conteudo_mesmo_arquivo(self):
        self.gerar()
        primeiro = (self.pasta / "PE.json").read_bytes()
        self.gerar()
        self.assertEqual((self.pasta / "PE.json").read_bytes(), primeiro)

    def test_trava_sem_postos(self):
        self.respostas = {}
        self.assertFalse(self.gerar())
        self.assertFalse((self.pasta / "PE.json").exists())

    def test_trava_queda_grande_e_forcar(self):
        self.gerar()
        self.respostas["postos"] = self.respostas["postos"][:10]  # 30 → 10 postos
        self.assertFalse(self.gerar())
        self.assertEqual(len(self.ler()["camadas"]["postos"]), 30)  # antigo intacto
        self.assertTrue(self.gerar(forcar=True))
        self.assertEqual(len(self.ler()["camadas"]["postos"]), 10)


class TesteIndice(unittest.TestCase):

    def setUp(self):
        self.raiz = Path(tempfile.mkdtemp())
        (self.raiz / "camadas").mkdir()
        self.pe = self.raiz / "camadas" / "PE.json"
        self.escrever_pe(-8.12345)

    def escrever_pe(self, lat):
        self.pe.write_text(json.dumps({"formato": 1, "camadas": {
            "postos": [{"id": "n1", "lat": lat, "lon": -34.9},
                       {"id": "n2", "lat": -3.85, "lon": -32.42}]}}),
            encoding="utf-8")

    def ler(self):
        return json.loads((self.raiz / "indice.json").read_text(encoding="utf-8"))

    def test_versao_so_sobe_quando_muda(self):
        dia1 = datetime(2026, 11, 6, 20, 0, tzinfo=indice.BRASILIA)
        dia2 = datetime(2026, 12, 1, 6, 17, tzinfo=indice.BRASILIA)
        self.assertTrue(indice.atualizar(self.raiz, dia1))
        self.assertEqual(self.ler()["arquivos"]["camadas/PE.json"]["versao"],
                         202611062000)
        # Nada mudou: não regrava.
        self.assertFalse(indice.atualizar(self.raiz, dia2))
        # Mudou: a versão sobe.
        self.escrever_pe(-8.2)
        self.assertTrue(indice.atualizar(self.raiz, dia2))
        self.assertEqual(self.ler()["arquivos"]["camadas/PE.json"]["versao"],
                         202612010617)

    def test_bbox_cobre_todos_os_pontos(self):
        indice.atualizar(self.raiz, datetime(2026, 11, 6, tzinfo=indice.BRASILIA))
        self.assertEqual(self.ler()["arquivos"]["camadas/PE.json"]["bbox"],
                         [-8.124, -34.9, -3.85, -32.42])

    def test_eventos_entram_e_arquivo_apagado_sai(self):
        (self.raiz / "eventos").mkdir()
        (self.raiz / "eventos" / "agenda.json").write_text("{}", encoding="utf-8")
        indice.atualizar(self.raiz, datetime(2026, 11, 6, tzinfo=indice.BRASILIA))
        arquivos = self.ler()["arquivos"]
        self.assertIn("eventos/agenda.json", arquivos)
        self.assertNotIn("bbox", arquivos["eventos/agenda.json"])
        self.pe.unlink()
        indice.atualizar(self.raiz, datetime(2026, 11, 7, tzinfo=indice.BRASILIA))
        self.assertNotIn("camadas/PE.json", self.ler()["arquivos"])



# ---------------------------------------------------------------------------
# Caminho da Geofabrik (08/12): filtros do osmium, estados pelo IBGE e a
# trava da estrutura (o contrato com o app)
# ---------------------------------------------------------------------------


def _pares_do_filtro_overpass(filtro):
    """Um filtro do Overpass das CAMADAS → (tipos, lista de etiquetas de
    exemplo que passam nele). Ex.:
        'nwr["shop"~"^(motorcycle|motorcycle_repair)$"]' →
        ("nwr", [{"shop": "motorcycle"}, {"shop": "motorcycle_repair"}])
        'nwr["shop"="car_repair"]["name"~"borrach",i]' →
        ("nwr", [{"shop": "car_repair", "name": "Borracharia"}])"""
    tipos = filtro.split("[", 1)[0]
    exemplos = [{}]
    for chave, operador, valor in re.findall(r'\["([^"]+)"(=|~)"([^"]+)"', filtro):
        if operador == "=":
            valores = [valor]
        elif valor.startswith("^("):
            valores = valor[2:-2].split("|")
        else:
            valores = [valor.capitalize() + "aria"]  # "borrach" → "Borracharia"
        exemplos = [{**e, chave: v} for e in exemplos for v in valores]
    return tipos, exemplos


def _passa_no_osmium(tipo, tags):
    """Imita o osmium tags-filter com os FILTROS_OSMIUM: o objeto do [tipo]
    ("n", "w" ou "r") passa se algum filtro tiver o tipo dele e um par
    chave=valor igual ao dele."""
    for filtro in g.FILTROS_OSMIUM:
        tipos, condicao = filtro.split("/", 1)
        chave, valores = condicao.split("=", 1)
        if tipo in tipos and tags.get(chave) in valores.split(","):
            return True
    return False


class TesteFiltrosOsmium(unittest.TestCase):

    def test_todo_lugar_do_overpass_passa_no_osmium(self):
        # Cada consulta do Overpass, com cada tipo que ela aceita, tem que
        # passar no filtro do osmium (o osmium pode trazer A MAIS, nunca a
        # menos: quem separa depois é o classificar).
        conferidos = 0
        for camada, filtros in g.CAMADAS.items():
            for filtro in filtros:
                tipos, exemplos = _pares_do_filtro_overpass(filtro)
                letras = "nwr" if tipos == "nwr" else "n"
                for tags in exemplos:
                    self.assertEqual(g.classificar(tags), camada, tags)
                    for letra in letras:
                        self.assertTrue(_passa_no_osmium(letra, tags), (letra, tags))
                        conferidos += 1
        self.assertGreater(conferidos, 30)

    def test_lombada_so_como_ponto_no_osmium(self):
        self.assertTrue(_passa_no_osmium("n", {"traffic_calming": "bump"}))
        self.assertFalse(_passa_no_osmium("w", {"traffic_calming": "bump"}))
        self.assertFalse(_passa_no_osmium("n", {"traffic_calming": "rumble_strip"}))


class TesteSoPonto(unittest.TestCase):

    def test_via_com_traffic_calming_nao_vira_lombada(self):
        lugares = g.ler_resposta({"elements": [
            no(1, -8.1, -35.0, traffic_calming="hump"),
            area(2, -8.2, -35.0, highway="service", traffic_calming="hump"),
            {"type": "relation", "id": 3, "center": {"lat": -8.3, "lon": -35.0},
             "tags": {"traffic_calming": "table"}},
        ]})
        self.assertEqual([l["id"] for l in lugares], ["n1"])

    def test_outras_camadas_aceitam_area_e_conjunto(self):
        lugares = g.ler_resposta({"elements": [
            area(2, -8.2, -35.0, amenity="fuel"),
            {"type": "relation", "id": 3, "center": {"lat": -8.3, "lon": -35.0},
             "tags": {"amenity": "fuel", "type": "site"}},
        ]})
        self.assertEqual([l["id"] for l in lugares], ["w2", "r3"])


class TesteEstrutura(unittest.TestCase):
    """A trava da estrutura: o contrato com o app (arquivos_camadas.dart)."""

    def arquivo_bom(self):
        por_camada = g.separar_por_camada(g.ler_resposta({"elements": [
            no(1, -8.1, -35.0, amenity="fuel", brand="Shell", opening_hours="24/7"),
            area(2, -8.2, -35.1, amenity="motorcycle_parking", capacity="20", fee="no"),
            no(3, -8.3, -35.2, tourism="viewpoint", ele="850"),
            no(4, -8.4, -35.3, traffic_calming="table"),
            no(5, -8.5, -35.4, shop="motorcycle", name="Loja"),
            no(6, -8.6, -35.5, barrier="toll_booth", operator="Rota"),
            no(7, -8.7, -35.6, shop="tyres", name="Borracharia 24h"),
        ]}))
        return json.loads(g.montar_texto("PE", por_camada))

    def test_arquivo_gerado_segue_o_contrato(self):
        self.assertEqual(g.problemas_de_estrutura(self.arquivo_bom(), "PE"), [])

    def test_arquivo_publicado_segue_o_contrato(self):
        # O PE.json publicado no repositório (o de 07/11, gerado pelo
        # Overpass, até a troca): se este teste falhar, o contrato daqui
        # ficou diferente do arquivo que o app já lê.
        publicado = g.PASTA_CAMADAS / "PE.json"
        if not publicado.exists():
            self.skipTest("camadas/PE.json não está nesta cópia do repositório")
        dados = json.loads(publicado.read_text(encoding="utf-8"))
        self.assertEqual(g.problemas_de_estrutura(dados, "PE"), [])

    def test_acha_cada_quebra_de_contrato(self):
        casos = {
            # campo renomeado: "marca" virou "bandeira"
            "fora do contrato 'bandeira'":
                lambda d: d["camadas"]["postos"][0].update(bandeira=d["camadas"]["postos"][0].pop("marca")),
            "vagas = True não é int":
                lambda d: d["camadas"]["estacionamentoMoto"][0].update(vagas=True),
            "h24 = False (só pode ser true)":
                lambda d: d["camadas"]["postos"][0].update(h24=False),
            "tipo = 'bump'":
                lambda d: d["camadas"]["lombadas"][0].update(tipo="bump"),
            "altitude = '850' não é int":
                lambda d: d["camadas"]["mirantes"][0].update(altitude="850"),
            "sem lat":
                lambda d: d["camadas"]["pedagios"][0].pop("lat"),
            "id fora do padrão":
                lambda d: d["camadas"]["pedagios"][0].update(id="123"),
            "camadas [":
                lambda d: d["camadas"].pop("borracharias"),
            "formato 2":
                lambda d: d.update(formato=2),
            "uf 'PB'":
                lambda d: d.update(uf="PB"),
        }
        for esperado, estragar in casos.items():
            with self.subTest(esperado):
                dados = self.arquivo_bom()
                estragar(dados)
                achados = " | ".join(g.problemas_de_estrutura(dados, "PE"))
                self.assertIn(esperado, achados)

    def test_limite_de_linhas(self):
        dados = self.arquivo_bom()
        dados["camadas"]["lombadas"] = [{"id": f"n{i}", "lat": 1.0, "lon": 1.0, "x": 1}
                                        for i in range(50)]
        achados = g.problemas_de_estrutura(dados, "PE", maximo=10)
        self.assertEqual(len(achados), 11)
        self.assertEqual(achados[-1], "… e mais 40")

    def test_trava_da_estrutura_segura_mesmo_com_forcar(self):
        pasta = Path(tempfile.mkdtemp())
        por_camada = {c: [] for c in g.CAMADAS}
        por_camada["postos"] = [{"id": "n1", "lat": -8.0, "lon": -35.0, "bandeira": "Shell"}]
        with mock.patch("sys.stdout", new_callable=io.StringIO) as tela:
            self.assertFalse(g.conferir_e_gravar("PE", por_camada, pasta, forcar=True))
        self.assertFalse((pasta / "PE.json").exists())
        self.assertIn("nem o --forcar grava", tela.getvalue())


def _municipio(codigo, nome, sul, oeste, norte, leste):
    """Um município falso do IBGE em forma de retângulo (a lista e a malha),
    lido pelo mesmo caminho do IBGE de verdade."""
    import gerar_busca as gb
    anel = [[oeste, sul], [leste, sul], [leste, norte], [oeste, norte], [oeste, sul]]
    return gb.ler_municipios(
        [{"id": codigo, "nome": nome}],
        {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"codarea": str(codigo)},
             "geometry": {"type": "Polygon", "coordinates": [anel]}}]})


class PaisFalso:
    """Um contorno do Brasil de mentira: tudo a leste da longitude -35,02
    (a borda oeste de Recife no IBGE falso) é Brasil, inclusive o mar. A
    oeste é o "país vizinho"."""

    def contem(self, lat, lon):
        return lon > -35.02


class TesteGeofabrik(unittest.TestCase):
    """O caminho do arquivo .osm.pbf, com o IBGE, o osmium e o contorno do
    Brasil falsos."""

    def setUp(self):
        self.pasta = Path(tempfile.mkdtemp()) / "camadas"
        self.ibge = {
            "PE": _municipio(2611606, "Recife", -8.16, -35.02, -7.93, -34.86),
            "PB": _municipio(2507507, "João Pessoa", -7.25, -34.95, -7.05, -34.79),
        }
        self.elementos = (
            [no(10 + i, -8.0 - i / 1000, -34.95, amenity="fuel") for i in range(25)]
            + [
                no(1, -8.05, -34.90, traffic_calming="bump"),
                # Uma via com traffic_calming (veio pela motorcycle=designated):
                # não é lombada.
                area(2, -8.06, -34.91, highway="service", motorcycle="designated",
                     traffic_calming="hump"),
                # Oficina de carro sem "borrach" no nome: fica de fora.
                no(3, -8.07, -34.92, shop="car_repair", name="Auto Center"),
                no(4, -8.08, -34.93, shop="car_repair", name="Borracharia do Zé"),
                # Um posto de conjunto type=site (o centro veio pelos membros).
                {"type": "relation", "id": 5, "center": {"lat": -8.09, "lon": -34.94},
                 "tags": {"type": "site", "amenity": "fuel", "name": "Posto Site"}},
                # Um mirante uns 500 m no mar, a leste de Recife: fica em PE.
                no(6, -8.00, -34.855, tourism="viewpoint"),
                # Um posto do país vizinho, uns 4 km a oeste da borda de
                # Recife: perto de um município, mas fora do Brasil.
                no(9, -7.95, -35.05, amenity="fuel", name="Posto do Vizinho"),
                # Um posto da Paraíba.
                no(7, -7.12, -34.86, amenity="fuel"),
                # Um posto longe de tudo (fora do Brasil).
                no(8, -5.0, -30.0, amenity="fuel"),
            ]
        )

    def ibge_falso(self, uf):
        return self.ibge.get(uf, [])

    def extrair_falso(self, pbf, filtros):
        self.filtros_pedidos = filtros
        return self.elementos

    def gerar(self, ufs=("PE",), **kw):
        with mock.patch("sys.stdout", new_callable=io.StringIO) as tela:
            falharam = g.gerar_pelo_pbf(
                list(ufs), Path("/tmp/falso.osm.pbf"), pasta=self.pasta,
                baixar_ibge=kw.pop("baixar_ibge", self.ibge_falso),
                extrair=kw.pop("extrair", self.extrair_falso),
                contorno=kw.pop("contorno", lambda pbf: PaisFalso()), **kw)
        self.tela = tela.getvalue()
        return falharam

    def ler(self, uf="PE"):
        return json.loads((self.pasta / f"{uf}.json").read_text(encoding="utf-8"))

    def test_separa_os_estados_e_classifica_igual_ao_overpass(self):
        self.assertEqual(self.gerar(), [])
        camadas = self.ler()["camadas"]
        self.assertEqual(len(camadas["postos"]), 26)  # 25 pontos + o conjunto
        self.assertIn("r5", [p["id"] for p in camadas["postos"]])
        self.assertEqual([l["id"] for l in camadas["lombadas"]], ["n1"])
        self.assertEqual([b["id"] for b in camadas["borracharias"]], ["n4"])
        self.assertEqual([m["id"] for m in camadas["mirantes"]], ["n6"])
        texto = (self.pasta / "PE.json").read_text(encoding="utf-8")
        self.assertNotIn('"n7"', texto)   # da Paraíba
        self.assertNotIn('"n8"', texto)   # longe de tudo
        self.assertNotIn('"n9"', texto)   # do país vizinho
        self.assertFalse((self.pasta / "PB.json").exists())
        self.assertEqual(self.filtros_pedidos, g.FILTROS_OSMIUM)
        self.assertIn("1 lugares fora do contorno do IBGE", self.tela)
        self.assertIn("1 de outros estados, 1 do outro lado da fronteira, "
                      "1 longe de tudo", self.tela)

    def test_sem_o_contorno_do_brasil_os_de_fora_do_ibge_ficam_de_fora(self):
        # Na dúvida, nada de país vizinho: o mirante no mar também sai.
        self.assertEqual(self.gerar(contorno=lambda pbf: None), [])
        camadas = self.ler()["camadas"]
        self.assertEqual(camadas["mirantes"], [])
        self.assertEqual(len(camadas["postos"]), 26)
        self.assertIn("sem o contorno do Brasil, os 2 lugares", self.tela)

    def test_dois_estados_de_uma_vez(self):
        # PB só tem 1 posto: passa (a trava só pede pelo menos um).
        self.assertEqual(self.gerar(ufs=("PE", "PB")), [])
        self.assertEqual([p["id"] for p in self.ler("PB")["camadas"]["postos"]], ["n7"])

    def test_estado_sem_postos_cai_na_trava(self):
        self.assertEqual(self.gerar(ufs=("PE", "AL")), ["AL"])
        self.assertTrue((self.pasta / "PE.json").exists())
        self.assertFalse((self.pasta / "AL.json").exists())

    def test_trava_de_queda_compara_com_o_arquivo_anterior(self):
        self.gerar()
        self.elementos = self.elementos[20:]  # 26 postos → 6
        self.assertEqual(self.gerar(), ["PE"])
        self.assertEqual(len(self.ler()["camadas"]["postos"]), 26)  # antigo intacto
        self.assertEqual(self.gerar(forcar=True), [])
        self.assertEqual(len(self.ler()["camadas"]["postos"]), 6)

    def test_ibge_ou_osmium_fora_nao_grava_nada(self):
        def ibge_quebrado(uf):
            raise RuntimeError("IBGE indisponível: HTTP 503")

        def osmium_quebrado(pbf, filtros):
            raise RuntimeError("osmium tags-filter falhou: arquivo cortado")

        for kw in ({"baixar_ibge": ibge_quebrado}, {"extrair": osmium_quebrado}):
            self.assertEqual(self.gerar(ufs=("PE", "PB"), **kw), ["PE", "PB"])
            self.assertFalse(self.pasta.exists())

    def test_mesmo_conteudo_mesmo_arquivo(self):
        self.gerar()
        primeiro = (self.pasta / "PE.json").read_bytes()
        self.gerar()
        self.assertEqual((self.pasta / "PE.json").read_bytes(), primeiro)
        self.assertIn("PE sem mudanças", self.tela)


class TesteLinhaDeComandoPbf(unittest.TestCase):

    def test_pbf_usa_o_caminho_da_geofabrik(self):
        with mock.patch.object(g, "gerar_pelo_pbf", return_value=[]) as pbf, \
                mock.patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(g.principal(["--todos", "--pbf", "~/osm/brazil.osm.pbf",
                                          "--pasta", "~/camadas_teste"]), 0)
        self.assertEqual(pbf.call_args.args[0], g.UFS)
        self.assertEqual(pbf.call_args.args[1], Path("~/osm/brazil.osm.pbf").expanduser())
        self.assertEqual(pbf.call_args.kwargs["pasta"], Path("~/camadas_teste").expanduser())

    def test_pbf_com_falha_devolve_1(self):
        with mock.patch.object(g, "gerar_pelo_pbf", return_value=["SP"]), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as tela:
            self.assertEqual(g.principal(["SP", "--pbf", "/tmp/x.osm.pbf"]), 1)
        self.assertIn("Falharam: SP", tela.getvalue())

    def test_overpass_respeita_a_pasta(self):
        with mock.patch.object(g, "gerar_uf", return_value=True) as gerar, \
                mock.patch("sys.stdout", new_callable=io.StringIO):
            g.principal(["PE", "--pasta", "/tmp/teste_camadas"])
        self.assertEqual(gerar.call_args.kwargs["pasta"], Path("/tmp/teste_camadas"))


class TesteComparar(unittest.TestCase):
    """O comparar_camadas.py, com pastas pequenas de mentira."""

    def pasta(self, arquivos):
        caminho = Path(tempfile.mkdtemp())
        for uf, camadas in arquivos.items():
            completo = {c: camadas.get(c, []) for c in g.CAMADAS}
            (caminho / f"{uf}.json").write_text(
                g.montar_texto(uf, completo), encoding="utf-8")
        return caminho

    def comparar(self, antes, depois):
        return cc.comparar(cc.carregar(self.pasta(antes)), cc.carregar(self.pasta(depois)))

    def test_saiu_entrou_mudou_de_estado_e_andou(self):
        p1 = {"id": "n1", "lat": -8.0, "lon": -35.0, "marca": "Shell"}
        p2 = {"id": "r2", "lat": -8.1, "lon": -35.0}
        p3 = {"id": "w3", "lat": -7.2, "lon": -34.9}
        r = self.comparar(
            {"PE": {"postos": [p1, p2, p3]}, "PB": {"postos": [{"id": "n9", "lat": -7.1, "lon": -34.8}]}},
            {"PE": {"postos": [{**p1, "marca": "Ipiranga", "lat": -8.01}]},
             "PB": {"postos": [{"id": "n9", "lat": -7.1, "lon": -34.8}, p3,
                               {"id": "n4", "lat": -7.0, "lon": -34.8}]}})
        self.assertEqual([i for i, _, _ in r["saiu"]["postos"]], ["r2"])
        self.assertEqual([i for i, _, _ in r["entrou"]["postos"]], ["n4"])
        self.assertEqual(dict(r["mudou_estado"]), {"PE → PB": 1})
        self.assertEqual([i for i, _, _ in r["andou"]], ["n1"])   # uns 1,1 km
        self.assertEqual(r["campos_mudados"]["marca"], 1)
        self.assertEqual(r["iguais"], [])
        self.assertTrue(all(not p for p in r["estrutura"].values()))
        texto = cc.relatorio(r)
        self.assertIn("postos: saíram 1 (r 1), entraram 1 (n 1)", texto)
        self.assertIn("https://www.openstreetmap.org/relation/2", texto)

    def test_estrutura_e_campos_que_sumiram(self):
        r = self.comparar(
            {"PE": {"postos": [{"id": "n1", "lat": -8.0, "lon": -35.0, "h24": True}]}},
            {"PE": {"postos": [{"id": "n1", "lat": -8.0, "lon": -35.0, "aberto": True}]}})
        self.assertIn(("h24", "bool"), r["campos_sumiram"]["postos"])
        self.assertIn(("aberto", "bool"), r["campos_novos"]["postos"])
        self.assertTrue(r["estrutura"]["PE"])
        with mock.patch("sys.stdout", new_callable=io.StringIO):
            vazio = [str(self.pasta({"PE": {}})), str(self.pasta({"PE": {}}))]
            self.assertEqual(cc.principal(vazio), 0)

    def test_estado_que_falhou_nao_vira_tudo_sumido(self):
        r = self.comparar({"PE": {"postos": [{"id": "n1", "lat": -8.0, "lon": -35.0}]},
                           "SP": {"postos": [{"id": "n2", "lat": -23.0, "lon": -46.0}]}},
                          {"PE": {"postos": [{"id": "n1", "lat": -8.0, "lon": -35.0}]}})
        self.assertEqual(r["saiu"], {})
        self.assertEqual(r["so_antes_ufs"], ["SP"])
        self.assertEqual(r["iguais"], ["PE"])


if __name__ == "__main__":
    unittest.main()
