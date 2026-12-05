"""Gera a distribuição Windows usando somente os arquivos públicos enumerados."""
import hashlib
from pathlib import Path
import sys
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ARQUIVOS = """00_INSTALAR_E_ABRIR.cmd Abrir_Demonstracao.cmd Abrir_FrotaGestor.cmd
Somente_Instalar.cmd Instalar_e_Abrir.ps1 COMECE_AQUI.txt README.md app.py cofre.py contas.py
esquema.py github_sync.py indicadores.py relatorios.py estilo.css requirements-backup.txt
test_contas.py test_github_sync.py test_revisao.py""".split()


def empacotar(destino):
    origem = Path(__file__).resolve().parent
    destino.mkdir(parents=True, exist_ok=True)
    arquivo = destino/'FrotaGestor_1.2.0_Windows.zip'
    with ZipFile(arquivo,'w') as pacote:
        for nome in sorted(ARQUIVOS):
            info = ZipInfo(nome)
            info.compress_type = ZIP_DEFLATED
            pacote.writestr(info,(origem/nome).read_bytes())
    with ZipFile(arquivo) as pacote:
        if pacote.testzip() is not None:
            raise RuntimeError('Falha ao conferir o pacote')
    digest = hashlib.sha256(arquivo.read_bytes()).hexdigest()
    arquivo.with_suffix('.sha256').write_text(digest+'  '+arquivo.name+'\n', encoding='ascii')
    print(digest)


if __name__ == '__main__':
    empacotar(Path(sys.argv[1]))
