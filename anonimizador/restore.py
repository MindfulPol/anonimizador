"""Volver a poner los datos reales en la respuesta de Claude/ChatGPT, usando la tabla privada del caso."""
import json, re


def best_surface(surfaces):
    """De todas las formas en que apareció una entidad, la más completa."""
    # preferir "Nombre Apellidos" en minúsculas/acentos a "APELLIDOS, NOMBRE"
    return max(surfaces, key=lambda s: (len(s.split()), ',' not in s, not s.isupper(), len(s))) if surfaces else None


def restore(text, mapping):
    """mapping: {"[PERSONA_7]": ["PEREZ GARCIA, LUCIA", ...]}. Etiquetas desconocidas se dejan tal cual."""
    if not mapping:
        return text
    # las más largas primero; valen los dos formatos: [PERSONA_7] y (DNI TRABAJADOR_1)
    rx = re.compile('|'.join(map(re.escape, sorted(mapping, key=len, reverse=True))))
    return rx.sub(lambda m: best_surface(mapping[m.group()]) or m.group(), text)


def restore_file(text, mapping_path):
    with open(mapping_path, encoding='utf-8') as f:
        return restore(text, json.load(f))
