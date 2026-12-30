"""Verifica imports reais sem abrir banco ou chamar a IA."""
import argparse
import importlib
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--require-pure-sqlalchemy', action='store_true')
    args = parser.parse_args()
    modules = ('pydantic_core', 'greenlet', 'sqlalchemy', 'alembic', 'fastapi',
               'uvicorn', 'pydantic_settings', 'httpx', 'httpx2', 'pytest',
               'tzdata', 'app.integrations.gemini_client')
    for name in modules:
        try:
            importlib.import_module(name)
        except Exception as exc:
            print(f'FALHA ao importar {name}: {type(exc).__name__}. Verifique o traceback local e a politica de aplicativos.', file=sys.stderr)
            return 1
        print(f'OK: {name}')
    if args.require_pure_sqlalchemy:
        from sqlalchemy.util._has_cy import HAS_CYEXTENSION
        if HAS_CYEXTENSION:
            print('FALHA: SQLAlchemy ainda usa extensoes compiladas.', file=sys.stderr)
            return 1
    print('Imports aprovados. Nenhuma chamada externa ou operacao no banco foi realizada.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
