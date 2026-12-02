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


if __name__ == "__main__":
    unittest.main()
