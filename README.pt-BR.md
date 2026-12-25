[![English](https://img.shields.io/badge/English-lightgrey)](README.md)
[![简体中文](https://img.shields.io/badge/%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-lightgrey)](README.zh-CN.md)
[![繁體中文](https://img.shields.io/badge/%E7%B9%81%E9%AB%94%E4%B8%AD%E6%96%87-lightgrey)](README.zh-TW.md)
[![Español](https://img.shields.io/badge/Espa%C3%B1ol-lightgrey)](README.es.md)
[![Français](https://img.shields.io/badge/Fran%C3%A7ais-lightgrey)](README.fr.md)
[![Deutsch](https://img.shields.io/badge/Deutsch-lightgrey)](README.de.md)
[![Português](https://img.shields.io/badge/Portugu%C3%AAs-blue)](README.pt-BR.md)
[![日本語](https://img.shields.io/badge/%E6%97%A5%E6%9C%AC%E8%AA%9E-lightgrey)](README.ja.md)
[![한국어](https://img.shields.io/badge/%ED%95%9C%EA%B5%AD%EC%96%B4-lightgrey)](README.ko.md)

# Whoto

**Quem está nas suas fotos, encontrado por uma IA privada.**

![Whoto](docs/images/people.jpg)

O Whoto organiza sua biblioteca de fotos pelas pessoas que aparecem nela, como a visualização "Pessoas" do iCloud ou do Google Fotos.
A diferença: **tudo roda no seu próprio computador.** Suas fotos e os dados dos rostos nunca saem dele.

- **Pessoas:** todos encontrados nas suas fotos, prontos para receber nome, ser juntados, ocultados ou limpos. Uma lista de **Pendências** guia você.
- **Fotos, Calendário, Lugares:** veja todas as fotos por data, num calendário ou num mapa.
- **Fotos juntos:** encontre fotos em que duas ou mais pessoas aparecem juntas.
- **Família:** informe algumas relações e o Whoto desenha a árvore genealógica, deduzindo o resto.
- **E também:** busca de fotos duplicadas, exportação para pastas, backups automáticos e **Desfazer** para quase tudo.
- Em English, 简体中文, 繁體中文, Español, Français, Deutsch, Português, 日本語 ou 한국어; claro ou escuro.

Suas fotos só são lidas: nunca alteradas, movidas ou enviadas para a internet.

---

## Conteúdo

- [Início rápido](#quick-start)
- [Como funciona](#how-it-works) (com diagramas)
- [Sua primeira hora com o Whoto](#your-first-hour-with-whoto)
- [Guia de cada página](#guide-to-every-page)
- [Configurações para usuários avançados](#settings-for-advanced-users)
- [Solução de problemas](#troubleshooting)
- [Onde ficam seus dados](#where-your-data-lives)
- [Código e testes](#code-and-tests)
- [Créditos e licenças](#credits-and-licences)

---

<a id="quick-start"></a>
## Início rápido

Você precisa do **Python 3.9 ou mais recente**. Estes passos são para Windows com [Miniconda](https://docs.conda.io/en/latest/miniconda.html),
que é o que o `Start Whoto.bat` espera.

**1. Instalar (uma vez).** Num terminal:

```bash
git clone https://github.com/AladingKun/whoto.git
cd whoto
conda create -n whoto python=3.12 -y
conda activate whoto
pip install -r requirements.txt
```

**2. Iniciar.** Clique duas vezes em **`Start Whoto.bat`**. Seu navegador abre em http://localhost:8765.
Deixe a janela preta aberta enquanto usa o Whoto; feche-a para parar.

**3. Adicionar suas fotos.** Clique em **Adicione sua pasta de fotos**, digite o caminho (por exemplo `D:\Photos`) e pressione **Enter**.
O Whoto analisa a pasta e agrupa os rostos. A primeira análise baixa os modelos de rosto uma vez (cerca de 280 MB).

<details>
<summary><b>Outras formas de instalar e rodar</b> (Python puro, macOS/Linux, comandos de terminal)</summary>

Com Python puro em vez de conda:

```bash
cd whoto
python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt
python -m whoto serve
```

Tudo também pode ser feito num terminal, na pasta do Whoto:

```bash
python -m whoto scan "D:\Photos"     # analisar (várias pastas podem). Rode de novo quando quiser: só fotos novas ou alteradas são lidas
python -m whoto serve                # abrir a página web para ver, nomear e corrigir pessoas
python -m whoto export "D:\People" --mode copy    # uma pasta por pessoa com nome (ou: csv / hardlink / symlink)
python -m whoto backup               # fazer um backup agora (backup --list mostra os backups)
```

Uma biblioteca usada no WSL também funciona no Windows: na primeira vez, os caminhos das fotos viram caminhos do Windows
(`/mnt/d/Media` vira `D:\Media`, depois de salvar um backup), e voltam se você rodar no WSL.

</details>

<details>
<summary><b>Mais rápido com uma placa de vídeo (GPU)</b></summary>

Troque o pacote `onnxruntime` por um destes. O Whoto escolhe a GPU sozinho; as primeiras linhas de uma análise dizem em que ele está rodando.

- **NVIDIA (Windows/Linux/WSL):** `pip uninstall onnxruntime && pip install "onnxruntime-gpu[cuda,cudnn]"`
  (a parte `[cuda,cudnn]` instala as bibliotecas NVIDIA necessárias; sem ela o Whoto volta a usar a CPU)
- **Qualquer GPU no Windows (AMD/Intel/NVIDIA):** `pip uninstall onnxruntime && pip install onnxruntime-directml`

**Quão rápida é uma análise?** Cerca de 2–5 fotos por segundo na CPU de um notebook, e mais de 100 por segundo numa GPU NVIDIA moderna
(cerca de 140 por segundo numa RTX 4070). Pare uma análise quando quiser (Ctrl+C ou **Parar**); a próxima continua de onde parou.

</details>

---

<a id="how-it-works"></a>
## Como funciona

O Whoto faz o mesmo trabalho que o recurso "Pessoas" dos apps de fotos do celular, em cinco etapas.

```mermaid
flowchart TD
    A["Suas pastas de fotos"] --> B["1. Encontrar rostos"]
    B --> C["2. Endireitar cada rosto"]
    C --> D["3. Transformar cada rosto<br/>em 512 números"]
    D --> E[("library.db")]
    E --> F["4. Agrupar rostos<br/>parecidos em pessoas"]
    F --> G["Página Pessoas"]
    G -- "você nomeia, confirma<br/>e corrige rostos" --> H["5. Atualizar grupos,<br/>aprendendo com você"]
    H --> G
```

### 1. Encontrar rostos

Um detector de rostos chamado **SCRFD** olha cada foto e desenha um quadro em volta de cada rosto. Para cada rosto ele também marca
**5 pontos** (os dois olhos, o nariz e os dois cantos da boca) e dá uma **pontuação**: o quanto tem certeza de que é um rosto.

Cada foto é olhada duas vezes:

- **O olhar normal** sobre a foto inteira, reduzida a 640 pixels.
- **Um olhar de perto** para rostos grandes demais para o olhar normal, como um rosto que ocupa a foto toda ou tem o queixo cortado.
  A foto é reduzida com uma borda em volta, o que os encontra sempre. Isso acrescenta cerca de 10–15% a uma análise.

```mermaid
flowchart TD
    P["Uma foto"] --> R["Abrir, na posição certa<br/>(no máximo 2048 pixels)"]
    R --> N["Olhar normal"]
    R --> X["Olhar de perto"]
    N --> F["Rostos: um quadro, 5 pontos e uma pontuação cada"]
    X --> F
    F --> S["Salvos com uma imagem pequena de cada rosto"]
```

Fotos já analisadas e sem mudanças desde então são puladas, então uma segunda análise só lê fotos novas e alteradas.

### 2. Endireitar cada rosto

As pessoas inclinam a cabeça e ficam a distâncias diferentes. Com os 5 pontos, cada rosto é girado, redimensionado e recortado numa
imagem de **112 × 112 pixels** com os olhos, o nariz e a boca sempre no mesmo lugar. O Whoto também calcula o quanto cada rosto está
**virado de lado**; rostos de perfil nunca são escolhidos como foto de ninguém.

### 3. Transformar cada rosto em 512 números

Um modelo de reconhecimento facial chamado **ArcFace** lê cada rosto endireitado e devolve **512 números** (um "embedding").
Ele foi treinado para que **fotos da mesma pessoa deem números parecidos**, e pessoas diferentes deem números diferentes.

Dois rostos são comparados pelo quanto seus números se parecem, de **−1** (opostos) a **1** (idênticos).
Duas fotos da mesma pessoa costumam dar **mais de 0,5**; duas pessoas diferentes costumam dar bem menos.

```mermaid
graph LR
    A1(("Anna<br/>foto 1")) ---|0.72| A2(("Anna<br/>foto 2"))
    A2 ---|0.64| A3(("Anna<br/>foto 3"))
    A1 ---|0.58| A3
    B1(("Ben<br/>foto 1")) ---|0.70| B2(("Ben<br/>foto 2"))
    A3 -. "0.21: fraco demais, ignorado" .- B1
```

*Um exemplo: as linhas mostram o quanto dois rostos se parecem. Só contam ligações de 0,5 ou mais.*

### 4. Agrupar rostos parecidos em pessoas

Agora o Whoto tem uma pilha de rostos e precisa dividi-los em pessoas. Faz isso em duas etapas:

1. **Ligar cada rosto aos mais parecidos.** Para cada rosto, o Whoto encontra os 20 rostos mais parecidos e guarda as ligações de **0,5 ou mais**.
   Dois rostos na mesma foto só são ligados se forem claramente a mesma pessoa (um espelho ou uma colagem), porque uma pessoa
   raramente aparece duas vezes numa foto.
2. **Dividir a rede de ligações com "Chinese whispers"** (a brincadeira do telefone sem fio). Cada rosto começa como seu próprio grupo. Depois, rodada após rodada, cada rosto
   entra no grupo para onde suas ligações puxam mais forte (o grupo com a maior soma de forças de ligação). Os grupos se espalham
   pelos rostos muito ligados como um cochicho que passa por uma sala, e param nas ligações fracas. Depois de algumas rodadas nada muda,
   e os grupos estão prontos.

```mermaid
flowchart LR
    S["Cada rosto é<br/>seu próprio grupo"] --> R["Cada rosto entra no grupo<br/>para onde apontam suas ligações mais fortes"]
    R --> Q{"Algum rosto<br/>mudou de grupo?"}
    Q -- sim --> R
    Q -- não --> D["Pronto: cada grupo<br/>é uma pessoa"]
```

Um grupo com **3 rostos ou mais** vira uma pessoa na página Pessoas. Grupos menores, e rostos **pequenos (menos de 40 pixels)
ou pouco nítidos (pontuação abaixo de 0,65)**, vão para **Rostos não organizados**, onde você pode organizá-los à mão.

### 5. Atualizar grupos, aprendendo com você

Agrupar nunca é perfeito, então o Whoto aprende com o que você faz. Dar nome a uma pessoa, confirmar rostos ou responder **A mesma pessoa?**
alimenta a próxima **Atualizar grupos** (em Pendências):

```mermaid
flowchart TD
    A["Rostos que você confirmou"] --> T["Os rostos confiáveis de cada pessoa com nome:<br/>os confirmados, mais os que vieram com<br/>o grupo e concordam com os vizinhos"]
    T --> M["Cada um dos outros rostos é comparado<br/>com todos os rostos confiáveis"]
    M --> Q1{"Perto de pelo menos 2 rostos confiáveis<br/>de uma pessoa (0,5+)?"}
    Q1 -- sim --> J["Entra nessa pessoa"]
    Q1 -- não --> Q2{"Combina com rostos confirmados dela<br/>de até 2 anos? (0,45+)"}
    Q2 -- sim --> J
    Q2 -- não --> C["Agrupado com as outras sobras<br/>(Chinese whispers, como na etapa 4)"]
    C --> N["3+ rostos: um novo grupo sem nome<br/>menos: Rostos não organizados"]
```

Algumas regras evitam que um erro vire muitos:

- **Rostos que você confirma nunca se movem.** Nem numa atualização, nem numa nova análise.
- **Rostos que o Whoto adicionou sozinho** (marcados *auto*) nunca são confiáveis, e precisam ganhar seu lugar de novo a cada atualização.
  Um rosto errado não consegue puxar mais rostos errados.
- **Cada aparência de uma pessoa sustenta a si mesma.** Uma pessoa pode parecer muito diferente criança e adulta. Um rosto é confiável quando
  concorda com seus vizinhos mais próximos no grupo, não com um rosto "médio", então nenhuma aparência é empurrada para fora.
- **Rostos pouco nítidos não garantem ninguém.** Uma nuca ou um rosto borrado parecem iguais para o modelo, seja quem for. Esses rostos podem
  entrar numa pessoa, mas não são usados para reconhecer outras. (Na biblioteca do autor eles eram 5% dos rostos, mas 75% das confusões;
  deixá-los de fora reduziu as confusões num teste de 13 para 0.)
- **Crescer.** Crianças mudam, e um rosto combina melhor com fotos da mesma pessoa de anos próximos. Um rosto que fica um pouco abaixo do
  limite habitual ainda pode entrar numa pessoa se combinar com rostos confirmados dela de até 2 anos de distância da foto, e claramente com mais ninguém.
- **Um rosto só sai de uma pessoa com nome para um lugar melhor:** outra pessoa com nome em que se encaixa claramente melhor, ou um grupo que é
  principalmente outra pessoa.
- **Normalmente, uma pessoa por foto.** O Whoto só adiciona um segundo rosto de alguém a uma foto em que a pessoa já está se ele claramente se parecer
  com o outro rosto dela ali (uma colagem ou um espelho). Rostos que você mesmo coloca sempre ficam.

As perguntas **A mesma pessoa?** vêm da comparação de grupos inteiros: o Whoto pergunta sobre pares de grupos que se parecem mas nunca aparecem na mesma
foto (duas pessoas lado a lado numa foto são duas pessoas diferentes).

---

<a id="your-first-hour-with-whoto"></a>
## Sua primeira hora com o Whoto

1. **Analise suas fotos** (veja [Início rápido](#quick-start)).
2. **Abra Pendências** no topo do menu e vá de cima para baixo. Ela lista o que falta, com um botão para cada coisa:
   - **A mesma pessoa?** Este grupo é a mesma pessoa que aquele? Um clique junta os dois.
   - **Grupos para dar nome:** os maiores grupos sem nome. Dê nome primeiro à sua família e amigos.
   - **Rostos para verificar:** rostos das suas pessoas com nome sobre os quais o Whoto não tem certeza.
   - **Fotos duplicadas**, **Desconhecidos para limpar** e **Rostos não organizados** (opcional).
   - **Atualizar grupos:** rode depois de um lote de mudanças. Pessoas com nome puxam os rostos certos, então a qualidade melhora com o uso.
3. **Errou?** Pressione **↶ Desfazer** (ou Ctrl+Z).

---

<a id="guide-to-every-page"></a>
## Guia de cada página

Clique numa seção para abri-la.

<details>
<summary><b>Pessoas</b>: dar nome, juntar e corrigir grupos</summary>

- **Pessoas** mostra cada grupo de rostos que o Whoto acha que é uma pessoa. Clique num e digite um nome.
  **Ordene** por **Mais fotos**, **Nome** ou **Vistos recentemente** (quem está nas suas fotos mais novas). Sua escolha é lembrada.
- **Passe o mouse sobre um cartão** para ver quatro botões pequenos que funcionam sem recarregar a página:
  - **★** (canto superior esquerdo): marcar uma pessoa com nome como favorita. Favoritas sempre vêm primeiro.
  - **Foto** (canto superior direito): escolher o rosto mostrado.
  - **✎** (canto inferior direito): digitar um nome ali mesmo. O nome de uma pessoa existente junta as duas (pergunta antes).
    **Enter** salva, **Esc** cancela.
  - **Ocultar** (canto inferior esquerdo): o cartão some na hora (**Mostrar** em Pessoas → Ocultos).
- **Dar nome a uma pessoa a fixa:** análises seguintes adicionam as fotos novas dela automaticamente.
- **Escolher uma foto:** clique em **✎** na foto, ou na foto da página da pessoa, e escolha um dos rostos mais nítidos dela.
  Ou clique com o botão direito em qualquer rosto dela e escolha **Usar como foto de …**.
- **Dar nome ou juntar um grupo não garante cada rosto dele.** Uma pessoa com nome tem três tipos de rostos:
  - **Confirmado ✓:** rostos que você mesmo confirmou, moveu ou atribuiu. Nunca se movem.
  - **Vieram com o grupo** quando você deu nome ou juntou. Os que concordam com os outros do grupo são confiáveis.
    Ao juntar, um rosto que não se parece com nenhum dos dois grupos entra como *auto*.
  - **auto:** rostos que o Whoto adicionou sozinho. Nunca confiáveis, e verificados de novo a cada atualização.
- **Ao atualizar grupos**, um rosto não confirmado só sai de uma pessoa com nome para um lugar melhor. A página da pessoa mostra o que entrou ou saiu.
- **Revisar rostos:** rostos que talvez não sejam da pessoa são marcados **verificar**.
  - **Menos certos primeiro** encontra rostos que não pertencem; **Mais certos primeiro** permite confirmar páginas inteiras rápido.
  - Clique nos rostos para selecioná-los (**Shift+clique** seleciona um intervalo), depois **Não é esta pessoa** ou **Mover para…**.
  - **Confirmar selecionados**, ou **Confirmar a página inteira** para confirmar todos os rostos que você não selecionou.
  - Abas: **Não confirmados** e **Confirmado ✓**.
- **A mesma pessoa?** mostra uma pessoa por vez com todos os grupos que podem ser ela, os mais prováveis primeiro.
  Clique nos grupos que são ela (**Selecionar os muito prováveis** escolhe os mais prováveis), depois **Sim para os selecionados, Não para o resto**.
  **Pares** mostra uma pergunta por vez.
- **Parecidos** (uma aba na página de uma pessoa): rostos que se parecem com ela mas não estão no grupo dela. Útil para distinguir parentes.
  Escolha os certos e clique em **Sim**, ou em **Não é *nome*** para que não apareçam de novo.
- **A mesma pessoa dividida em duas?** Dê o mesmo nome aos dois grupos, ou use **Juntar a…**.
- **Rostos não organizados:** rostos vistos menos de 3 vezes, ou pequenos ou borrados. Abas: **Vale a pena olhar** (rostos nítidos em fotos com pessoas
  que você nomeou, muitas vezes parentes e amigos), **Outros rostos nítidos**, **Pequenos ou pouco nítidos** e **Todos**.
  **Mostrar por foto** dá uma linha por foto, com um botão **Excluir** para todos os rostos não organizados dela.
- **Desconhecidos para limpar** (em Pendências): grupos sem nome, os com menos fotos primeiro, quase sempre gente ao fundo.
  **Grupos vistos em um só dia** também contam como desconhecidos (um guia turístico, convidados de um casamento); eles têm a etiqueta **um dia**.
  Filtre por tamanho, selecione os grupos que você não conhece, depois **Ocultar selecionados** ou **Excluir os rostos…**.
  **Ocultar todos os N desta lista** oculta de uma vez todos os grupos que o filtro mostra.
- **⋯ Mais** (na página de uma pessoa): **Juntar a…**, **Ocultar**, **Desfazer grupo** (mantém os rostos, remove o grupo) e
  **Excluir todos os rostos…** (para um grupo de desconhecidos; pergunta antes).
- **Ocultar** mantém desconhecidos fora da lista, também quando chegam fotos novas.
- **Uma pessoa pode aparecer mais de uma vez numa foto** (uma colagem, um espelho, uma foto de uma foto). Rostos que você mesmo coloca sempre ficam.
  Quando o Whoto organiza sozinho, só adiciona um segundo rosto que claramente se pareça com o outro rosto dela naquela foto.
- **Encontrar pessoas:** onde quer que você digite um nome, aparecem sugestões enquanto digita (parte do nome basta).
  **↑↓** e **Enter** escolhem uma, ou escolha **＋ Nova pessoa**. Pressione **/** para ir à caixa de busca de pessoas.
- **Selecionar:** em Revisar rostos, Não organizados, Desconhecidos e Parecidos, a barra no topo mostra o que você pode fazer depois de selecionar algo.
  **Mostrar N por página** mostra mais de uma vez (por exemplo 1.000 rostos).
- **Desfazer** (**↶ Desfazer** ou Ctrl+Z) volta sua última mudança, até 50 passos. **Atualizar grupos** apaga o histórico, porque os rostos mudam de lugar.
- **Atalhos de teclado** aparecem nos botões (por exemplo Desconhecidos **A/C/H/D**, A mesma pessoa? **1–9, Y, O, S**).

</details>

<details>
<summary><b>Fotos, o visualizador e a página de uma foto</b></summary>

- **Fotos:** todas as fotos numa lista longa, as mais novas primeiro (ou **Mais antigas primeiro**), agrupadas por mês, com **Ir para…** um ano.
  Mais fotos carregam conforme você rola.
- **O visualizador:** clique em qualquer foto para vê-la em tela cheia.
  - **← →** (ou deslizar) para a foto anterior ou seguinte, **F** mostra ou esconde nomes nos rostos, **Esc** fecha.
  - **Mostrar na pasta** (ou **O**) abre a pasta no Explorador de Arquivos com a foto selecionada.
  - **Zoom:** roda do mouse ou pinça para ampliar onde está o ponteiro, arrastar para mover, clique duplo para ampliar e de novo (ou **0**) para ajustar.
- **A página de uma foto** (**Detalhes** no visualizador) tem a foto e um painel ao lado:
  - **Pessoas:** cada rosto com seu nome, **Nome…** para rostos sem nome, **✓ Sim** para nomes que o Whoto adivinhou, **Não é esta pessoa?** para corrigir um.
  - **Quando**, **Onde** (lugar e um mapa pequeno), **Câmera** (câmera, lente, exposição, tamanho) e **Arquivo** (pasta, cópias desta foto).
  - Abaixo da foto: fotos **No mesmo dia** e **Perto** (num raio de 1 km).
- **Clique com o botão direito num quadro de rosto** para corrigir só esse rosto: **Dê um nome a este rosto…**, **✓ Sim, é …**, **Remover de …** ou **Excluir este rosto**
  (para coisas que não são rostos; não volta numa nova análise).
- **Selecionar rostos numa foto:** clique nos quadros (ficam azuis), depois **Excluir os N rostos selecionados**, ou clique com o botão direito para
  **Manter os selecionados, excluir os outros N** (útil para sua família no meio de uma multidão).
- **Excluir todos os rostos** (a tecla **Delete** no visualizador): para fotos de gente que você não conhece. **Desfazer** traz de volta.
- **Encontrar mais rostos:** olha uma foto de novo com mais atenção (rostos pequenos, distantes e muito próximos). Os nomes são mantidos.
- **Adicionar um rosto** (**A** no visualizador): arraste um quadro em volta de um rosto que o Whoto não viu e digite quem é.
- **Fotos sem pessoas** (link em Lugares): todas as fotos sem rostos encontrados, para procurar os que faltaram.

</details>

<details>
<summary><b>Calendário, Lugares, Fotos juntos e busca</b></summary>

- **Calendário:** suas fotos por data, em quatro níveis (**Calendário › 2018 › setembro › 2 de setembro**).
  - **Calendário:** **Neste dia** (a data de hoje em anos anteriores), depois um cartão para cada ano.
  - **Um ano:** doze meses pequenos, cada dia sombreado conforme a quantidade de fotos (mais escuro é mais).
  - **Um mês:** um calendário grande com uma foto de cada dia.
  - **Um dia:** todas as fotos dele, e **Quem** está nelas.
  - **‹ ›** ou **← →** vão para o ano, mês ou dia anterior e seguinte.
  - Digite um nome no topo para ver o calendário só dessa pessoa; adicione até 5 pessoas para ver só os dias em que **todas** aparecem.
  - Fotos sem data não estão no calendário; a página diz quantas são.
- **Lugares:** um mapa de onde suas fotos foram tiradas, a partir da localização que os celulares salvam em cada foto.
  - As fotos são agrupadas em bolhas; clique numa para ampliar. As fotos visíveis aparecem abaixo do mapa.
  - Digite um nome no topo para ver só as fotos dela; adicione até 5 pessoas para ver onde estiveram juntas.
  - Os nomes de lugares são calculados no seu computador a partir de uma lista das cidades do mundo (GeoNames, baixada uma vez, 3,5 MB).
  - As imagens do mapa vêm do OpenStreetMap: ele vê que parte do mapa você olha, não suas fotos nem as localizações delas.
    **Sem internet**, o Whoto desenha ele mesmo um mapa mais simples. **Configurações → Mapa: Só offline** sempre usa esse mapa.
- **Fotos juntos** (também a caixa "quem" em Fotos): fotos em que várias pessoas (até 5) aparecem juntas.
  **Só eles** mostra só fotos em que não aparece mais ninguém.
- **A caixa de busca no topo** encontra pessoas, datas e lugares: um ano (`2015`), um mês (`March 2015`, `2015-03`, `2015年3月`),
  um dia (`2015-03-09`) ou parte do nome de um lugar (`beij`).
- **Mostrar: Todas as fotos · Com pessoas · Com pessoas que você nomeou** (em Lugares e nas páginas de dia) deixa de fora fotos sem pessoas.

</details>

<details>
<summary><b>Família</b>: relações e a árvore genealógica</summary>

- **Família** (uma aba na página de uma pessoa com nome): escolha uma relação (pai ou mãe, filho ou filha, irmão ou irmã, meio-irmão, irmão por afinidade, cônjuge, ex-cônjuge,
  avô ou avó, neto ou neta, tio ou tia, sobrinho ou sobrinha, primo ou prima, parente) e digite um nome.
  Vale nos dois sentidos: "Pai ou mãe: Anna" na página do Ben mostra "Filho ou filha: Ben" na da Anna.
- **Deduzido automaticamente** (marcado, com o motivo): o pai de um pai é avô, o irmão de um pai é tio, os filhos deles
  são primos, filhos de uma mesma pessoa são irmãos, e assim por diante. Se Ben é filho de Anna e Cara é irmã de Ben, Cara é filha de Anna.
  Os dois pais de um filho são considerados um casal, a não ser que você os marque como **ex-cônjuges**.
  Meios-irmãos, irmãos por afinidade, ex-cônjuges e outros parentes não transmitem nada. **×** numa relação deduzida impede que ela volte.
- **Relações impossíveis são recusadas**, com o motivo: ninguém pode ser seu próprio ancestral, um filho tem no máximo dois pais,
  e um irmão, cônjuge ou primo não pode ser também um ancestral. Casar com um primo, um irmão por afinidade ou um cunhado é permitido.
  **Família → Problemas** lista erros antigos, com **Remover** para cada um.
- **Família → Árvore genealógica:** a família de uma pessoa. As setas **descem** ou **sobem um nível**: **Família próxima**, **+ Avós**,
  **+ Tios e primos**, **+ Parentes por afinidade**. Clique em alguém e escolha ver a família dele para mover a árvore para essa pessoa.
- **Família → Relações:** a família toda como uma rede que você pode arrastar, cada relação com a cor do seu tipo.
- Juntar grupos mantém as relações deles, e **Desfazer** volta a adição ou remoção de uma relação.

</details>

<details>
<summary><b>Pastas e análise</b></summary>

- **Configurações → Pastas e análise** lista as pastas em que o Whoto procura, com quantas fotos e rostos cada uma tem.
  - Adicione uma pasta e ela é analisada na hora. **Procurar fotos novas** encontra fotos novas, alteradas e apagadas.
  - As análises rodam em segundo plano com uma barra de progresso; **Parar** mantém o que já foi feito. Os grupos são atualizados depois.
  - **⋯ → Tirar do Whoto…** remove da biblioteca as fotos e rostos de uma pasta (pergunta antes e salva um backup; os arquivos não são tocados).
- **Detector de rostos** (em Configurações):
  - **Padrão** (SCRFD-10G): o mais rápido.
  - **Preciso** (SCRFD-34G): cerca de metade da velocidade, encontra cerca de 6% mais rostos (de lado e de cabeça para baixo, pequenos ao fundo).
    Baixa 39 MB uma vez.
- **Nova análise completa…** (em Pastas): lê todas as fotos de novo com o detector escolhido (cerca de 35 minutos para 80.000 fotos com Preciso).
  Rostos de pessoas com nome e rostos que você confirmou ficam exatamente como estão.
- As análises decodificam JPEGs grandes na metade do tamanho (pelo menos 1.400 pixels), cerca de 15% mais rápido com os mesmos rostos encontrados.

</details>

<details>
<summary><b>Fotos duplicadas, Exportar e Backups</b></summary>

- **Fotos duplicadas** (em Pendências): a mesma foto em mais de uma pasta conta duas vezes todo mundo que aparece nela.
  O Whoto encontra cópias comparando os rostos e depois a foto inteira, então fotos tiradas com um segundo de diferença não se confundem com cópias.
  - **Cópias** mostra cada conjunto com a melhor marcada **Manter** (a maior; clique em outra para manter essa).
  - **Deixar as outras de fora** passa nomes e confirmações para a foto mantida. **Seus arquivos não são tocados**, e Desfazer traz de volta.
  - **Quase a mesma foto** lista fotos que podem ser cliques diferentes: olhe antes de deixar alguma de fora.
  - **Não são cópias** impede que um conjunto apareça de novo; **Deixadas de fora** lista todas as cópias, com **Trazer de volta**.
- **Exportar** (**Exportar…** em Pessoas, ou **⋯ Mais → Exportar as fotos…** na página de uma pessoa): digite uma pasta, depois
  **Copiar as fotos** (uma pasta por pessoa), **Vincular as fotos** (não ocupa espaço, só no mesmo disco) ou **Só uma lista** (`people.csv`).
  Exportar de novo só adiciona o que é novo.
- **Backups:** uma cópia da biblioteca (tudo o que você organizou, não suas fotos) é salva em `backups/` uma vez por dia, e antes de passos grandes
  como tirar uma pasta ou atualizar grupos. Os 2 mais novos são mantidos (mude em **Configurações**), mais os que você fizer com **Fazer backup agora**.
  Para voltar a um, pare o Whoto e rode `python -m whoto backup --restore "NAME"` (`backup --list` mostra os backups).
- **Recomeçar:** `python -m whoto reset --yes` remove todos os grupos, nomes e respostas (fotos e rostos ficam) e agrupa de novo do
  zero. Antes ele salva um backup.

</details>

<details>
<summary><b>Configurações</b></summary>

- **Idioma:** English, 简体中文, 繁體中文, Español, Français, Deutsch, Português, 日本語 ou 한국어.
- **Aparência:** Claro, Escuro ou Igual ao sistema.
- **Detector de rostos:** Padrão ou Preciso (veja Pastas e análise).
- **Mapa:** Online (imagens do OpenStreetMap) ou Só offline (nada passa pela internet).
- **Backups:** com que frequência (todo dia, toda semana ou só antes de passos grandes) e quantos manter (1, 2, 3, 5 ou 10).

</details>

---

<a id="settings-for-advanced-users"></a>
## Configurações para usuários avançados

As configurações de agrupamento, pelo terminal:

| Configuração | Padrão | O que faz |
|---|---|---|
| `--threshold` | 0.50 | O quanto dois rostos precisam se parecer para contar como uma pessoa. Mais alto: menos confusões, mais grupos divididos. |
| `--min-faces` | 3 | Quantos rostos um grupo precisa para aparecer em Pessoas. |
| `--det-size` (scan) | 640 | O tamanho a que as fotos são reduzidas para encontrar rostos. Maior encontra rostos menores em fotos de grupo, mas é mais lento. |

```bash
python -m whoto cluster --threshold 0.55        # mais rigoroso
python -m whoto cluster --min-faces 2           # criar grupos também para pessoas vistas duas vezes
python -m whoto scan "D:\Photos" --det-size 960
python -m whoto stats
```

Comece com os valores padrão. Dê nome primeiro às pessoas principais, depois atualize os grupos.

---

<a id="troubleshooting"></a>
## Solução de problemas

- **A página não abre:** o Whoto não está rodando, ou outro programa usa a porta 8765. Inicie-o de novo, ou rode
  `python -m whoto serve --port 8766` e abra essa porta.
- **Algo parece errado depois de uma mudança:** **↶ Desfazer** (Ctrl+Z) volta os últimos passos. Para problemas maiores, restaure um backup.
- **"Couldn't open the folder: Exec format error"** (Mostrar na pasta, no WSL): o WSL não consegue abrir programas do Windows quando o systemd está ligado.
  Corrija uma vez num terminal WSL: `echo ':WSLInterop:M::MZ::/init:PF' | sudo tee /usr/lib/binfmt.d/WSLInterop.conf`,
  depois rode `wsl --shutdown` no Windows PowerShell e inicie o Whoto de novo.

---

<a id="where-your-data-lives"></a>
## Onde ficam seus dados

Tudo fica na pasta do Whoto (a que tem o `Start Whoto.bat`), então mover ou fazer backup da pasta leva seus dados junto:

| Arquivo ou pasta | O que contém |
|---|---|
| `library.db` | Todos os rostos, nomes e respostas, num arquivo SQLite |
| `library.faces.npz` | Uma cópia dos números dos rostos, para ganhar velocidade (recriada se apagada) |
| `backups/` | Backups automáticos (cerca de 1 GB cada para 80.000 fotos) |
| `models/` | Os modelos de rosto |
| `places/` | A lista de cidades, para os nomes de lugares, e o mapa offline |
| `cache/` | Miniaturas |

Use `--db path\to\other.db` para manter bibliotecas separadas. Suas fotos nunca são alteradas, movidas ou enviadas para a internet.
As únicas coisas que o Whoto busca na internet são os modelos de rosto e a lista de cidades (uma vez cada), e as imagens do mapa em Lugares.

---

<a id="code-and-tests"></a>
## Código e testes

Como o código é organizado, como adicionar um idioma e como rodar os testes: veja o [README em inglês](docs/development.md).

---

<a id="credits-and-licences"></a>
## Créditos e licenças

- **Modelos de rosto:** [InsightFace](https://github.com/deepinsight/insightface) `buffalo_l` (SCRFD e ArcFace), baixados do InsightFace
  no primeiro uso. A licença deles é **só para uso não comercial**, então o Whoto é uma ferramenta pessoal e gratuita. O detector Preciso é uma versão do
  SCRFD-34G hospedada pelo projeto [Immich](https://immich.app).
- **Nomes de lugares:** [GeoNames](https://www.geonames.org) (CC BY 4.0).
- **Mapas:** © colaboradores do [OpenStreetMap](https://www.openstreetmap.org/copyright), desenhados com [Leaflet](https://leafletjs.com).
