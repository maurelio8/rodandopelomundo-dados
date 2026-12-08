# Licenças dos dados

## Camadas do mapa e lugares da busca (pastas `camadas/` e `busca/`)

Os arquivos das pastas `camadas/` e `busca/` são bancos de dados derivados
do [OpenStreetMap](https://www.openstreetmap.org). Em `camadas/`: pedágios,
postos, oficinas de moto, estacionamentos de moto, mirantes, lombadas e
borracharias de cada estado do Brasil. Em `busca/`: cidades, distritos,
povoados, localidades, bairros, praias, cachoeiras e pontos turísticos de
cada estado.

**© colaboradores do OpenStreetMap.**

Eles são disponibilizados sob a **Open Database License (ODbL) 1.0**:
<https://opendatacommons.org/licenses/odbl/1-0/>

Em resumo (o texto da licença é o que vale): você pode copiar, distribuir e
adaptar estes dados, desde que dê o crédito ao OpenStreetMap e aos seus
colaboradores e que, se publicar uma versão alterada do banco de dados, ela
também fique sob a ODbL. Detalhes do crédito:
<https://www.openstreetmap.org/copyright>

O jeito de extrair os dados é público: `scripts/gerar_camadas.py`,
`scripts/gerar_busca.py` e `scripts/fonte_geofabrik.py`. Os lugares da
`camadas/` e da `busca/` são lidos do extrato diário do OpenStreetMap
distribuído pela Geofabrik (<https://download.geofabrik.de>), sob a mesma
licença.

O município de cada lugar da `busca/`, e o estado de cada ponto da
`camadas/`, vêm da malha municipal do **IBGE** (Instituto Brasileiro de
Geografia e Estatística), pela API pública
<https://servicodados.ibge.gov.br>. Fonte: IBGE. O que é do Brasil e o que é
de país vizinho sai do contorno do Brasil no próprio OpenStreetMap. Quando a sede de um
município está no OpenStreetMap com outro nome, a cidade leva o nome oficial
do IBGE.

## Agenda de eventos (pasta `eventos/`)

A agenda reúne fatos de divulgações públicas de eventos de moto (nome, datas,
cidade e, quando se sabe, o local), conferidos pelo Rodando Pelo Mundo. Cada
evento traz a própria fonte: o nome de quem divulgou, o link da divulgação
original e a data da última conferência. Nenhuma arte, foto ou texto das
divulgações é copiado para cá.

Datas e locais podem mudar: confirme sempre com o organizador antes de sair.
Organizador que quiser divulgar, corrigir ou tirar um evento:
approdandopelomundo@gmail.com.
