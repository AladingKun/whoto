[![English](https://img.shields.io/badge/English-lightgrey)](README.md)
[![简体中文](https://img.shields.io/badge/%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-lightgrey)](README.zh-CN.md)
[![繁體中文](https://img.shields.io/badge/%E7%B9%81%E9%AB%94%E4%B8%AD%E6%96%87-lightgrey)](README.zh-TW.md)
[![Español](https://img.shields.io/badge/Espa%C3%B1ol-blue)](README.es.md)
[![Français](https://img.shields.io/badge/Fran%C3%A7ais-lightgrey)](README.fr.md)
[![Deutsch](https://img.shields.io/badge/Deutsch-lightgrey)](README.de.md)
[![Português](https://img.shields.io/badge/Portugu%C3%AAs-lightgrey)](README.pt-BR.md)
[![日本語](https://img.shields.io/badge/%E6%97%A5%E6%9C%AC%E8%AA%9E-lightgrey)](README.ja.md)
[![한국어](https://img.shields.io/badge/%ED%95%9C%EA%B5%AD%EC%96%B4-lightgrey)](README.ko.md)

# Whoto

**Quién sale en tus fotos, encontrado por una IA privada.**

![Whoto](docs/images/people.jpg)

Whoto ordena tu biblioteca de fotos por las personas que aparecen en ella, como la vista «Personas» de iCloud o Google Fotos.
La diferencia: **todo funciona en tu propio ordenador.** Tus fotos y los datos de las caras nunca salen de él.

- **Personas:** todas las personas encontradas en tus fotos, listas para ponerles nombre, unirlas, ocultarlas o limpiarlas. Una lista de **Pendientes** te guía.
- **Fotos, Calendario, Lugares:** recorre todas las fotos por fecha, en un calendario o en un mapa.
- **Fotos juntos:** encuentra fotos en las que salen dos o más personas a la vez.
- **Familia:** indica unas cuantas relaciones y Whoto dibuja el árbol familiar y deduce el resto.
- **Además:** detector de fotos duplicadas, exportación a carpetas, copias de seguridad automáticas y **Deshacer** para casi todo.
- En English, 简体中文, 繁體中文, Español, Français, Deutsch, Português, 日本語 o 한국어; claro u oscuro.

Tus fotos solo se leen: nunca se cambian, se mueven ni se suben a internet.

---

## Contenido

- [Inicio rápido](#quick-start)
- [Cómo funciona](#how-it-works) (con diagramas)
- [Tu primera hora con Whoto](#your-first-hour-with-whoto)
- [Guía de cada página](#guide-to-every-page)
- [Ajustes para usuarios avanzados](#settings-for-advanced-users)
- [Solución de problemas](#troubleshooting)
- [Dónde se guardan tus datos](#where-your-data-lives)
- [Código y pruebas](#code-and-tests)
- [Créditos y licencias](#credits-and-licences)

---

<a id="quick-start"></a>
## Inicio rápido

Necesitas **Python 3.9 o posterior**. Estos pasos son para Windows con [Miniconda](https://docs.conda.io/en/latest/miniconda.html),
que es lo que espera `Start Whoto.bat`.

**1. Instalar (una vez).** En una terminal:

```bash
git clone https://github.com/AladingKun/whoto.git
cd whoto
conda create -n whoto python=3.12 -y
conda activate whoto
pip install -r requirements.txt
```

**2. Abrir.** Haz doble clic en **`Start Whoto.bat`**. El navegador se abre en http://localhost:8765.
Deja abierta la ventana negra mientras usas Whoto; ciérrala para pararlo.

**3. Añadir tus fotos.** Haz clic en **Añade tu carpeta de fotos**, escribe su ruta (por ejemplo `D:\Photos`) y pulsa **Enter**.
Whoto escanea la carpeta y agrupa las caras. El primer escaneo descarga una vez los modelos de caras (unos 280 MB).

<details>
<summary><b>Otras formas de instalarlo y usarlo</b> (Python normal, macOS/Linux, comandos de terminal)</summary>

Con Python normal en lugar de conda:

```bash
cd whoto
python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt
python -m whoto serve
```

Todo se puede hacer también desde una terminal, en la carpeta de Whoto:

```bash
python -m whoto scan "D:\Photos"     # escanear (se pueden varias carpetas). Repítelo cuando quieras: solo lee las fotos nuevas o cambiadas
python -m whoto serve                # abrir la página web para ver, nombrar y corregir personas
python -m whoto export "D:\People" --mode copy    # una carpeta por persona con nombre (o: csv / hardlink / symlink)
python -m whoto backup               # hacer una copia de seguridad ahora (backup --list las muestra)
```

Una biblioteca usada en WSL también funciona en Windows: al abrirla por primera vez, las rutas de las fotos pasan a rutas de Windows
(`/mnt/d/Media` pasa a `D:\Media`, tras guardar una copia de seguridad), y vuelven a cambiar si la usas en WSL.

</details>

<details>
<summary><b>Más rápido con una tarjeta gráfica (GPU)</b></summary>

Cambia el paquete `onnxruntime` por uno de estos. Whoto elige la GPU por sí solo; las primeras líneas de un escaneo dicen con qué funciona.

- **NVIDIA (Windows/Linux/WSL):** `pip uninstall onnxruntime && pip install "onnxruntime-gpu[cuda,cudnn]"`
  (la parte `[cuda,cudnn]` instala las bibliotecas de NVIDIA que necesita; sin ella Whoto vuelve a usar la CPU)
- **Cualquier GPU en Windows (AMD/Intel/NVIDIA):** `pip uninstall onnxruntime && pip install onnxruntime-directml`

**¿Cuánto tarda un escaneo?** Unas 2–5 fotos por segundo con la CPU de un portátil, y más de 100 por segundo con una GPU NVIDIA moderna
(unas 140 por segundo con una RTX 4070). Puedes detener un escaneo cuando quieras (Ctrl+C o **Detener**); el siguiente sigue donde lo dejó.

</details>

---

<a id="how-it-works"></a>
## Cómo funciona

Whoto hace lo mismo que la función «Personas» de las apps de fotos del móvil, en cinco pasos.

```mermaid
flowchart TD
    A["Tus carpetas de fotos"] --> B["1. Encontrar caras"]
    B --> C["2. Enderezar cada cara"]
    C --> D["3. Convertir cada cara<br/>en 512 números"]
    D --> E[("library.db")]
    E --> F["4. Agrupar las caras<br/>parecidas en personas"]
    F --> G["Página Personas"]
    G -- "tú nombras, confirmas<br/>y corriges caras" --> H["5. Actualizar grupos,<br/>aprendiendo de ti"]
    H --> G
```

### 1. Encontrar caras

Un detector de caras llamado **SCRFD** mira cada foto y dibuja un recuadro alrededor de cada cara. Para cada cara marca también
**5 puntos** (los dos ojos, la nariz y las dos comisuras de la boca) y da una **puntuación**: lo seguro que está de que es una cara.

Cada foto se mira dos veces:

- **La mirada normal** a toda la foto, reducida a 640 píxeles.
- **Una mirada de cerca** para las caras demasiado grandes para la normal, como una cara que llena la foto o tiene la barbilla cortada.
  La foto se reduce con un borde alrededor, y así se encuentran siempre. Esto añade un 10–15 % al escaneo.

```mermaid
flowchart TD
    P["Una foto"] --> R["Abrirla, bien orientada<br/>(como mucho 2048 píxeles)"]
    R --> N["Mirada normal"]
    R --> X["Mirada de cerca"]
    N --> F["Caras: un recuadro, 5 puntos y una puntuación cada una"]
    X --> F
    F --> S["Guardadas con una imagen pequeña de cada cara"]
```

Las fotos ya escaneadas que no han cambiado se saltan, así que un segundo escaneo solo lee las fotos nuevas y cambiadas.

### 2. Enderezar cada cara

La gente inclina la cabeza y está a distintas distancias. Con los 5 puntos, cada cara se gira, se escala y se recorta a una
imagen de **112 × 112 píxeles** con los ojos, la nariz y la boca siempre en el mismo sitio. Whoto calcula también cuánto está
**girada de lado** cada cara; las caras de perfil nunca se eligen como foto de nadie.

### 3. Convertir cada cara en 512 números

Un modelo de reconocimiento facial llamado **ArcFace** lee cada cara enderezada y devuelve **512 números** (un «embedding»).
Se entrenó para que **las fotos de la misma persona den números parecidos**, y personas distintas den números distintos.

Dos caras se comparan según lo parecidos que sean sus números, de **−1** (opuestos) a **1** (idénticos).
Dos fotos de la misma persona suelen dar **más de 0,5**; dos personas distintas suelen dar mucho menos.

```mermaid
graph LR
    A1(("Anna<br/>foto 1")) ---|0.72| A2(("Anna<br/>foto 2"))
    A2 ---|0.64| A3(("Anna<br/>foto 3"))
    A1 ---|0.58| A3
    B1(("Ben<br/>foto 1")) ---|0.70| B2(("Ben<br/>foto 2"))
    A3 -. "0.21: demasiado débil, se ignora" .- B1
```

*Un ejemplo: las líneas muestran lo parecidas que son dos caras. Solo cuentan los enlaces de 0,5 o más.*

### 4. Agrupar las caras parecidas en personas

Ahora Whoto tiene un montón de caras y debe repartirlas en personas. Lo hace en dos pasos:

1. **Enlazar cada cara con las más parecidas.** Para cada cara, Whoto busca las 20 caras más parecidas y guarda los enlaces de **0,5 o más**.
   Dos caras de la misma foto solo se enlazan si está claro que son la misma persona (un espejo o un collage), porque una persona
   rara vez sale dos veces en una foto.
2. **Dividir la red de enlaces con «Chinese whispers»** (el juego del teléfono escacharrado). Cada cara empieza siendo su propio grupo. Luego, ronda tras ronda,
   cada cara se une al grupo hacia el que más tiran sus enlaces (el grupo con la mayor suma de fuerzas de enlace). Los grupos se extienden
   por las caras muy enlazadas como un susurro que pasa por una sala, y se paran en los enlaces débiles. Tras unas rondas ya nada cambia
   y los grupos están hechos.

```mermaid
flowchart LR
    S["Cada cara es<br/>su propio grupo"] --> R["Cada cara se une al grupo<br/>al que apuntan sus enlaces más fuertes"]
    R --> Q{"¿Alguna cara<br/>cambió de grupo?"}
    Q -- sí --> R
    Q -- no --> D["Hecho: cada grupo<br/>es una persona"]
```

Un grupo con **3 caras o más** se convierte en una persona en la página Personas. Los grupos más pequeños, y las caras **pequeñas (menos de 40 píxeles)
o poco claras (puntuación por debajo de 0,65)**, van a **Caras sin ordenar**, donde puedes ordenarlas a mano.

### 5. Actualizar grupos, aprendiendo de ti

Agrupar nunca es perfecto, así que Whoto aprende de lo que haces. Poner nombre a una persona, confirmar caras o responder **¿La misma persona?**
sirve para la siguiente **Actualizar grupos** (en Pendientes):

```mermaid
flowchart TD
    A["Caras que confirmaste"] --> T["Las caras de confianza de cada persona con nombre:<br/>las confirmadas, más las que vinieron con<br/>el grupo y coinciden con sus vecinas"]
    T --> M["Cada una de las demás caras se compara<br/>con todas las caras de confianza"]
    M --> Q1{"¿Cerca de al menos 2 caras de confianza<br/>de una persona (0,5+)?"}
    Q1 -- sí --> J["Se une a esa persona"]
    Q1 -- no --> Q2{"¿Coincide con sus caras confirmadas<br/>de menos de 2 años? (0,45+)"}
    Q2 -- sí --> J
    Q2 -- no --> C["Se agrupa con las demás sobrantes<br/>(Chinese whispers, como en el paso 4)"]
    C --> N["3+ caras: un grupo nuevo sin nombre<br/>menos: Caras sin ordenar"]
```

Unas cuantas reglas evitan que un error se convierta en muchos:

- **Las caras que confirmas nunca se mueven.** Ni al actualizar, ni al volver a escanear.
- **Las caras que Whoto añadió por su cuenta** (marcadas *auto*) nunca son de confianza, y deben ganarse su sitio en cada actualización.
  Una cara equivocada no puede atraer más caras equivocadas.
- **Cada aspecto de una persona se respalda a sí mismo.** Una persona puede verse muy distinta de niña y de adulta. Una cara es de confianza cuando
  coincide con sus vecinas más cercanas del grupo, no con una cara «media», así que ningún aspecto queda fuera.
- **Las caras poco claras no responden por nadie.** Una nuca o una cara borrosa se parecen para el modelo sea quien sea. Esas caras pueden
  unirse a una persona, pero no se usan para reconocer a otras. (En la biblioteca del autor eran el 5 % de las caras pero el 75 % de las confusiones;
  dejarlas fuera bajó las confusiones de una prueba de 13 a 0.)
- **Crecer.** Los niños cambian, y una cara se parece más a las fotos de la misma persona de años cercanos. Una cara que se queda justo por debajo del
  listón habitual aún puede unirse a una persona si coincide con sus caras confirmadas de menos de 2 años de diferencia con la foto, y claramente con nadie más.
- **Una cara solo deja a una persona con nombre por un sitio mejor:** otra persona con nombre a la que encaja claramente mejor, o un grupo que es
  sobre todo otra persona.
- **Normalmente, una persona por foto.** Whoto solo añade una segunda cara de alguien a una foto en la que ya está si se parece claramente
  a su otra cara de esa foto (un collage o un espejo). Las caras que pones tú siempre se quedan.

Las preguntas **¿La misma persona?** salen de comparar grupos enteros: Whoto pregunta por parejas de grupos que se parecen pero nunca salen en la misma
foto (dos personas una al lado de otra en una foto son dos personas distintas).

---

<a id="your-first-hour-with-whoto"></a>
## Tu primera hora con Whoto

1. **Escanea tus fotos** (ver [Inicio rápido](#quick-start)).
2. **Abre Pendientes** arriba en el menú y ve de arriba abajo. Muestra lo que queda, con un botón para cada cosa:
   - **¿La misma persona?** ¿Este grupo es la misma persona que aquel? Un clic los une.
   - **Grupos a los que poner nombre:** los grupos sin nombre más grandes. Empieza por tu familia y tus amigos.
   - **Caras que revisar:** caras de tus personas con nombre de las que Whoto no está seguro.
   - **Fotos duplicadas**, **Desconocidos que limpiar** y **Caras sin ordenar** (opcional).
   - **Actualizar grupos:** úsalo tras una tanda de cambios. Las personas con nombre atraen las caras correctas, así que la calidad mejora sobre la marcha.
3. **¿Te has equivocado?** Pulsa **↶ Deshacer** (o Ctrl+Z).

---

<a id="guide-to-every-page"></a>
## Guía de cada página

Haz clic en una sección para abrirla.

<details>
<summary><b>Personas</b>: poner nombre, unir y corregir grupos</summary>

- **Personas** muestra cada grupo de caras que Whoto cree que es una persona. Haz clic en uno y escribe un nombre.
  **Ordena** por **Más fotos**, **Nombre** o **Vistos recientemente** (quién sale en tus fotos más nuevas). Tu elección se recuerda.
- **Pasa el ratón por una tarjeta** para ver cuatro botones pequeños que funcionan sin recargar la página:
  - **★** (arriba a la izquierda): marca a una persona con nombre como favorita. Las favoritas siempre van primero.
  - **Foto** (arriba a la derecha): elige la cara que se muestra.
  - **✎** (abajo a la derecha): escribe un nombre ahí mismo. El nombre de una persona que ya existe une a las dos (pregunta antes).
    **Enter** guarda, **Esc** cancela.
  - **Ocultar** (abajo a la izquierda): la tarjeta desaparece al momento (**Mostrar** en Personas → Ocultos).
- **Poner nombre a una persona la fija:** los escaneos siguientes añaden sus fotos nuevas automáticamente.
- **Elegir una foto:** haz clic en **✎** sobre la foto, o en la foto de la página de la persona, y elige una de sus caras más nítidas.
  O haz clic derecho en cualquier cara suya y elige **Usar como foto de …**.
- **Poner nombre a un grupo o unirlo no garantiza cada cara que contiene.** Una persona con nombre tiene tres tipos de caras:
  - **Confirmada ✓:** caras que confirmaste, moviste o asignaste tú. Nunca se mueven.
  - **Vinieron con el grupo** cuando le pusiste nombre o lo uniste. Las que coinciden con las demás del grupo son de confianza.
    Al unir, una cara que no se parece a ninguno de los dos grupos entra como *auto*.
  - **auto:** caras que Whoto añadió por su cuenta. Nunca son de confianza y se revisan en cada actualización.
- **Al actualizar grupos**, una cara sin confirmar solo deja a una persona con nombre por un sitio mejor. La página de la persona muestra qué entró o salió.
- **Revisar caras:** las caras que quizá no sean de la persona se marcan **revisar**.
  - **Menos seguras primero** encuentra las caras que no encajan; **Más seguras primero** te deja confirmar páginas enteras rápido.
  - Haz clic en las caras para seleccionarlas (**Mayús+clic** selecciona un rango), luego **No es esta persona** o **Mover a…**.
  - **Confirmar seleccionadas**, o **Confirmar toda la página** para confirmar todas las caras que no seleccionaste.
  - Pestañas: **Sin confirmar** y **Confirmada ✓**.
- **¿La misma persona?** muestra una persona cada vez con todos los grupos que podrían ser ella, los más probables primero.
  Haz clic en los grupos que son ella (**Seleccionar muy probables** elige los más probables), luego **Sí a los seleccionados, No al resto**.
  **Parejas** muestra en cambio una pregunta cada vez.
- **Parecidas** (una pestaña en la página de una persona): caras que se le parecen pero no están en su grupo. Útil para distinguir parientes.
  Elige las correctas y haz clic en **Sí**, o en **No es *nombre*** para que no vuelvan a salir.
- **¿La misma persona partida en dos?** Pon el mismo nombre a los dos grupos, o usa **Unir a…**.
- **Caras sin ordenar:** caras vistas menos de 3 veces, o pequeñas o borrosas. Pestañas: **Vale la pena mirar** (caras nítidas en fotos con personas
  a las que pusiste nombre, a menudo parientes y amigos), **Otras caras nítidas**, **Pequeñas o poco claras** y **Todo**.
  **Mostrar por foto** da una fila por foto, con un botón **Eliminar** para todas sus caras sin ordenar.
- **Desconocidos que limpiar** (en Pendientes): grupos sin nombre, los de menos fotos primero, casi siempre gente del fondo.
  **Los grupos vistos un solo día** también cuentan como desconocidos (un guía turístico, invitados de una boda); llevan la etiqueta **un día**.
  Filtra por tamaño, selecciona los grupos que no conoces y luego **Ocultar seleccionados** o **Eliminar sus caras…**.
  **Ocultar los N de esta lista** oculta de una vez todos los grupos que muestra el filtro.
- **⋯ Más** (en la página de una persona): **Unir a…**, **Ocultar**, **Deshacer grupo** (conserva las caras, quita el grupo) y
  **Eliminar todas las caras…** (para un grupo de desconocidos; pregunta antes).
- **Ocultar** deja a los desconocidos fuera de la lista, también cuando llegan fotos nuevas.
- **Una persona puede salir más de una vez en una foto** (un collage, un espejo, una foto de una foto). Las caras que pones tú siempre se quedan.
  Cuando Whoto ordena por su cuenta, solo añade una segunda cara que se parezca claramente a la otra cara de esa persona en la foto.
- **Buscar personas:** donde escribas un nombre, aparecen sugerencias mientras escribes (basta parte del nombre).
  **↑↓** y **Enter** eligen una, o elige **＋ Persona nueva**. Pulsa **/** para saltar al cuadro de búsqueda de personas.
- **Seleccionar:** en Revisar caras, Sin ordenar, Desconocidos y Parecidas, la barra de arriba muestra lo que puedes hacer al seleccionar algo.
  **Mostrar N por página** muestra más a la vez (por ejemplo 1.000 caras).
- **Deshacer** (**↶ Deshacer** o Ctrl+Z) revierte tu último cambio, hasta 50 pasos. **Actualizar grupos** borra el historial, porque las caras se mueven.
- **Las teclas** se muestran en los botones (por ejemplo Desconocidos **A/C/H/D**, ¿La misma persona? **1–9, Y, O, S**).

</details>

<details>
<summary><b>Fotos, el visor y la página de una foto</b></summary>

- **Fotos:** todas las fotos en una lista larga, las más nuevas primero (o **Más antiguas primero**), agrupadas por mes, con **Ir a…** un año.
  Se cargan más fotos al desplazarte.
- **El visor:** haz clic en cualquier foto para verla a pantalla completa.
  - **← →** (o deslizar) para la foto anterior o siguiente, **F** muestra u oculta los nombres en las caras, **Esc** cierra.
  - **Mostrar en la carpeta** (o **O**) abre la carpeta en el Explorador de archivos con la foto seleccionada.
  - **Zoom:** rueda del ratón o pellizco para ampliar donde está el puntero, arrastra para moverte, doble clic para ampliar y otro (o **0**) para ajustar.
- **La página de una foto** (**Detalles** en el visor) tiene la foto y un panel al lado:
  - **Personas:** cada cara con su nombre, **Nombre…** para las caras sin nombre, **✓ Sí** para los nombres que adivinó Whoto, **¿No es esta persona?** para corregir uno.
  - **Cuándo**, **Dónde** (lugar y un mapa pequeño), **Cámara** (cámara, objetivo, exposición, tamaño) y **Archivo** (carpeta, copias de esta foto).
  - Bajo la foto: fotos de **El mismo día** y de **Cerca** (a menos de 1 km).
- **Haz clic derecho en el recuadro de una cara** para corregir solo esa cara: **Pon nombre a esta cara…**, **✓ Sí, es …**, **Quitar de …** o **Eliminar esta cara**
  (para cosas que no son caras; no vuelve al reescanear).
- **Seleccionar caras en una foto:** haz clic en los recuadros (se vuelven azules), luego **Eliminar las N caras seleccionadas**, o clic derecho para
  **Conservar las seleccionadas, eliminar las otras N** (útil para tu familia entre una multitud).
- **Eliminar todas las caras** (la tecla **Supr** en el visor): para fotos de gente que no conoces. **Deshacer** las recupera.
- **Buscar más caras:** vuelve a mirar una foto con más detalle (caras pequeñas, lejanas y de cerca). Los nombres se conservan.
- **Añadir una cara** (**A** en el visor): arrastra un recuadro alrededor de una cara que Whoto no vio y escribe quién es.
- **Fotos sin personas** (enlace en Lugares): todas las fotos sin caras encontradas, para buscar caras que faltan.

</details>

<details>
<summary><b>Calendario, Lugares, Fotos juntos y búsqueda</b></summary>

- **Calendario:** tus fotos por fecha, en cuatro niveles (**Calendario › 2018 › septiembre › 2 de septiembre**).
  - **Calendario:** **Este día** (la fecha de hoy en años anteriores) y una tarjeta por cada año.
  - **Un año:** doce meses pequeños, cada día sombreado según cuántas fotos tiene (más oscuro es más).
  - **Un mes:** un calendario grande con una foto de cada día.
  - **Un día:** todas sus fotos, y **Quién** sale en ellas.
  - **‹ ›** o **← →** van al año, mes o día anterior y siguiente.
  - Escribe un nombre arriba para ver el calendario de solo esa persona; añade hasta 5 personas para ver solo los días en que salen **todas**.
  - Las fotos sin fecha no están en el calendario; la página dice cuántas hay.
- **Lugares:** un mapa de dónde se hicieron tus fotos, con la ubicación que guardan los móviles en cada foto.
  - Las fotos se agrupan en burbujas; haz clic en una para ampliar. Las fotos visibles se listan bajo el mapa.
  - Escribe un nombre arriba para ver solo sus fotos; añade hasta 5 personas para ver dónde estuvieron juntas.
  - Los nombres de lugares se calculan en tu ordenador con una lista de las ciudades del mundo (GeoNames, se descarga una vez, 3,5 MB).
  - Las imágenes del mapa vienen de OpenStreetMap: ve qué parte del mapa miras, no tus fotos ni sus ubicaciones.
    **Sin internet** Whoto dibuja él mismo un mapa más sencillo. **Ajustes → Mapa: Solo sin conexión** lo usa siempre.
- **Fotos juntos** (también el cuadro de quién en Fotos): fotos en las que salen varias personas (hasta 5) a la vez.
  **Solo ellos** muestra solo fotos en las que no sale nadie más.
- **El cuadro de búsqueda de arriba** encuentra personas, fechas y lugares: un año (`2015`), un mes (`March 2015`, `2015-03`, `2015年3月`),
  un día (`2015-03-09`) o parte del nombre de un lugar (`beij`).
- **Mostrar: Todas las fotos · Con personas · Con personas a las que pusiste nombre** (en Lugares y en las páginas de días) deja fuera las fotos sin personas.

</details>

<details>
<summary><b>Familia</b>: relaciones y el árbol familiar</summary>

- **Familia** (una pestaña en la página de una persona con nombre): elige una relación (padre o madre, hijo o hija, hermano o hermana, medio hermano, hermanastro, cónyuge, excónyuge,
  abuelo o abuela, nieto o nieta, tío o tía, sobrino o sobrina, primo o prima, pariente) y escribe un nombre.
  Se lee en los dos sentidos: «Padre o madre: Anna» en la página de Ben muestra «Hijo o hija: Ben» en la de Anna.
- **Deducido automáticamente** (marcado, con el motivo): el padre de un padre es un abuelo, el hermano de un padre es un tío, sus
  hijos son primos, los hijos de una misma persona son hermanos, etc. Si Ben es hijo de Anna y Cara es hermana de Ben, Cara es hija de Anna.
  Los dos padres de un hijo se consideran pareja, salvo que los marques como **excónyuges**.
  Los medios hermanos, hermanastros, excónyuges y otros parientes no transmiten nada. **×** en una relación deducida evita que vuelva.
- **Las relaciones imposibles se rechazan**, con el motivo: nadie puede ser su propio antepasado, un hijo tiene como mucho dos padres,
  y un hermano, cónyuge o primo no puede ser también un antepasado. Casarse con un primo, un hermanastro o un cuñado está permitido.
  **Familia → Problemas** lista los errores antiguos, con **Quitar** para cada uno.
- **Familia → Árbol familiar:** la familia de una persona. Las flechas **bajan** o **suben un nivel**: **Familia cercana**, **+ Abuelos**,
  **+ Tíos y primos**, **+ Familia política**. Haz clic en alguien y elige ver su familia para mover el árbol a esa persona.
- **Familia → Relaciones:** toda la familia como una red que puedes arrastrar, cada relación con el color de su tipo.
- Unir grupos conserva sus relaciones, y **Deshacer** revierte añadir o quitar una.

</details>

<details>
<summary><b>Carpetas y escaneo</b></summary>

- **Ajustes → Carpetas y escaneo** lista las carpetas en las que busca Whoto, con cuántas fotos y caras tiene cada una.
  - Añade una carpeta y se escanea al momento. **Buscar fotos nuevas** encuentra fotos nuevas, cambiadas y borradas.
  - Los escaneos funcionan en segundo plano con una barra de progreso; **Detener** conserva lo hecho. Después se actualizan los grupos.
  - **⋯ → Quitar de Whoto…** quita de la biblioteca las fotos y caras de una carpeta (pregunta antes y guarda una copia de seguridad; los archivos no se tocan).
- **Detector de caras** (en Ajustes):
  - **Estándar** (SCRFD-10G): el más rápido.
  - **Preciso** (SCRFD-34G): más o menos la mitad de rápido, encuentra un 6 % más de caras (de lado y boca abajo, pequeñas en el fondo).
    Descarga 39 MB una vez.
- **Reescaneo completo…** (en Carpetas): vuelve a leer todas las fotos con el detector elegido (unos 35 minutos para 80.000 fotos con Preciso).
  Las caras de personas con nombre y las que confirmaste se conservan tal cual.
- Los escaneos decodifican los JPEG grandes a la mitad de tamaño (al menos 1.400 píxeles), un 15 % más rápido y con las mismas caras.

</details>

<details>
<summary><b>Fotos duplicadas, Exportar y Copias de seguridad</b></summary>

- **Fotos duplicadas** (en Pendientes): la misma foto en más de una carpeta cuenta dos veces a todos los que salen.
  Whoto encuentra las copias comparando las caras y luego la foto entera, así que fotos hechas con un segundo de diferencia no se confunden con copias.
  - **Copias** muestra cada grupo con la mejor marcada **Conservar** (la más grande; haz clic en otra para conservar esa).
  - **Excluir las demás** pasa los nombres y confirmaciones a la foto que conservas. **Tus archivos no se tocan**, y Deshacer las recupera.
  - **Casi la misma foto** lista fotos que pueden ser tomas distintas: míralas antes de excluir ninguna.
  - **No son copias** evita que un grupo vuelva a salir; **Excluidas** lista todas las copias, con **Recuperar**.
- **Exportar** (**Exportar…** en Personas, o **⋯ Más → Exportar sus fotos…** en la página de una persona): escribe una carpeta y luego
  **Copiar las fotos** (una carpeta por persona), **Enlazar las fotos** (no ocupa espacio, solo en la misma unidad) o **Solo una lista** (`people.csv`).
  Exportar otra vez solo añade lo nuevo.
- **Copias de seguridad:** una copia de la biblioteca (todo lo que ordenaste, no tus fotos) se guarda en `backups/` una vez al día, y antes de pasos grandes
  como quitar una carpeta o actualizar grupos. Se conservan las 2 más nuevas (cámbialo en **Ajustes**), más las que hagas con **Hacer copia ahora**.
  Para volver a una, detén Whoto y ejecuta `python -m whoto backup --restore "NAME"` (`backup --list` las muestra).
- **Empezar de cero:** `python -m whoto reset --yes` quita todos los grupos, nombres y respuestas (las fotos y caras se quedan) y vuelve a agrupar desde
  cero. Antes guarda una copia de seguridad.

</details>

<details>
<summary><b>Ajustes</b></summary>

- **Idioma:** English, 简体中文, 繁體中文, Español, Français, Deutsch, Português, 日本語 o 한국어.
- **Apariencia:** Claro, Oscuro o Igual que el sistema.
- **Detector de caras:** Estándar o Preciso (ver Carpetas y escaneo).
- **Mapa:** En línea (imágenes de OpenStreetMap) o Solo sin conexión (nada sale por internet).
- **Copias de seguridad:** cada cuánto (cada día, cada semana o solo antes de pasos grandes) y cuántas conservar (1, 2, 3, 5 o 10).

</details>

---

<a id="settings-for-advanced-users"></a>
## Ajustes para usuarios avanzados

Los ajustes de agrupación, desde la terminal:

| Ajuste | Por defecto | Qué hace |
|---|---|---|
| `--threshold` | 0.50 | Lo parecidas que deben ser dos caras para contar como una persona. Más alto: menos confusiones, más grupos partidos. |
| `--min-faces` | 3 | Cuántas caras necesita un grupo para salir en Personas. |
| `--det-size` (scan) | 640 | El tamaño al que se reducen las fotos para buscar caras. Más grande encuentra caras más pequeñas en fotos de grupo, pero es más lento. |

```bash
python -m whoto cluster --threshold 0.55        # más estricto
python -m whoto cluster --min-faces 2           # crear grupos también para personas vistas dos veces
python -m whoto scan "D:\Photos" --det-size 960
python -m whoto stats
```

Empieza con los valores por defecto. Pon nombre primero a tus personas principales y luego actualiza los grupos.

---

<a id="troubleshooting"></a>
## Solución de problemas

- **La página no se abre:** Whoto no está en marcha, u otro programa usa el puerto 8765. Vuelve a abrirlo, o ejecuta
  `python -m whoto serve --port 8766` y abre ese puerto.
- **Algo se ve mal tras un cambio:** **↶ Deshacer** (Ctrl+Z) revierte los últimos pasos. Para problemas mayores, restaura una copia de seguridad.
- **«Couldn't open the folder: Exec format error»** (Mostrar en la carpeta, en WSL): WSL no puede abrir programas de Windows cuando systemd está activo.
  Arréglalo una vez en una terminal de WSL: `echo ':WSLInterop:M::MZ::/init:PF' | sudo tee /usr/lib/binfmt.d/WSLInterop.conf`,
  luego ejecuta `wsl --shutdown` en Windows PowerShell y vuelve a abrir Whoto.

---

<a id="where-your-data-lives"></a>
## Dónde se guardan tus datos

Todo se guarda en la carpeta de Whoto (la que contiene `Start Whoto.bat`), así que al mover o copiar la carpeta te llevas tus datos:

| Archivo o carpeta | Qué contiene |
|---|---|
| `library.db` | Todas las caras, nombres y respuestas, en un archivo SQLite |
| `library.faces.npz` | Una copia de los números de las caras, para ir más rápido (se reconstruye si se borra) |
| `backups/` | Copias de seguridad automáticas (alrededor de 1 GB cada una para 80.000 fotos) |
| `models/` | Los modelos de caras |
| `places/` | La lista de ciudades, para los nombres de lugares, y el mapa sin conexión |
| `cache/` | Miniaturas |

Usa `--db path\to\other.db` para tener bibliotecas separadas. Tus fotos nunca se modifican, se mueven ni se suben a internet.
Lo único que Whoto descarga de internet son los modelos de caras y la lista de ciudades (una vez cada uno), y las imágenes del mapa en Lugares.

---

<a id="code-and-tests"></a>
## Código y pruebas

Cómo está organizado el código, cómo añadir un idioma y cómo ejecutar las pruebas: mira el [README en inglés](docs/development.md).

---

<a id="credits-and-licences"></a>
## Créditos y licencias

- **Modelos de caras:** [InsightFace](https://github.com/deepinsight/insightface) `buffalo_l` (SCRFD y ArcFace), descargados de InsightFace
  la primera vez. Su licencia es **solo para uso no comercial**, así que Whoto es una herramienta personal y gratuita. El detector Preciso es una versión de
  SCRFD-34G alojada por el proyecto [Immich](https://immich.app).
- **Nombres de lugares:** [GeoNames](https://www.geonames.org) (CC BY 4.0).
- **Mapas:** © colaboradores de [OpenStreetMap](https://www.openstreetmap.org/copyright), dibujados con [Leaflet](https://leafletjs.com).
