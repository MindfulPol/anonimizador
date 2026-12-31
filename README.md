# Anonimizador

Quita los datos personales de documentos de trabajo (nóminas, vidas laborales, modelos de la AEAT, informes mercantiles, registros de jornada, fotos y capturas…) **sin que salgan del ordenador**, para poder analizarlos después con Claude, ChatGPT u otra IA.

- `PEREZ GARCIA, LUCIA` → `[PERSONA_7]`
- `12345678Z` → `[DNI_3]`
- `TALLERES EJEMPLO S.L.` → `[EMPRESA_2]`

La misma persona lleva **la misma etiqueta en todos los documentos del caso**, así que la IA puede cruzar nóminas, vida laboral y registro de jornada sin saber quién es nadie. Una tabla privada, guardada solo en tu ordenador, permite volver a poner los nombres reales en la respuesta.

Todo funciona en local con modelos gratuitos ([Ollama](https://ollama.com)). Solo hace falta internet la primera vez, para descargarlos.

## Instalación (una sola vez, con internet)

1. Descarga esta carpeta (botón verde **Code → Download ZIP** en GitHub) y descomprímela en un sitio fijo, por ejemplo `Documentos\anonimizador`.
2. Haz doble clic en **`iniciar.bat`** (Windows) o **`iniciar.command`** (Mac). La primera vez instala Ollama y descarga los modelos (unos 15 GB, puede tardar un buen rato).
3. En Windows aparece en el escritorio un icono **Anonimizador**. A partir de ahí ya no hace falta internet.

## Dos usos

| | Informes y actas de la Inspección | Documentación de la empresa |
|---|---|---|
| Qué entra | Word (`.docx`, `.doc`) o PDF | Nóminas, Hacienda, vida laboral, registros, fotos… |
| Qué sale | **El mismo documento**, en Word o PDF, sin membretes, firma, CSV ni logos | Texto para pegar en una IA y copia en PDF con los datos en amarillo |
| Etiquetas | `(TRABAJADOR_1)`, `(DNI TRABAJADOR_1)`, `(CIF EMPRESA_1)`, `(OS_1)`… | `[PERSONA_1]`, `[DNI_1]`… |
| Tabla | `TABLA_EQUIVALENCIAS.xlsx`, con una hoja `AVISOS` | `tabla_etiquetas.json` |

En **informes y actas**:
- Las erratas de un nombre o un DNI se unifican y se avisa. Dos personas con el mismo nombre (padre e hijo) llevan etiquetas distintas; si no se sabe a cuál se refiere, sale `[COMPROBAR: TRABAJADOR_1 O TRABAJADOR_2]`.
- Las referencias a denuncias, diagnósticos, afiliación sindical y extranjería las busca la IA local. Es la parte menos segura: cada una sale en los avisos para que la revises.
- Si queda un dato conocido, el documento **no se entrega**, y `REVISAR.txt` dice que el trabajo no está terminado.
- Un nombre que no haya visto ningún modelo no lo puede echar en falta la comprobación final: **lee siempre el documento**.
- Los `.doc` antiguos necesitan Word (Windows) o LibreOffice para conservar el formato. En un Mac sin ellos se convierten, pero pueden perder tablas y numeración.
- La tabla lleva los datos reales. Está en `privado/` y nunca entra en el ZIP.

## Cómo se usa

1. Doble clic en el icono **Anonimizador** del escritorio. Se abre en el navegador, pero funciona **sin internet**: es una página que sirve tu propio ordenador. Para cerrarla, cierra la ventanita negra minimizada.
2. **Arrastra todos los documentos del caso** a la ventana, elige si son informes o documentación de la empresa y pulsa **Anonimizar**. Verás una barra de progreso con el tiempo que queda.
3. **Lee el recuadro amarillo** y revisa el resultado. En los PDF verás primero una **copia con el mismo aspecto que el original**, con cada dato quitado sobre fondo amarillo y su etiqueta: compárala con el original (lo que no esté en amarillo sigue ahí). Después pulsa **Copiar todo el caso** y pégalo en la IA.
4. Cuando la IA responda, ve a **2. Recuperar nombres**, pega la respuesta y te devuelve el texto con los nombres reales. **Ese texto ya no se puede pegar en ninguna IA.**

Los casos se guardan en `Anonimizador/casos` dentro de tu carpeta de usuario:
- `salida/`: lo anonimizado, lo único que se puede compartir: el texto (`documento_NN.txt`) y, de cada PDF, su copia anonimizada (`documento_NN.pdf`).
- `privado/`: la tabla de etiquetas y los nombres originales de los archivos. **No compartir nunca.**

## Pedírselo a Claude (Claude Code) sin que vea los documentos

El anonimizador también es un comando de terminal, así que Claude Code puede usarlo él solo. El comando lee los originales **en local** y Claude solo lee el resultado anonimizado.

Basta con decirle, por ejemplo:

> *Usa el comando `anonimizador` (mira `anonimizador --help`) para anonimizar la carpeta `Anonimizador\originales\caso-garcia` y luego analiza si las nóminas cumplen el convenio.*

La ayuda del comando ya le explica a cualquier asistente qué no puede hacer: abrir los originales o su carpeta, leer `privado\` o ejecutar `restaurar`. Recuperar los nombres reales en su respuesta lo haces tú, en la pestaña **2. Recuperar nombres** de la aplicación: los casos que lanza Claude también aparecen ahí.

**Opcional, para más seguridad:**
- [`para-claude/skills/anonimizar/`](para-claude/skills/anonimizar/SKILL.md): cópiala en `%USERPROFILE%\.claude\skills\` y Claude la usará sola cada vez que haya documentos de un caso (o escribe `/anonimizar`).
- [`para-claude/settings.json`](para-claude/settings.json): permisos para `%USERPROFILE%\.claude\settings.json` que **bloquean** que Claude lea `originales\` y `privado\`.

> Las instrucciones son una barrera fuerte, pero no absoluta: un asistente con terminal podría saltárselas por error. Cuando Claude te pida permiso para un comando que toque `originales\`, que no sea `anonimizador`, dile que no. La opción más segura sigue siendo la aplicación: ahí Claude no interviene.

```
anonimizador anonimizar CARPETA --json   # anonimiza y devuelve rutas y recuentos, sin datos reales
anonimizador anonimizar CARPETA --modo informes --json   # informes y actas, en Word o PDF
anonimizador casos                       # lista los casos
anonimizador app                         # abre la aplicación
```

## Lo que tienes que saber

1. **Revisa siempre el resultado antes de enviarlo.** Funciona muy bien, pero no es infalible, sobre todo con letra a mano.
2. **Quita** nombres, DNI/NIE, NAF, CCC, CIF, IBAN, teléfonos, emails, calles y códigos postales. **No siempre quita** pueblos, nacionalidades ni datos sensibles que no son nombres (violencia de género, asilo, salud…). Junto con un pueblo pequeño y unas fechas pueden identificar a alguien. Esos casos mejor no subirlos a ninguna IA.
3. Los importes, fechas, horas y conceptos **se mantienen**, que es lo que la IA necesita para analizar.
4. Los archivos se renombran (`documento_01.txt`…), porque los nombres de archivo a menudo llevan el nombre o el DNI.
5. **Copias en PDF:** el texto original se borra del archivo, no solo se tapa, y cada copia se comprueba antes de guardarla; si queda algún dato, no se guarda y lo dice `REVISAR.txt`. Las **páginas escaneadas** salen en gris con un aviso (su texto anonimizado está en el `.txt`), y los **logos, firmas y sellos** no se tocan. Excel y Word, de momento, solo en texto.
6. **Consúltalo antes con el Delegado de Protección de Datos.** Los datos seudonimizados siguen siendo datos personales según el RGPD, y existe el deber de sigilo.

## Tiempos orientativos

En un portátil con 32 GB de memoria (Intel Core Ultra / AMD Ryzen AI):
- PDFs con texto (nóminas, 347, vida laboral): 1–3 min por caso
- Cada página escaneada o foto: ~1 min más. La opción *Lectura rápida* lo reduce a la mitad, pero no la uses si hay letra a mano.

Requisitos: **16 GB de memoria como mínimo, 24–32 GB recomendado**, unos 15 GB de disco. En Windows, evita los portátiles con Snapdragon (ARM).

## Resultados de la prueba

Probado con 28 documentos reales (unos 1.030 datos personales, revisados a mano):

| Detección | Nombres quitados | Todos los datos |
|---|---|---|
| Solo reglas | 1 % | 67 % |
| Reglas + GLiNER | 96,9 % | 98,8 % |
| **Reglas + GLiNER + Qwen 3.5 4B** (la configuración por defecto) | **100 %** | **99,8 %** |

| OCR (escaneos) | Velocidad | Letra a mano |
|---|---|---|
| **Qwen 3.5 9B** (por defecto) | ~33 s/página | ✅ correcta |
| GLM-OCR (*lectura rápida*) | ~15 s/página | ❌ se inventa horas |

Los modelos más grandes (Qwen 3.5 9B y Gemma 4 12B como detectores) no detectaban mejor y tardaban el doble.

---

## Para desarrolladores

```
documento ─► texto (capa PDF / Excel / Word) u OCR con un modelo de visión (Ollama)
          ─► detección: reglas + GLiNER2-PII + LLM pequeño (solo enumera entidades, nunca reescribe)
          ─► registro común del caso: etiquetas consistentes, todas las variantes del nombre
          ─► sustitución ─► comprobación final ─► salida/ + privado/
```

- `anonimizador/core.py`: detectores y `Registry` (etiquetas y sustitución)
- `anonimizador/extract.py`: lectura de archivos y OCR
- `anonimizador/pipeline.py`: el proceso completo, con progreso ponderado
- `anonimizador/informes.py`: reglas de informes y actas (roles, titulares, numeración, borrados, avisos). Los modelos solo enumeran nombres y eligen entre opciones cerradas
- `anonimizador/word.py`, `informe_pdf.py`, `tabla.py`: escribir el resultado en Word, PDF y Excel
- `anonimizador/web.py` + `static/index.html`: la app local (Flask, solo escucha en `127.0.0.1`)
- `tools/evaluate.py`: mide fugas contra un fichero de verdad propio (que **no** se sube al repositorio)

```bash
uv sync --python 3.12 --extra dev
uv run pytest
uv run anonimizador anonimizar CARPETA --json      # línea de comandos
uv run anonimizador-web                              # la app
```

Privacidad: GLiNER se ejecuta en local (`gliner2[local]`) y la app arranca con `HF_HUB_OFFLINE=1`, así que no descarga nada en tiempo de ejecución. Ollama escucha solo en local. **No subas nunca documentos reales, salidas ni ficheros de verdad al repositorio**: el `.gitignore` los excluye.

Licencia MIT.
