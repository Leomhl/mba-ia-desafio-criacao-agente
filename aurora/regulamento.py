"""Regulamento interno dividido em capítulos, para consulta de um capítulo por vez."""

import re

from aurora.banco import DADOS

_TEXTO = (DADOS / "regulamento.md").read_text(encoding="utf-8")

CAPITULOS = re.split(r"^## ", _TEXTO, flags=re.MULTILINE)[1:]

INDICE = "\n".join(f"{n}. {capitulo.splitlines()[0]}" for n, capitulo in enumerate(CAPITULOS, start=1))
