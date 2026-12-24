# Documentos con datos personales: usa el Anonimizador

Trabajo con documentos que contienen datos personales (nóminas, vidas laborales, registros de jornada, DNI…). **Tú no debes ver nunca los originales.** Para analizarlos, primero los anonimiza en local la herramienta `anonimizador`, y tú trabajas solo con el resultado.

## Reglas

1. **Nunca abras, leas, listes con contenido ni copies** archivos de `~/Anonimizador/originales/` ni de ninguna carpeta que te indique como "originales". Tampoco los nombres de sus archivos importan: no los repitas.
2. **Nunca leas** nada dentro de una carpeta `privado/` de `~/Anonimizador/casos/` (ahí está la tabla para recuperar los nombres reales).
3. **Nunca ejecutes** `anonimizador restaurar`. Recuperar los nombres reales lo hago yo en la aplicación.
4. Para anonimizar, ejecuta solo:
   ```
   anonimizador anonimizar "RUTA_DE_LA_CARPETA_O_ARCHIVOS" --json
   ```
   Tarda unos minutos (más si hay escaneos). Devuelve un JSON con la carpeta `salida` del caso.
5. Lee **solo** los archivos de esa carpeta `salida/`: `caso_completo.txt` (todo junto), `documento_NN.txt` y `REVISAR.txt`.
6. Lee primero `REVISAR.txt` y avísame de los avisos antes de analizar nada.
7. En el texto, los datos personales son etiquetas: `[PERSONA_3]`, `[DNI_1]`, `[EMPRESA_2]`, `[DIRECCION_4]`… La misma etiqueta es la misma persona en todos los documentos del caso. **Usa siempre las etiquetas en tus respuestas**; no intentes adivinar quién es nadie.
8. Si ves en la salida algo que parece un dato personal sin anonimizar (un nombre, un DNI…), **no lo repitas**: dime en qué documento está para que lo revise.

Para ver casos anteriores: `anonimizador casos --json` (solo muestra fechas y rutas, sin datos reales).
