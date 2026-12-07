from indicadores import limpar_modelo, comparar_modelos, consultar_conexao
import sqlite3
import json
from datetime import date

VERSAO = 1

EXTRAS = {
    'placa': [('marca','Marca'), ('potencia','Potência (cv)'), ('tracao','Configuração de tração'),('tipo_diesel','Diesel habitual')],
    'motorista': [('cidade_moradia','Cidade de moradia')],
    'posto': [('telefone_posto','Telefone do posto')],
}

def preparar(con):
    if con.execute('PRAGMA user_version').fetchone()[0]>VERSAO:
        raise ValueError('Esta base requer uma versão mais recente do Nodek Fleet.')
    con.executescript("""CREATE TABLE IF NOT EXISTS notas(
    id INTEGER PRIMARY KEY, data TEXT NOT NULL, placa TEXT NOT NULL, modelo TEXT NOT NULL,
    motorista TEXT NOT NULL, posto TEXT NOT NULL, km INTEGER NOT NULL,
    diesel INTEGER NOT NULL, valor INTEGER NOT NULL, arla INTEGER NOT NULL, valorarla INTEGER NOT NULL,
    observacao TEXT NOT NULL, chave TEXT UNIQUE NOT NULL);
    CREATE INDEX IF NOT EXISTS placa_data ON notas(placa,data,km,id);
    CREATE TABLE IF NOT EXISTS cadastros(
        id INTEGER PRIMARY KEY, tipo TEXT NOT NULL, nome TEXT NOT NULL, chave TEXT NOT NULL,
        detalhe TEXT NOT NULL DEFAULT '', observacao TEXT NOT NULL DEFAULT '', UNIQUE(tipo,chave));""")
    con.execute('BEGIN IMMEDIATE')
    if 'parcial' not in {r['name'] for r in con.execute('PRAGMA table_info(notas)')}:
        con.execute('ALTER TABLE notas ADD COLUMN parcial INTEGER NOT NULL DEFAULT 0')
    colunas_notas = {r['name'] for r in con.execute('PRAGMA table_info(notas)')}
    if 'tipo_diesel' not in colunas_notas:
        con.execute("ALTER TABLE notas ADD COLUMN tipo_diesel TEXT NOT NULL DEFAULT ''")
    if 'itens' not in colunas_notas:
        con.execute("ALTER TABLE notas ADD COLUMN itens TEXT NOT NULL DEFAULT '[]'")
    if 'reinicio' not in colunas_notas:
        con.execute('ALTER TABLE notas ADD COLUMN reinicio INTEGER NOT NULL DEFAULT 0')
    if 'documento' not in colunas_notas:
        con.execute("ALTER TABLE notas ADD COLUMN documento TEXT NOT NULL DEFAULT ''")
    existentes = {r['name'] for r in con.execute('PRAGMA table_info(cadastros)')}
    if 'motorista_id' not in existentes:
        con.execute('ALTER TABLE cadastros ADD COLUMN motorista_id INTEGER REFERENCES cadastros(id)')
    for campos in EXTRAS.values():
        for coluna, _ in campos:
            if coluna not in existentes:
                con.execute(f"ALTER TABLE cadastros ADD COLUMN {coluna} TEXT NOT NULL DEFAULT ''")

    con.execute("""CREATE TABLE IF NOT EXISTS alteracoes(id INTEGER PRIMARY KEY, instante TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        operador TEXT NOT NULL, entidade TEXT NOT NULL, registro INTEGER NOT NULL, acao TEXT NOT NULL,
        motivo TEXT NOT NULL, anterior TEXT NOT NULL)""")
    con.execute("PRAGMA user_version=1")


def validar_recuperacao(path):
    """Executar migração e leitura completa na cópia candidata, antes da substituição."""
    from contextlib import closing
    with closing(sqlite3.connect(path)) as con, con:
        con.row_factory=sqlite3.Row
        con.create_function('modelo_limpo',1,limpar_modelo)
        con.create_collation('MODELO',comparar_modelos)
        base={'notas':set('id data placa modelo motorista posto km diesel valor arla valorarla observacao chave'.split()),
              'cadastros':set('id tipo nome chave detalhe observacao'.split())}
        for tabela,obrigatorias in base.items():
            presentes={r['name'] for r in con.execute(f'PRAGMA table_info({tabela})')}
            if not obrigatorias<=presentes:
                raise ValueError('Estrutura incompatível em '+tabela)
        if con.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view') LIMIT 1").fetchone():
            raise ValueError('Estrutura inesperada no backup.')
        preparar(con)
        exigidos = {'alteracoes': 'instante operador entidade registro acao motivo anterior'.split(),
                    'cadastros': 'nome tipo chave detalhe observacao motorista_id marca potencia tracao tipo_diesel cidade_moradia telefone_posto'.split()}
        for tabela,colunas in exigidos.items():
            con.execute('SELECT '+','.join(colunas)+' FROM '+tabela+' LIMIT 1').fetchone()
        for tabela,chave in [('notas',('chave',)),('cadastros',('tipo','chave'))]:
            indices = con.execute('SELECT name FROM pragma_index_list(?) WHERE "unique"=1 AND partial=0',(tabela,))
            if not any(tuple(c[0] for c in con.execute('SELECT name FROM pragma_index_info(?) ORDER BY seqno',(i[0],)))==chave for i in indices):
                raise ValueError('Falta a restrição de unicidade em '+tabela)
        rows=consultar_conexao(con,{})
        from indicadores import media_diesel, preco_produto, cobertura
        media_diesel(rows)
        preco_produto(rows)
        cobertura(rows)
        for r in rows:
            if not all(isinstance(r[k],str) for k in ('placa','motorista','posto','documento','observacao','tipo_diesel','chave')):
                raise ValueError('Texto da nota inválido.')
            if r['parcial'] not in (0,1) or r['reinicio'] not in (0,1) or r['tipo_diesel'] not in ('','S10','S500'):
                raise ValueError('Classificação da nota inválida.')
            if bool(r['diesel'])!=bool(r['valor']) or bool(r['arla'])!=bool(r['valorarla']):
                raise ValueError('Volume e valor incompatíveis.')
            date.fromisoformat(r['data'])
            if any(type(r[k])!=int or r[k]<0 for k in ('km','diesel','valor','arla','valorarla')):
                raise ValueError('Valor numérico inválido.')
            itens=json.loads(r['itens'])
            if not isinstance(itens,list) or any(not isinstance(i,dict) or
                    not {'nome','unidade','quantidade','valor'}<=i.keys() or
                    any(not isinstance(i[k],str) for k in ('nome','unidade')) or
                    any(i[k] is not None and (type(i[k])!=int or i[k]<0) for k in ('quantidade','valor')) for i in itens):
                raise ValueError('Itens incompatíveis.')
        if con.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Vínculo de cadastro incompatível.')
