# Dados públicos do Rodando Pelo Mundo (RPM)

Arquivos públicos, só de leitura, usados pelo app **Rodando Pelo Mundo
(RPM)**, de passeios de moto. Ficam em
<https://dados.rodandopelomundo.com.br>.

Nada aqui é dado de usuário: são informações públicas, como os pontos do
mapa vindos do OpenStreetMap e a agenda de eventos de moto.

## Arquivos

| Arquivo | O que é |
| --- | --- |
| `indice.json` | O que existe e em que versão. O app lê este primeiro e só baixa o que mudou. |
| `camadas/UF.json` | As camadas do mapa de um estado (`camadas/PE.json`, `camadas/SP.json`...). |
| `busca/UF.json` | Os lugares da busca sem internet de um estado: cidades, distritos, povoados, bairros, praias, cachoeiras e pontos turísticos. |
| `eventos/agenda.json` | A agenda de eventos de moto (por enquanto, do Nordeste). |
| `scripts/` | Os scripts em Python que geram os arquivos. |
| `LICENCA.md` | Licenças e créditos. |

## `indice.json`

```json
{
  "formato": 1,
  "gerado_em": "2026-11-06T20:00:00-03:00",
  "arquivos": {
    "camadas/PE.json": {
      "versao": 202611062000,
      "bytes": 812345,
      "sha256": "…",
      "bbox": [-9.483, -41.359, -3.832, -32.391]
    }
  }
}
```

- `versao`: data e hora da última mudança do arquivo (AAAAMMDDHHMM, horário
  de Brasília). Só sobe quando o conteúdo muda.
- `bytes` e `sha256`: do arquivo descomprimido (o servidor entrega
  comprimido com gzip).
- `bbox`: o retângulo `[sul, oeste, norte, leste]` que cobre todos os pontos
  do arquivo.

## `camadas/UF.json`

Um ponto por linha, agrupados por camada:

| Camada | Do OpenStreetMap | Campos extras |
| --- | --- | --- |
| `pedagios` | `barrier=toll_booth` | `operador` |
| `postos` | `amenity=fuel` | `marca`, `operador`, `h24` |
| `oficinasMoto` | `shop=motorcycle` ou `motorcycle_repair` | `loja` (concessionária ou loja) |
| `estacionamentoMoto` | `amenity=motorcycle_parking`, ou estacionamento com `motorcycle=designated` | `vagas`, `pago` |
| `mirantes` | `tourism=viewpoint` | `altitude` (m) |
| `lombadas` | `traffic_calming` = bump, hump, table, cushion ou yes (só pontos) | `tipo` (só `table` ou `cushion`) |
| `borracharias` | `shop=tyres`, ou `shop=car_repair` com "borrach" no nome | `h24` |

Todo ponto tem `id` (`n` = ponto, `w` = área, `r` = conjunto, mais o número
no OpenStreetMap), `lat` e `lon` (5 casas, cerca de 1 m) e, quando houver,
`nome`. As áreas e os conjuntos viram o ponto central deles (o centro do
retângulo que os cobre). `h24` só aparece quando o lugar se declara aberto 24
horas (no horário ou no nome); sem informação, o campo não existe.

O estado de cada ponto vem da malha municipal do IBGE (a mesma da busca). Um
ponto um pouco fora dos contornos (um mirante numa ilhota, um posto num píer)
fica no estado do município mais perto, até 15 km, desde que esteja dentro do
contorno do Brasil no próprio OpenStreetMap (que inclui o mar territorial e as
ilhas). O lado de lá da fronteira (Rivera, Pedro Juan Caballero, o lado
argentino das Cataratas) fica de fora, como na busca.

Os nomes das camadas e dos campos, e o tipo de cada campo, são um contrato
com o app: campo novo pode entrar, mas renomear, tirar ou mudar o tipo de um
campo quebra o app que já está no celular das pessoas. O
`scripts/gerar_camadas.py` confere isso antes de gravar (a trava da
estrutura), e o `scripts/comparar_camadas.py` compara uma rodada nova com a
publicada.

## `busca/UF.json`

Os lugares que o app acha enquanto a pessoa digita, mesmo sem sinal. Um
lugar por linha, agrupados por tipo:

```json
{"formato":1,"uf":"PE","fonte":"© colaboradores do OpenStreetMap; municípios: IBGE","licenca":"ODbL 1.0 — …","lugares":{
"cidades":[
{"id":"n123","lat":-8.06315,"lon":-34.87111,"nome":"Recife","pop":1488920}
],
"bairros":[
{"id":"n456","lat":-8.11972,"lon":-34.90068,"nome":"Boa Viagem","municipio":"Recife"}
]
}}
```

| Grupo | Do OpenStreetMap |
| --- | --- |
| `cidades` | `place=city`, `town` ou `village` que é a sede do município onde está (conferido pelo IBGE); veja abaixo as sedes com outro nome |
| `distritos` | `place=village`, e `city` ou `town` que não são sede (ex.: Porto de Galinhas, em Ipojuca) |
| `povoados` | `place=hamlet` |
| `localidades` | `place=locality` (lugar com nome e sem população) |
| `bairros` | `place=suburb`, `quarter` ou `neighbourhood` |
| `praias` | `natural=beach` |
| `cachoeiras` | `waterway=waterfall` |
| `turismo` | `tourism=attraction`, `museum`, `theme_park` ou `zoo` |

- Só entram lugares com nome. `id`, `lat` e `lon` seguem a regra das camadas.
- `pop`: a população, quando o OpenStreetMap tem (só cidades e distritos).
- `municipio`: em tudo que não é cidade, o município onde o lugar está,
  pela malha municipal do IBGE (para diferenciar lugares de mesmo nome). Um
  ponto um pouco fora dos contornos (uma praia na beira do mar) fica com o
  município mais perto, até 15 km, se estiver dentro do contorno do Brasil no
  OpenStreetMap. Lugares do outro lado da fronteira não entram (desde
  08/12/2026; antes, um bairro de Rivera, no Uruguai, podia aparecer como de
  Santana do Livramento).
- O mesmo lugar desenhado mais de uma vez (mesmo grupo, mesmo nome, a menos
  de 3 km) aparece uma vez só. Nas praias, basta o mesmo nome no mesmo
  município.
- Sede com outro nome: quando nenhum lugar tem o nome do município, a cidade
  é criada com o **nome oficial do IBGE**, na posição do distrito de nome
  parecido (São Caitano, que no OpenStreetMap está como "São Caetano") ou, se
  não houver, do distrito mais populoso (Fernando de Noronha, na Vila dos
  Remédios). O `id` dessas cidades é `m` + o código do IBGE (`m2605459`), e
  o distrito continua no arquivo: os dois nomes acham o lugar.
- Postos, oficinas, pedágios, borracharias e mirantes não se repetem aqui:
  estão nas camadas.

## `eventos/agenda.json`

```json
{
  "formato": 1,
  "versao": 202611221030,
  "fonte": "Várias fontes, conferidas pelo RPM (agenda sujeita a alterações)",
  "gerado_em": "2026-11-22T10:30:00-03:00",
  "total": 320,
  "eventos": [
    {
      "id": "ev26-aac9ba69",
      "nome": "21º Garanhuns Moto Fest",
      "data_inicio": "2026-11-27", "data_fim": "2026-11-28",
      "uf": "PE", "cidade": "Garanhuns",
      "municipio": "Garanhuns", "codigo_ibge": "2606002",
      "latitude": -8.88243, "longitude": -36.4966,
      "status": "CONFIRMADO", "somente_associados": false, "observacao": null,
      "local_nome": null, "latitude_local": null, "longitude_local": null,
      "fonte": "@motoeventosne",
      "fonte_url": "https://www.instagram.com/motoeventosne/",
      "conferido_em": "2026-11-12"
    }
  ]
}
```

- `id`: criado uma vez e nunca muda (corrigir nome, cidade ou data mantém o
  id). É por ele que o app guarda o "Quero ir" e o "Eu fui".
- `versao`: só sobe quando a agenda muda.
- `latitude`/`longitude`: a sede do município. `latitude_local`/`longitude_local`:
  o lugar do evento, quando se sabe.
- `status`: `CONFIRMADO`, `ADIADO` ou `CANCELADO`. O cancelado fica no arquivo
  até um mês depois do dia previsto, para o app avisar quem ia; os outros
  eventos, até um ano depois.
- `fonte`, `fonte_url` e `conferido_em`: de onde veio cada evento, o link onde
  confirmar antes de sair e a data da última conferência.

Datas e locais podem mudar: confirme sempre com o organizador. Organizador
que quiser divulgar, corrigir ou tirar um evento: approdandopelomundo@gmail.com.

## Atualização

As camadas e a busca: uma vez por mês, automaticamente, os 27 estados das
duas no dia 6 (`.github/workflows/dados_mensal.yml`, no GitHub Actions), a
partir do arquivo diário do OpenStreetMap distribuído pela
[Geofabrik](https://download.geofabrik.de), filtrado com o
[osmium](https://osmcode.org/osmium-tool/). O arquivo do Brasil é baixado uma
vez só para as duas. Se a Geofabrik recusar a conexão do GitHub no dia 6, a
tarefa tenta de novo no dia 7, em outra máquina. Se as duas falharem, dá para
gerar num computador com o osmium instalado e publicar à mão:

```bash
curl -fL -C - -o ~/osm/brazil-latest.osm.pbf https://download.geofabrik.de/south-america/brazil-latest.osm.pbf
python3 scripts/gerar_camadas.py --todos --pbf ~/osm/brazil-latest.osm.pbf
python3 scripts/gerar_busca.py --todos --pbf ~/osm/brazil-latest.osm.pbf
python3 scripts/atualizar_indice.py
git add camadas/ busca/ indice.json && git commit -m "Camadas e busca: atualização manual" && git push
```

Até 07/12/2026, as camadas vinham do servidor público Overpass, uma região por
dia nos dias 1 a 5. Ele continua no script como reserva (sem o `--pbf`).

Viu um posto que fechou, uma lombada que não existe ou uma borracharia
faltando? Corrija direto no [OpenStreetMap](https://www.openstreetmap.org): a
correção entra aqui na atualização seguinte. Vale o mesmo para a busca: um
povoado, uma praia ou uma cachoeira faltando se corrige no OpenStreetMap. Uma sede de município desenhada duas vezes (um
ponto e o contorno, ou dois pontos) aparece só uma vez: fica o ponto mais
antigo, e a tela da geração lista os descartados para correção.

A agenda: sempre que houver novidade, gerada no computador do RPM (o script
fica no repositório do app) e publicada aqui.

## Créditos

Camadas do mapa e lugares da busca: **© colaboradores do OpenStreetMap**, sob a ODbL 1.0
(veja `LICENCA.md`). Municípios da busca e estado de cada ponto das camadas:
**IBGE** (malha municipal). Agenda de eventos: a fonte de cada evento está no
próprio evento.

Contato: approdandopelomundo@gmail.com · <https://rodandopelomundo.com.br>
