"""
scripts/teste_fonte_geofabrik.py

Testes da leitura dos arquivos .osm.pbf (fonte_geofabrik.py).

A maior parte roda sem nada instalado. Os testes de INTEGRAÇÃO montam um
.osm.pbf pequeno de mentira e passam pelo osmium de verdade; eles só rodam
onde o osmium está instalado (no GitHub Actions ele é instalado antes dos
testes; no computador, com "sudo dnf install osmium-tool") e são pulados no
resto.

Rodar a partir da raiz do repositório (roda junto com os outros):

    python3 -m unittest discover -s scripts -p "teste_*.py" -v
"""

import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import fonte_geofabrik as fg
import gerar_busca as gb

TEM_OSMIUM = shutil.which("osmium") is not None


class TesteCentro(unittest.TestCase):

    def test_ponto_linha_e_multipoligono(self):
        self.assertEqual(fg.centro([-34.88, -8.05]), (-8.05, -34.88))
        # Conta com vírgula flutuante: -8,505 pode sair -8,504999...; o
        # gerador arredonda para 5 casas depois (ler_resposta).
        lat, lon = fg.centro([[-35.7, -8.5], [-35.71, -8.51]])
        self.assertAlmostEqual(lat, -8.505)
        self.assertAlmostEqual(lon, -35.705)
        quadrado = [[[[-35.0, -8.42], [-34.98, -8.42], [-34.98, -8.4],
                      [-35.0, -8.4], [-35.0, -8.42]]]]
        lat, lon = fg.centro(quadrado)
        self.assertAlmostEqual(lat, -8.41)
        self.assertAlmostEqual(lon, -34.99)

    def test_sem_coordenadas(self):
        for vazio in (None, [], [[]], "texto"):
            self.assertIsNone(fg.centro(vazio))


class TesteLerElementos(unittest.TestCase):

    def escrever(self, *linhas):
        caminho = Path(tempfile.mkdtemp()) / "lugares.geojsonseq"
        caminho.write_text("".join(linhas), encoding="utf-8")
        return caminho

    def test_formato_do_overpass(self):
        rs = fg.SEPARADOR
        caminho = self.escrever(
            rs + '{"type":"Feature","geometry":{"type":"Point","coordinates":[-34.88,-8.05]},'
                 '"properties":{"@type":"node","@id":1,"place":"city","name":"Recife"}}\n',
            # A mesma área duas vezes (linha e polígono): fica uma.
            rs + '{"type":"Feature","geometry":{"type":"LineString","coordinates":'
                 '[[-35.0,-8.4],[-34.98,-8.4],[-34.98,-8.42],[-35.0,-8.4]]},'
                 '"properties":{"@type":"way","@id":100,"natural":"beach","name":"Praia X"}}\n',
            rs + '{"type":"Feature","geometry":{"type":"MultiPolygon","coordinates":'
                 '[[[[-35.0,-8.42],[-34.98,-8.42],[-34.98,-8.4],[-35.0,-8.42]]]]},'
                 '"properties":{"@type":"way","@id":100,"natural":"beach","name":"Praia X"}}\n',
            rs + '{"type":"Feature","geometry":{"type":"MultiPolygon","coordinates":'
                 '[[[[-34.9,-8.1],[-34.8,-8.1],[-34.8,-8.0],[-34.9,-8.1]]]]},'
                 '"properties":{"@type":"relation","@id":200,"tourism":"attraction",'
                 '"name":"Parque W"}}\n',
            # Linha estragada e linha sem @id: puladas.
            rs + '{"type":"Feature", estragada\n',
            rs + '{"type":"Feature","geometry":{"type":"Point","coordinates":[-35,-8]},'
                 '"properties":{"place":"city","name":"Sem id"}}\n',
            "\n",
        )
        elementos = fg.ler_elementos(caminho)
        self.assertEqual([(e["type"], e["id"]) for e in elementos],
                         [("node", 1), ("way", 100), ("relation", 200)])
        self.assertEqual(elementos[0], {"type": "node", "id": 1, "lat": -8.05,
                                        "lon": -34.88,
                                        "tags": {"place": "city", "name": "Recife"}})
        self.assertAlmostEqual(elementos[1]["center"]["lat"], -8.41)
        self.assertNotIn("@id", elementos[1]["tags"])
        # E o gerador da busca lê esses elementos como lê o Overpass.
        lugares = gb.ler_resposta({"elements": elementos})
        self.assertEqual([(l["_grupo"], l["id"]) for l in lugares],
                         [("cidades", "n1"), ("praias", "w100"), ("turismo", "r200")])


class TesteErros(unittest.TestCase):

    def test_sem_osmium_explica_como_instalar(self):
        with mock.patch.object(fg, "OSMIUM", "osmium-que-nao-existe-123"):
            with self.assertRaisesRegex(RuntimeError, "dnf install osmium-tool"):
                fg.conferir_osmium()

    def test_arquivo_que_nao_existe(self):
        with self.assertRaisesRegex(RuntimeError, "arquivo não encontrado"):
            fg.elementos_do_pbf(Path("/tmp/nao-existe-123.osm.pbf"), gb.FILTROS_OSMIUM)

    def test_erro_do_osmium_vira_runtimeerror(self):
        erro = subprocess.CalledProcessError(1, ["osmium"], stderr="Unknown file type")
        with mock.patch.object(fg.subprocess, "run", side_effect=erro):
            with self.assertRaisesRegex(RuntimeError, "osmium export falhou: Unknown file type"):
                fg._rodar(["export", "x"])


# Um pedaço de OpenStreetMap de mentira, em XML: uma cidade, um posto (que
# não é da busca), um povoado sem nome, uma praia (área fechada), uma
# cachoeira desenhada como linha, um bairro (área) e um parque (conjunto).
OSM_FALSO = """<?xml version='1.0' encoding='UTF-8'?>
<osm version="0.6" generator="teste">
  <node id="1" version="1" lat="-8.05" lon="-34.88"><tag k="place" v="city"/><tag k="name" v="Recife"/><tag k="population" v="1488920"/></node>
  <node id="2" version="1" lat="-8.10" lon="-34.90"><tag k="amenity" v="fuel"/><tag k="name" v="Posto"/></node>
  <node id="3" version="1" lat="-8.40" lon="-35.00"/>
  <node id="4" version="1" lat="-8.40" lon="-34.98"/>
  <node id="5" version="1" lat="-8.42" lon="-34.98"/>
  <node id="6" version="1" lat="-8.42" lon="-35.00"/>
  <node id="7" version="1" lat="-8.50" lon="-35.70"/>
  <node id="8" version="1" lat="-8.51" lon="-35.71"/>
  <node id="9" version="1" lat="-8.00" lon="-34.90"/>
  <node id="10" version="1" lat="-8.00" lon="-34.80"/>
  <node id="11" version="1" lat="-8.10" lon="-34.80"/>
  <node id="12" version="1" lat="-8.10" lon="-34.90"/>
  <node id="13" version="1" lat="-8.2" lon="-34.95"><tag k="place" v="hamlet"/></node>
  <way id="100" version="1"><nd ref="3"/><nd ref="4"/><nd ref="5"/><nd ref="6"/><nd ref="3"/><tag k="natural" v="beach"/><tag k="name" v="Praia X"/></way>
  <way id="101" version="1"><nd ref="7"/><nd ref="8"/><tag k="waterway" v="waterfall"/><tag k="name" v="Cachoeira Y"/></way>
  <way id="102" version="1"><nd ref="9"/><nd ref="10"/><nd ref="11"/><nd ref="12"/><nd ref="9"/></way>
  <way id="103" version="1"><nd ref="3"/><nd ref="4"/><nd ref="5"/><nd ref="6"/><nd ref="3"/><tag k="place" v="suburb"/><tag k="name" v="Bairro Z"/></way>
  <relation id="200" version="1"><member type="way" ref="102" role="outer"/><tag k="type" v="multipolygon"/><tag k="tourism" v="attraction"/><tag k="name" v="Parque W"/></relation>
</osm>
"""


@unittest.skipUnless(TEM_OSMIUM, "osmium não instalado (sudo dnf install osmium-tool)")
class TesteComOsmiumDeVerdade(unittest.TestCase):

    def setUp(self):
        pasta = Path(tempfile.mkdtemp())
        xml = pasta / "falso.osm"
        xml.write_text(OSM_FALSO, encoding="utf-8")
        self.pbf = pasta / "falso.osm.pbf"
        # "osmium cat" converte o XML para .osm.pbf, o formato da Geofabrik.
        subprocess.run(["osmium", "cat", str(xml), "-o", str(self.pbf)], check=True)

    def test_do_pbf_aos_lugares(self):
        elementos = fg.elementos_do_pbf(self.pbf, gb.FILTROS_OSMIUM)
        lugares = {l["id"]: l for l in gb.ler_resposta({"elements": elementos})}
        # O posto não passa no filtro; o povoado sem nome sai no classificar.
        self.assertEqual(sorted(lugares), ["n1", "r200", "w100", "w101", "w103"])
        self.assertEqual(lugares["n1"]["pop"], 1488920)
        self.assertEqual(lugares["w100"]["_grupo"], "praias")
        self.assertEqual((lugares["w100"]["lat"], lugares["w100"]["lon"]), (-8.41, -34.99))
        self.assertEqual(lugares["w101"]["_grupo"], "cachoeiras")
        self.assertEqual(lugares["w103"]["_grupo"], "bairros")
        self.assertEqual(lugares["r200"]["_grupo"], "turismo")
        self.assertEqual((lugares["r200"]["lat"], lugares["r200"]["lon"]), (-8.05, -34.85))

    def test_arquivo_estragado(self):
        estragado = self.pbf.with_name("estragado.osm.pbf")
        estragado.write_bytes(self.pbf.read_bytes()[:40])
        with self.assertRaisesRegex(RuntimeError, "osmium tags-filter falhou"):
            fg.elementos_do_pbf(estragado, gb.FILTROS_OSMIUM)



class TesteOpl(unittest.TestCase):
    """A leitura do formato de texto OPL (conjuntos que não são área)."""

    def test_decodificar(self):
        self.assertEqual(fg._decodificar_opl("Posto%20%Site"), "Posto Site")
        self.assertEqual(fg._decodificar_opl("100%25%%2c%%3d%"), "100%,=")
        self.assertEqual(fg._decodificar_opl("Zé"), "Zé")

    def test_linha_etiquetas_e_membros(self):
        tipo, numero, campos = fg._linha_opl(
            "r200 v1 dV c0 t i0 u Ttype=site,name=Posto%20%A%2c%B Mn12@,w102@outer,r7@\n")
        self.assertEqual((tipo, numero), ("r", 200))
        self.assertEqual(fg._etiquetas_opl(campos["T"]), {"type": "site", "name": "Posto A,B"})
        self.assertEqual(fg._membros_opl(campos["M"]), [("n", 12), ("w", 102), ("r", 7)])
        self.assertEqual(fg._etiquetas_opl(""), {})
        self.assertIsNone(fg._linha_opl(""))
        self.assertIsNone(fg._linha_opl("x1 v1"))

    def test_centro_pelos_membros_com_conjunto_dentro_de_conjunto(self):
        linhas = [
            "n1 v1 dV c0 t i0 u T x-35.0 y-8.0",
            "n2 v1 dV c0 t i0 u T x-34.9 y-8.0",
            "n3 v1 dV c0 t i0 u T x-34.9 y-8.2",
            "n4 v1 dV c0 t i0 u T x y",              # ponto sem posição
            "w10 v1 dV c0 t i0 u T Nn2,n3,n4",
            "r20 v1 dV c0 t i0 u Ttype=site Mn1@,w10@",
            "r21 v1 dV c0 t i0 u Ttype=site Mr20@,r21@",   # dentro de si mesmo
            "r22 v1 dV c0 t i0 u Ttype=site Mn99@",          # membro que não veio
        ]
        centros = fg.centros_pelos_membros(linhas)
        self.assertAlmostEqual(centros[20][0], -8.1)
        self.assertAlmostEqual(centros[20][1], -34.95)
        self.assertEqual(centros[21], centros[20])
        self.assertNotIn(22, centros)


# Um pedaço de OpenStreetMap de mentira para as CAMADAS: um posto de área,
# um posto de conjunto type=site (o export não monta), um estacionamento de
# conjunto multipolygon, uma via com motorcycle=designated e traffic_calming
# (não é lombada), uma lombada de verdade, um sonorizador (fica de fora) e
# duas oficinas de carro, uma com "borrach" no nome.
OSM_CAMADAS = """<?xml version='1.0' encoding='UTF-8'?>
<osm version="0.6" generator="teste">
  <node id="1" version="1" lat="-8.00" lon="-35.00"/>
  <node id="2" version="1" lat="-8.00" lon="-34.98"/>
  <node id="3" version="1" lat="-8.02" lon="-34.98"/>
  <node id="4" version="1" lat="-8.02" lon="-35.00"/>
  <node id="5" version="1" lat="-8.10" lon="-35.10"><tag k="traffic_calming" v="bump"/></node>
  <node id="6" version="1" lat="-8.11" lon="-35.11"><tag k="traffic_calming" v="rumble_strip"/></node>
  <node id="7" version="1" lat="-8.20" lon="-35.20"><tag k="shop" v="car_repair"/><tag k="name" v="Oficina do Zé"/></node>
  <node id="8" version="1" lat="-8.21" lon="-35.21"><tag k="shop" v="car_repair"/><tag k="name" v="BORRACHARIA 24 HORAS"/></node>
  <node id="9" version="1" lat="-8.30" lon="-35.30"/>
  <node id="10" version="1" lat="-8.31" lon="-35.31"/>
  <node id="11" version="1" lat="-8.32" lon="-35.32"/>
  <node id="12" version="1" lat="-8.40" lon="-35.40"><tag k="shop" v="convenience"/></node>
  <node id="13" version="1" lat="-8.50" lon="-35.50"/>
  <node id="14" version="1" lat="-8.50" lon="-35.48"/>
  <node id="15" version="1" lat="-8.52" lon="-35.48"/>
  <node id="16" version="1" lat="-8.52" lon="-35.50"/>
  <way id="100" version="1"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/><nd ref="1"/><tag k="amenity" v="fuel"/><tag k="name" v="Posto Área"/><tag k="opening_hours" v="24/7"/></way>
  <way id="101" version="1"><nd ref="9"/><nd ref="10"/><nd ref="11"/><tag k="highway" v="service"/><tag k="motorcycle" v="designated"/><tag k="traffic_calming" v="hump"/></way>
  <way id="102" version="1"><nd ref="13"/><nd ref="14"/><nd ref="15"/><nd ref="16"/><nd ref="13"/></way>
  <relation id="200" version="1"><member type="node" ref="12" role=""/><member type="way" ref="102" role=""/><tag k="type" v="site"/><tag k="amenity" v="fuel"/><tag k="name" v="Posto Site"/></relation>
  <relation id="201" version="1"><member type="way" ref="102" role="outer"/><tag k="type" v="multipolygon"/><tag k="amenity" v="parking"/><tag k="motorcycle" v="designated"/><tag k="capacity" v="12"/></relation>
</osm>
"""


@unittest.skipUnless(TEM_OSMIUM, "osmium não instalado (sudo dnf install osmium-tool)")
class TesteCamadasComOsmiumDeVerdade(unittest.TestCase):

    def setUp(self):
        pasta = Path(tempfile.mkdtemp())
        xml = pasta / "camadas.osm"
        xml.write_text(OSM_CAMADAS, encoding="utf-8")
        self.pbf = pasta / "camadas.osm.pbf"
        subprocess.run(["osmium", "cat", str(xml), "-o", str(self.pbf)], check=True)

    def lugares(self, relacoes_soltas):
        import gerar_camadas as gc
        elementos = fg.elementos_do_pbf(self.pbf, gc.FILTROS_OSMIUM,
                                        relacoes_soltas=relacoes_soltas)
        return {l["id"]: l for l in gc.ler_resposta({"elements": elementos})}

    def test_do_pbf_as_camadas(self):
        lugares = self.lugares(relacoes_soltas=True)
        self.assertEqual(sorted(lugares), ["n5", "n8", "r200", "r201", "w100"])
        self.assertEqual(lugares["w100"]["_camada"], "postos")
        self.assertEqual(lugares["w100"]["nome"], "Posto Área")
        self.assertTrue(lugares["w100"]["h24"])
        self.assertEqual((lugares["w100"]["lat"], lugares["w100"]["lon"]), (-8.01, -34.99))
        # O conjunto type=site: centro do retângulo do ponto 12 e da via 102.
        self.assertEqual(lugares["r200"]["_camada"], "postos")
        self.assertEqual((lugares["r200"]["lat"], lugares["r200"]["lon"]), (-8.46, -35.45))
        self.assertEqual(lugares["r201"]["_camada"], "estacionamentoMoto")
        self.assertEqual(lugares["r201"]["vagas"], 12)
        self.assertEqual(lugares["n8"]["_camada"], "borracharias")
        self.assertTrue(lugares["n8"]["h24"])
        self.assertEqual(lugares["n5"]["_camada"], "lombadas")

    def test_sem_relacoes_soltas_o_site_fica_de_fora(self):
        # É o comportamento da busca (que não liga a opção).
        self.assertNotIn("r200", self.lugares(relacoes_soltas=False))



class TesteContorno(unittest.TestCase):
    """O contorno do país (Contorno, ler_contorno e conferir_contorno)."""

    # Um quadrado de 10° com um buraco no meio e uma ilha triangular longe,
    # anéis no formato do GeoJSON: (lon, lat).
    QUADRADO = [[(-50.0, -10.0), (-40.0, -10.0), (-40.0, 0.0), (-50.0, 0.0), (-50.0, -10.0)],
                [(-46.0, -6.0), (-46.0, -4.0), (-44.0, -4.0), (-44.0, -6.0), (-46.0, -6.0)]]
    ILHA = [[(-30.0, -20.0), (-29.0, -20.0), (-29.0, -19.0)]]  # anel sem fechar

    def test_dentro_fora_buraco_e_ilha(self):
        contorno = fg.Contorno([self.QUADRADO, self.ILHA])
        self.assertTrue(contorno.contem(-5.0, -48.0))
        self.assertFalse(contorno.contem(-5.0, -45.0))     # no buraco
        self.assertFalse(contorno.contem(-11.0, -45.0))    # ao sul
        self.assertFalse(contorno.contem(-5.0, -39.9))     # a leste
        self.assertTrue(contorno.contem(-19.5, -29.2))     # na ilha
        self.assertFalse(contorno.contem(-19.1, -29.9))    # perto da ilha, fora
        self.assertEqual(contorno.retangulo, (-50.0, -20.0, -29.0, 0.0))

    def test_lado_comprido_atravessa_muitas_faixas(self):
        # Um triângulo de 30° de altura: os lados cruzam centenas de faixas,
        # e o ponto do meio tem que achar os dois lados na faixa dele.
        contorno = fg.Contorno([[[(-60.0, -30.0), (-40.0, -30.0), (-50.0, 0.0)]]])
        self.assertTrue(contorno.contem(-15.0, -50.0))
        self.assertFalse(contorno.contem(-15.0, -56.0))

    def escrever(self, *feicoes):
        caminho = Path(tempfile.mkdtemp()) / "pais.geojsonseq"
        caminho.write_text("".join(fg.SEPARADOR + json.dumps(f) + "\n" for f in feicoes),
                           encoding="utf-8")
        return caminho

    def test_ler_contorno_so_a_relacao_do_pais(self):
        pais = {"type": "Feature", "geometry": {"type": "MultiPolygon",
                                                "coordinates": [self.QUADRADO]},
                "properties": {"@type": "relation", "@id": 59470, "admin_level": "2",
                               "boundary": "administrative", "ISO3166-1": "BR"}}
        terra = {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": self.ILHA},
                 "properties": {"@type": "relation", "@id": 7, "boundary": "land_area",
                                "ISO3166-1": "BR"}}
        poligonos, relacoes = fg.ler_contorno(self.escrever(pais, terra))
        self.assertEqual(relacoes, [59470])
        self.assertEqual(len(poligonos), 1)
        self.assertEqual(len(poligonos[0]), 2)  # o anel de fora e o buraco

    def test_conferir_contorno(self):
        quadrado_pequeno = fg.Contorno([self.QUADRADO])
        self.assertIn("Brasília", fg.conferir_contorno(quadrado_pequeno))
        brasil_grosso = fg.Contorno([[[(-74.0, -34.0), (-34.0, -34.0), (-34.0, 5.5),
                                       (-74.0, 5.5)]]])
        self.assertIsNone(fg.conferir_contorno(brasil_grosso))
        sem_o_sul = fg.Contorno([[[(-74.0, -30.0), (-34.0, -30.0), (-34.0, 5.5),
                                   (-74.0, 5.5)]]])
        self.assertIn("não cobre", fg.conferir_contorno(sem_o_sul))

    def test_sem_osmium_nao_lanca_erro(self):
        with mock.patch.object(fg, "OSMIUM", "osmium-que-nao-existe-123"), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as tela:
            self.assertIsNone(fg.contorno_do_brasil(Path("/tmp/nao-existe.osm.pbf")))
        self.assertIn("contorno do Brasil não montado", tela.getvalue())


# Um país de mentira: a relação de país (admin_level=2) com um anel de fora
# feito de duas vias (uma em terra e uma no mar), um buraco e uma ilha.
OSM_PAIS = """<?xml version='1.0' encoding='UTF-8'?>
<osm version="0.6" generator="teste">
  <node id="1" version="1" lat="-10.0" lon="-50.0"/>
  <node id="2" version="1" lat="-10.0" lon="-40.0"/>
  <node id="3" version="1" lat="0.0" lon="-40.0"/>
  <node id="4" version="1" lat="0.0" lon="-50.0"/>
  <node id="5" version="1" lat="-6.0" lon="-46.0"/>
  <node id="6" version="1" lat="-6.0" lon="-44.0"/>
  <node id="7" version="1" lat="-4.0" lon="-44.0"/>
  <node id="8" version="1" lat="-4.0" lon="-46.0"/>
  <node id="9" version="1" lat="-20.0" lon="-30.0"/>
  <node id="10" version="1" lat="-20.0" lon="-29.0"/>
  <node id="11" version="1" lat="-19.0" lon="-29.0"/>
  <way id="100" version="1"><nd ref="1"/><nd ref="2"/><nd ref="3"/></way>
  <way id="101" version="1"><nd ref="3"/><nd ref="4"/><nd ref="1"/><tag k="maritime" v="yes"/></way>
  <way id="102" version="1"><nd ref="5"/><nd ref="6"/><nd ref="7"/><nd ref="8"/><nd ref="5"/></way>
  <way id="103" version="1"><nd ref="9"/><nd ref="10"/><nd ref="11"/><nd ref="9"/></way>
  <relation id="59470" version="1"><member type="way" ref="100" role="outer"/><member type="way" ref="101" role="outer"/><member type="way" ref="102" role="inner"/><member type="way" ref="103" role="outer"/><tag k="type" v="boundary"/><tag k="boundary" v="administrative"/><tag k="admin_level" v="2"/><tag k="ISO3166-1" v="BR"/><tag k="ISO3166-1:alpha2" v="BR"/><tag k="name" v="Brasil"/></relation>
</osm>
"""


@unittest.skipUnless(TEM_OSMIUM, "osmium não instalado (sudo dnf install osmium-tool)")
class TesteContornoComOsmiumDeVerdade(unittest.TestCase):

    def setUp(self):
        pasta = Path(tempfile.mkdtemp())
        xml = pasta / "pais.osm"
        xml.write_text(OSM_PAIS, encoding="utf-8")
        self.pbf = pasta / "pais.osm.pbf"
        subprocess.run(["osmium", "cat", str(xml), "-o", str(self.pbf)], check=True)

    def test_monta_o_pais_do_arquivo(self):
        with mock.patch("sys.stdout", new_callable=io.StringIO) as tela:
            contorno = fg.contorno_do_brasil(self.pbf, conferir=False)
        self.assertIn("relação r59470, 2 polígonos", tela.getvalue())
        self.assertTrue(contorno.contem(-5.0, -48.0))
        self.assertFalse(contorno.contem(-5.0, -45.0))
        self.assertTrue(contorno.contem(-19.5, -29.2))

    def test_pais_de_mentira_nao_passa_na_conferencia(self):
        # Com a conferência ligada (o padrão), o quadrado não tem Brasília:
        # o contorno é descartado, com aviso, sem erro.
        with mock.patch("sys.stdout", new_callable=io.StringIO) as tela:
            self.assertIsNone(fg.contorno_do_brasil(self.pbf))
        self.assertIn("Brasília ficou fora", tela.getvalue())


if __name__ == "__main__":
    unittest.main()
