"""Volver a poner los datos reales en la respuesta de Claude/ChatGPT, usando la tabla privada del caso."""
import json, re

_TAG = re.compile(r'\[([A-Z_]+_\d+)\]')


def best_surface(surfaces):
    """De todas las formas en que apareció una entidad, la más completa."""
    # preferir "Nombre Apellidos" en minúsculas/acentos a "APELLIDOS, NOMBRE"
    return max(surfaces, key=lambda s: (len(s.split()), ',' not in s, not s.isupper(), len(s))) if surfaces else None


def restore(text, mapping):
    """mapping: {"[PERSONA_7]": ["PEREZ GARCIA, LUCIA", ...]}. Etiquetas desconocidas se dejan tal cual."""
    def sub(m):
        tag = f'[{m.group(1)}]'
        real = best_surface(mapping.get(tag, []))
        return real if real else tag
    return _TAG.sub(sub, text)


def restore_file(text, mapping_path):
    with open(mapping_path, encoding='utf-8') as f:
        return restore(text, json.load(f))
