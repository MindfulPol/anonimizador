---
name: anonimizar
description: Anonimiza en local documentos con datos personales (nóminas, vidas laborales, registros de jornada, modelos de la AEAT, escaneos, fotos, Excel) antes de analizarlos, sin ver nunca los originales. Úsala siempre que haya que leer, revisar o analizar documentos de un caso o de la carpeta Anonimizador/originales, o cuando el usuario diga "anonimiza".
---

# Anonimizar documentos antes de analizarlos

Los documentos originales contienen datos personales. **Tú nunca los abres.** El comando `anonimizador` los lee en local y escribe una versión anonimizada; tú trabajas solo con esa versión.

## Pasos

1. **Averigua la ruta** de la carpeta o de los archivos del caso. Si el usuario no la da, pregúntala. No listes ni abras su contenido para buscarla: pide la ruta.

2. **Ejecuta** (con comillas, la ruta puede tener espacios):
   ```
   anonimizador anonimizar "RUTA" --json
   ```
   Puede tardar varios minutos (≈1 min por página escaneada). Si tu herramienta de terminal tiene límite de tiempo, ejecútalo en segundo plano y espera a que termine. Avisa al usuario de que está en marcha.

3. **Lee el JSON** que devuelve: `salida` (carpeta del resultado), `documentos`, `copias_pdf`, `todo_junto`, `revisar`, `avisos`, `etiquetas`.

4. **Lee primero `REVISAR.txt`** (`revisar`) y resume los avisos al usuario: páginas que no se pudieron leer, posibles datos sin quitar…

5. **Analiza** leyendo solo archivos de la carpeta `salida`: `caso_completo.txt` para todo junto, o `documento_NN.txt` uno a uno. Los `documento_NN.pdf` son copias anonimizadas con el formato original, pensadas para que la persona revise; para analizar, usa los `.txt`.

6. Al terminar, recuerda al usuario que puede recuperar los nombres reales de tu respuesta en la aplicación Anonimizador (pestaña *2. Recuperar nombres*, caso indicado en `caso`).

## Cómo leer el texto anonimizado

- Las etiquetas sustituyen datos personales: `[PERSONA_3]`, `[DNI_1]`, `[NIE_2]`, `[EMPRESA_2]`, `[DIRECCION_4]`, `[ID_7]` (NAF, CCC, expedientes…), `[TEL_1]`, `[CUENTA_1]`, `[CP_1]`.
- **La misma etiqueta es la misma entidad en todos los documentos del caso**: úsala para cruzar nóminas, vida laboral y registros de jornada.
- Importes, fechas, horas, categorías y conceptos son reales.
- `documento_NN` sustituye al nombre del archivo; el nombre original no se muestra a propósito.

## Prohibido

- Abrir, leer, buscar dentro o copiar los archivos originales, o cualquier cosa en `Anonimizador/originales/`.
- Leer cualquier archivo dentro de una carpeta `privado/` de `Anonimizador/casos/`.
- Ejecutar `anonimizador restaurar`.
- Intentar deducir quién es una persona o una empresa, o rellenar una etiqueta con un nombre.
- Repetir un dato personal que veas sin anonimizar: di solo en qué `documento_NN` está, para que el usuario lo revise.

Para ver casos anteriores: `anonimizador casos --json`.
