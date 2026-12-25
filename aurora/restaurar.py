"""Uso: uv run python -m aurora.restaurar"""

from aurora import banco

if __name__ == "__main__":
    banco.restaurar()
    print("Dados iniciais restaurados e sessões apagadas.")
