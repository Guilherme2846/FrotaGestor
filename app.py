import csv
import html
import io
import os
import re
import secrets
import socket
import errno
import sqlite3
import sys
import tempfile
import webbrowser
from contas import Contas
from contextvars import ContextVar
from contextlib import contextmanager
from datetime import date
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

ROOT = Path(__file__).resolve().parent
DB = ROOT / "dados" / "abastecimentos.sqlite"
base_ativa = ContextVar('base_ativa', default=None)
usuario_ativo = ContextVar('usuario_ativo', default=None)
PORT = 8011
@contextmanager
def banco():
    arquivo = base_ativa.get() or DB
    arquivo.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(arquivo)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()

def iniciar():
    with banco() as con:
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

def esc(v):
    return html.escape(str(v),quote=True)

def fmt(v,casas=2):
    return '—' if v is None else f'{v:,.{casas}f}'.translate(str.maketrans(',.','.,'))

def numero(s, casas):
    s=s.strip() or '0'
    if not re.fullmatch(r'(?:\d+|\d{1,3}(?:\.\d{3})+)(?:,\d+)?',s):
        raise ValueError('Use vírgula para os decimais e ponto apenas para milhares.')
    n=Decimal(s.replace('.','').replace(',','.')) * 10**casas
    if n != n.to_integral_value() or n>10**13:
        raise ValueError(f'Confira a quantidade de casas decimais (máximo {casas}) e o valor informado.')
    return int(n)

def placa(s):
    p=re.sub(r'[-\s]','',s).upper()
    if not re.fullmatch(r'[A-Z]{3}\d[A-Z0-9]\d{2}',p):
        raise ValueError('Confira os sete caracteres da placa.')
    return p

def versao_nota(nota):
    import hashlib
    return hashlib.sha256(repr(tuple(nota)).encode()).hexdigest()

def campos_nota(nota):
    dados = dict(nota)
    dados['versao'] = versao_nota(nota)
    for campo, casas in [('km',2), ('diesel',3), ('valor',2), ('arla',3), ('valorarla',2)]:
        dados[campo] = fmt(Decimal(nota[campo]).scaleb(-casas), casas)
    return dados

class ErroCampo(ValueError):
    def __init__(self, campo, mensagem):
        super().__init__(mensagem)
        self.campo = campo

def valor_nota(f, chave, titulo, casas):
    try:
        return numero(f.get(chave,''), casas)
    except ValueError as e:
        raise ErroCampo(chave, titulo + ': ' + str(e)) from e

def gravar(f, nota_id=None):
    try:
        p = placa(f.get('placa',''))
    except ValueError as e:
        raise ErroCampo('placa', str(e)) from e
    try:
        d = date.fromisoformat(f.get('data','')).isoformat()
    except ValueError as e:
        raise ErroCampo('data','Informe uma data válida para o abastecimento.') from e
    if not f.get('km','').strip():
        raise ErroCampo('km','Informe o hodômetro da nota.')
    km = valor_nota(f,'km','Hodômetro',2)
    diesel = valor_nota(f,'diesel','Litros de diesel',3)
    valor = valor_nota(f,'valor','Valor do diesel',2)
    arla = valor_nota(f,'arla','Litros de ARLA',3)
    va = valor_nota(f,'valorarla','Valor do ARLA',2)
    if not any((diesel, valor, arla, va)):
        raise ErroCampo('diesel','Informe uma compra de diesel, ARLA ou ambos.')
    for produto, litros, total, k_litros, k_total in [('diesel',diesel,valor,'diesel','valor'),('ARLA',arla,va,'arla','valorarla')]:
        if litros and not total:
            raise ErroCampo(k_total, f'Informe o valor total pago pelo {produto}.')
        if total and not litros:
            raise ErroCampo(k_litros, f'Informe quantos litros de {produto} foram comprados.')
    with banco() as con:
        con.execute('BEGIN IMMEDIATE')
        if nota_id is not None:
            nota = con.execute('SELECT * FROM notas WHERE id=?', (nota_id,)).fetchone()
            if nota is None:
                raise ValueError('Abastecimento não encontrado.')
            if versao_nota(nota) != f.get('versao'):
                raise ValueError('A nota mudou desde que foi aberta. Volte ao histórico e abra a edição novamente.')
        elif con.execute('SELECT 1 FROM notas WHERE chave=?',(f['chave'],)).fetchone():
            return
        reinicio = int(bool(f.get('reinicio')))
        referencia = (p, nota_id or -1)
        ordem_nova = nota_id or con.execute('SELECT COALESCE(MAX(id),0)+1 FROM notas').fetchone()[0]
        tem_reinicio = reinicio or con.execute('SELECT 1 FROM notas WHERE placa=? AND data=? AND id<>? AND reinicio=1', (p,d,nota_id or -1)).fetchone()
        chave_dia = ordem_nova if tem_reinicio else km
        for op, ordem, nome in [('<','DESC','anterior'), ('>','ASC','seguinte')]:
            vizinha = con.execute(f"""WITH dias AS (
                SELECT *, MAX(reinicio) OVER(PARTITION BY data) AS troca FROM notas WHERE placa=? AND id<>?
            ), ordenadas AS (
                SELECT *, CASE WHEN troca OR (data=? AND ?) THEN id ELSE km END AS pos FROM dias
            ) SELECT data,km,reinicio FROM ordenadas WHERE (data,pos,id){op}(?,?,?)
                ORDER BY data {ordem}, pos {ordem}, id {ordem} LIMIT 1""",
                (*referencia,d,int(bool(tem_reinicio)),d,chave_dia,ordem_nova)).fetchone()
            if vizinha:
                conflito = (op=='<' and km<vizinha['km'] and not reinicio) or (
                    op=='>' and km>vizinha['km'] and not vizinha['reinicio'])
                if conflito:
                    raise ErroCampo("km", f"Hodômetro incompatível com a nota {nome} de {vizinha['data']}: {fmt(vizinha['km']/100)} km. Confira a placa, a data e a leitura.")
        placas_afetadas = {p, nota['placa']} if nota_id is not None else {p}
        def medias_excepcionais():
            return {r['id']: (r['distancia'],r['litros_intervalo'])
                    for veiculo in placas_afetadas for r in consultar_conexao(con, {'placa':veiculo})
                    if r['distancia'] and r['distancia']*10 > 12*r['litros_intervalo']}
        verificar_media = not f.get('confirmar_leitura')
        anteriores = medias_excepcionais() if verificar_media else {}
        duplicada = con.execute("""SELECT id FROM notas WHERE placa=? AND id<>? AND data=? AND km=?
            AND diesel=? AND valor=? AND arla=? AND valorarla=? LIMIT 1""", (*referencia,d,km,diesel,valor,arla,va)).fetchone()
        if duplicada and not f.get('confirmar_duplicada'):
            raise ValueError(f"Possível duplicidade com a nota #{duplicada['id']}. Confira antes de confirmar um lançamento distinto.")
        valores = {}
        modelo = f['modelo'].strip()
        for tipo in TIPOS:
            nome = p if tipo == 'placa' else ' '.join(f[tipo].split())
            existente = con.execute('SELECT nome,detalhe FROM cadastros WHERE tipo=? AND chave=?',
                                     (tipo,nome.casefold())).fetchone()
            if existente:
                nome = existente['nome']
                if tipo == 'placa' and not modelo:
                    modelo = existente['detalhe']
            elif f.get('salvar_'+tipo):
                if not nome:
                    raise ValueError('Preencha o campo antes de marcar a opção de cadastro.')
                con.execute('INSERT INTO cadastros(tipo,nome,chave,detalhe) VALUES (?,?,?,?)',
                            (tipo,nome,nome.casefold(),modelo if tipo=='placa' else ''))
            valores[tipo] = nome
        valores_nota = (d,p,modelo,valores['motorista'],valores['posto'],km,diesel,valor,arla,va,
                        f['observacao'].strip(),int(bool(diesel and f.get('parcial'))),reinicio,f.get('documento','').strip())
        if nota_id is None:
            con.execute("""INSERT INTO notas(data,placa,modelo,motorista,posto,km,diesel,valor,arla,valorarla,observacao,parcial,reinicio,documento,chave)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (*valores_nota, f['chave']))
        else:
            con.execute("""UPDATE notas SET data=?,placa=?,modelo=?,motorista=?,posto=?,km=?,diesel=?,
                valor=?,arla=?,valorarla=?,observacao=?,parcial=?,reinicio=?,documento=? WHERE id=?""", (*valores_nota, nota_id))


        if verificar_media:
            for ident, intervalo in medias_excepcionais().items():
                if anteriores.get(ident) != intervalo:
                    distancia, litros = intervalo
                    raise ValueError(f'Confira a leitura: o intervalo da nota #{ident} sugere {fmt(distancia*10/litros,2)} km/L. Revise km e litros antes de confirmar.')

def consultar(f, por_placa=False):
    with banco() as con:
        return consultar_conexao(con, f, por_placa)

def consultar_conexao(con, f, por_placa=False):
    ordem = "placa, data, km, id" if por_placa else "data DESC, km DESC, id DESC"
    where=[]; args=[]
    for key,col in [(k,k) for k in ('placa','modelo','motorista','posto')]:
        if f.get(key):
            where.append(col+' = ? COLLATE NOCASE'); args.append(f[key])
    for key,op in [('de','>='),('ate','<=')]:
        if f.get(key):
            where.append('data '+op+' ?'); args.append(date.fromisoformat(f[key]).isoformat())
    if f.get('de') and f.get('ate') and f['de']>f['ate']: raise ValueError('Confira a ordem das datas.')
    restringir_placa = 'WHERE placa=?' if f.get('placa') else ''
    if restringir_placa:
        args.insert(0,f['placa'].upper())
    return con.execute(f"""WITH dias AS (
          SELECT *, MAX(reinicio) OVER(PARTITION BY placa,data) AS tem_reinicio FROM notas {restringir_placa}
        ), ordenadas AS (
          SELECT *, CASE WHEN tem_reinicio THEN id ELSE km END AS ordem_dia FROM dias
        ), series AS (
          SELECT *, SUM(reinicio) OVER (PARTITION BY placa ORDER BY data,ordem_dia,id ROWS UNBOUNDED PRECEDING) AS serie
          FROM ordenadas
        ), verificadas AS (
          SELECT *, MAX(km) OVER (PARTITION BY placa,serie ORDER BY data,ordem_dia,id ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS maior_anterior FROM series
        ), segmentos AS (
          SELECT *, SUM(CASE WHEN km<maior_anterior THEN 1 ELSE 0 END) OVER (
            PARTITION BY placa,serie ORDER BY data,ordem_dia,id ROWS UNBOUNDED PRECEDING) AS falhas FROM verificadas
        ), acumulados AS (
          SELECT id, placa, data, ordem_dia, km, diesel, parcial, serie, falhas, SUM(diesel) OVER ordem AS total,
            SUM(valor) OVER ordem AS custo, SUM(valorarla) OVER ordem AS custo_arla FROM segmentos WHERE (maior_anterior IS NULL OR km>=maior_anterior)
          WINDOW ordem AS (PARTITION BY placa,serie,falhas ORDER BY data,ordem_dia,id ROWS UNBOUNDED PRECEDING)
        ), leituras AS (
          SELECT id, serie, falhas, custo_arla-LAG(custo_arla) OVER ordem AS arla_intervalo, custo-LAG(custo) OVER ordem AS custo_intervalo, km-LAG(km) OVER ordem AS delta, total-LAG(total) OVER ordem AS litros_intervalo
          FROM acumulados WHERE diesel>0 AND parcial=0 WINDOW ordem AS (PARTITION BY placa,serie,falhas ORDER BY data,ordem_dia,id)
        ), anteriores AS (
          SELECT id, LAG(delta*10.0/litros_intervalo) OVER (PARTITION BY n.placa,serie,falhas ORDER BY n.data,n.km,id) AS media_anterior
          FROM leituras JOIN notas n USING(id) WHERE delta>0
        ) SELECT notas.*, CASE WHEN delta>0 THEN delta END AS distancia, litros_intervalo, custo_intervalo, arla_intervalo, media_anterior
          FROM notas LEFT JOIN leituras USING(id) LEFT JOIN anteriores USING(id) """
        + (' WHERE '+' AND '.join(where) if where else '')+' ORDER BY '+ordem,args).fetchall()

def opcoes(col):
    with banco() as con:
        return [r[0] for r in con.execute(f"SELECT DISTINCT {col} FROM notas WHERE {col}<>'' ORDER BY 1")]
TIPOS = {'placa':('Veículos','Placa','Modelo'), 'motorista':('Motoristas','Nome do motorista','Telefone'),
         'posto':('Postos','Nome do posto','Cidade / UF')}

def registros(tipo):
    with banco() as con:
        return con.execute('SELECT * FROM cadastros WHERE tipo=? ORDER BY chave',(tipo,)).fetchall()

EXTRAS = {
    'placa': [('marca','Marca'), ('potencia','Potência (cv)'), ('tracao','Configuração de tração')],
    'motorista': [('cidade_moradia','Cidade de moradia')],
    'posto': [('telefone_posto','Telefone do posto')],
}
TRACOES = ('4x2','4x4','6x2','6x4','6x6','8x2','8x4','8x6','8x8')

def lista(col):
    if col == 'placa':
        with banco() as con:
            veiculos = con.execute("""SELECT v.nome, v.detalhe AS modelo, COALESCE(m.nome,'') AS habitual
                FROM cadastros v LEFT JOIN cadastros m ON m.id=v.motorista_id AND m.tipo='motorista'
                WHERE v.tipo='placa' ORDER BY v.chave""")
            return ''.join(f'<option value="{esc(r["nome"][:3])}-{esc(r["nome"][3:])}" data-modelo="{esc(r["modelo"])}" data-motorista="{esc(r["habitual"])}"></option>' for r in veiculos)
    nomes = (r['nome'] for r in registros(col)) if col in TIPOS else opcoes(col)
    return ''.join(f'<option value="{esc(v)}"></option>' for v in nomes)

def salvar_cadastro(tipo, f):
    nome = placa(f['nome']) if tipo=='placa' else ' '.join(f['nome'].split())
    if not nome:
        raise ValueError('Informe '+TIPOS[tipo][1].lower()+'.')
    dados = dict(nome=nome,chave=nome.casefold(),detalhe=f.get('detalhe','').strip(),observacao=f.get('observacao','').strip())
    for coluna, _ in EXTRAS[tipo]:
        if coluna in f:
            dados[coluna] = f[coluna].strip()
    if dados.get('potencia') and not re.fullmatch(r'[1-9][0-9]{0,4}',dados['potencia']):
        raise ValueError('Informe a potência em cv como número inteiro positivo.')
    with banco() as con:
        try:
            if tipo == 'placa' and 'motorista_id' in f:
                motorista_id = f['motorista_id'] or None
                if motorista_id and not con.execute("SELECT 1 FROM cadastros WHERE tipo='motorista' AND id=?", (motorista_id,)).fetchone():
                    raise ValueError('Selecione um motorista cadastrado.')
                dados['motorista_id'] = motorista_id
            if f.get('id'):
                atribuicoes = ','.join(k+'=?' for k in dados)
                cur=con.execute(f'UPDATE cadastros SET {atribuicoes} WHERE tipo=? AND id=?',
                                (*dados.values(),tipo,f['id']))
                if not cur.rowcount: raise ValueError('Cadastro não encontrado.')
            else:
                dados['tipo']=tipo
                con.execute(f"INSERT INTO cadastros({','.join(dados)}) VALUES({','.join('?' for _ in dados)})",tuple(dados.values()))
        except sqlite3.IntegrityError:
            raise ValueError('Já existe um cadastro com essa identificação.')

def tela_cadastros(tipo, f, erro=''):
    titulo,ident,detalhe=TIPOS[tipo]
    tabs=''.join(f'<a class="aba" aria-current="{("page" if k==tipo else "false")}" href="/cadastros/{k}">{v[0]}</a>' for k,v in TIPOS.items())
    rows=registros(tipo)
    if f.get('id') and 'nome' not in f:
        f=next((dict(r) for r in rows if str(r['id'])==f['id']),{})
    url='/cadastros/'+tipo
    bloco=f'<h1>Cadastros</h1><nav class="abas">{tabs}</nav><h2>{titulo}</h2>'
    bloco+=f'<form class="nota" action="{url}" method="post"><h3>{"Editar cadastro" if f.get("id") else "Novo cadastro"}</h3>'
    if erro: bloco+=f'<p role="alert">{esc(erro)}</p>'
    bloco+=f'<input type="hidden" name="token" value="{usuario_ativo.get()["csrf"]}"><input type="hidden" name="id" value="{esc(f.get("id",""))}"><div class="grade">'
    campos=[('nome',ident),('detalhe',detalhe),*EXTRAS[tipo],('observacao','Observação')]
    atributos={'nome':'required','potencia':'type="number" min="1" max="99999" step="1"',
               'tracao':'list="tracoes" placeholder="Ex.: 6x2"','telefone_posto':'type="tel"'}
    for k,label in campos:
        if tipo == 'placa' and k == 'nome':
            atributos[k] = 'required data-placa placeholder="ABC-1234"'
        bloco+=f'<label>{label}<input name="{k}" value="{esc(f.get(k,""))}" {atributos.get(k,"")}></label>'
    if tipo=='placa':
        bloco+='<datalist id="tracoes">'+''.join(f'<option value="{v}"></option>' for v in TRACOES)+'</datalist>'
        motoristas = {r['id']:r['nome'] for r in registros('motorista')}
        bloco+='<label>Motorista habitual<select name="motorista_id"><option value="">Sem motorista habitual</option>'
        for codigo,nome in motoristas.items():
            selecionado = ' selected' if str(codigo)==str(f.get('motorista_id')) else ''
            bloco+=f'<option value="{codigo}"{selecionado}>{esc(nome)}</option>'
        bloco+='</select></label>'
    bloco+='</div><button>Salvar cadastro</button>'
    if f.get('id'): bloco+=f' <a href="{url}">Cancelar edição</a>'
    bloco+='</form><h3>Registros ('+str(len(rows))+')</h3>'
    if rows:
        if tipo == 'placa':
            campos.append(('habitual','Motorista habitual'))
            rows=[dict(r,habitual=motoristas.get(r['motorista_id'],'')) for r in rows]
        bloco+='<div class="tabela"><table><tr>'+''.join(f'<th>{label}</th>' for _,label in campos)+'<th></th></tr>'
        for r in rows:
            bloco+='<tr>'+''.join('<td>'+esc(r[k] or '—')+'</td>' for k,_ in campos)+f'<td><a href="{url}?id={r["id"]}">Editar</a></td></tr>'
        bloco+='</table></div>'
    else: bloco+='<article>Nenhum cadastro ainda.</article>'
    return pagina(titulo,bloco)
MASCARA_PLACA = """<script>
for (const campo of document.querySelectorAll('input[data-placa]')) {
    function formatar() {
        const original = campo.value;
        const letrasNumeros = texto => texto.replace(/[^a-z0-9]/gi, '').toUpperCase();
        const codigo = letrasNumeros(original).slice(0, 7);
        const formatada = codigo.length > 3 ? codigo.slice(0, 3) + '-' + codigo.slice(3) : codigo;
        if (original === formatada) return;
        const antes = letrasNumeros(original.slice(0, campo.selectionStart)).length;
        campo.value = formatada;
        const cursor = Math.min(formatada.length, antes + (antes > 3 ? 1 : 0));
        campo.setSelectionRange(cursor, cursor);
    }
    campo.addEventListener('beforeinput', evento => {
        if (evento.inputType === 'deleteContentForward' && campo.selectionStart === 3 &&
            campo.selectionEnd === 3 && campo.value[3] === '-') campo.setSelectionRange(4, 4);
    });
    campo.addEventListener('input', formatar);
    formatar();
}
</script>"""

def pagina(titulo,body):
    if DB.name == "demonstracao.sqlite":
        body = '<p class="ambiente"><strong>Demonstração</strong> · Dados fictícios</p>' + body
    if 'data-placa' in body:
        body += MASCARA_PLACA
    return f'''<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{titulo} · FrotaGestor</title><link rel="stylesheet" href="/estilo.css"><header><div><a href="/"><b>FrotaGestor</b></a><nav class="menu"><a href="/">Abastecimentos</a><a href="/relatorios">Relatórios</a><a href="/cadastros">Cadastros</a><a href="/backup">Baixar backup</a><form method="post" action="/sair"><input type="hidden" name="token" value="{usuario_ativo.get()["csrf"]}"><button>Sair · {esc(usuario_ativo.get()["email"])}</button></form></nav></div></header><main>{body}</main></html>'''
def destino_relatorio(consulta):
    filtros = {k:v[-1] for k,v in parse_qs(consulta).items()
               if k in ('de','ate','placa','modelo','posto','motorista','indicador')}
    return '/relatorios?'+urlencode(filtros) if filtros else '/'

def formulario(f=None,erro='',nota_id=None):
    titulo = 'Editar abastecimento' if nota_id is not None else 'Novo abastecimento'
    acao = f'/editar/{nota_id}' if nota_id is not None else '/salvar'
    botao = 'Salvar alterações' if nota_id is not None else 'Salvar abastecimento'
    f={} if f is None else f
    campo_invalido = getattr(erro,'campo',None)
    def campo(k,t,attr=''):
        mensagem = ''
        if k == campo_invalido:
            attr += ' aria-invalid="true" aria-describedby="erro-campo"'
            mensagem = f'<small id="erro-campo">{esc(erro)}</small>'
        entrada=f'<label>{t}<input id="nota-{k}" name="{k}" value="{esc(f.get(k,date.today().isoformat() if k=="data" else ""))}" {attr}>{mensagem}</label>'
        if k in TIPOS:
            return f'<div>{entrada}<label class="marcar"><input type="checkbox" name="salvar_{k}" {"checked" if f.get("salvar_"+k) else ""}>Salvar no cadastro de {TIPOS[k][0].lower()}</label></div>'
        return entrada
    resumo_erro = ''
    if erro:
        texto = f'<a href="#nota-{campo_invalido}">{esc(erro)}</a>' if campo_invalido else esc(erro)
        resumo_erro = f'<p role="alert" tabindex="-1" autofocus>{texto}</p>'
    erro = str(erro)
    aviso_duplicada = ''
    if erro.startswith('Possível duplicidade') and f.get('confirmar_leitura'):
        aviso_duplicada = '<input type="hidden" name="confirmar_leitura" value="1">'
    if erro.startswith('Possível duplicidade'):
        id_existente = re.search(r'#([0-9]+)',erro)[1]
        aviso_duplicada += f'<a href="/editar/{id_existente}" target="_blank" rel="noopener">Abrir a nota existente</a><label class="marcar"><input type="checkbox" name="confirmar_duplicada">Conferi a nota e confirmo que é outro abastecimento</label>'
    if erro.startswith('Confira a leitura:'):
        if f.get('confirmar_duplicada'):
            aviso_duplicada += '<input type="hidden" name="confirmar_duplicada" value="1">'
        aviso_duplicada += '<label class="marcar"><input type="checkbox" name="confirmar_leitura">Conferi a leitura e os litros na nota</label>'
    with banco() as con:
        leituras = con.execute('SELECT placa,km,data FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY placa ORDER BY data DESC,CASE WHEN troca THEN id ELSE km END DESC,id DESC) AS pos FROM (SELECT *,MAX(reinicio) OVER (PARTITION BY placa,data) AS troca FROM notas)) WHERE pos=1')
        dados_km = ''.join(f'<option value="{esc(r["placa"])}" data-leitura="{fmt(r["km"]/100)} km em {date.fromisoformat(r["data"]):%d/%m/%Y}"></option>' for r in leituras)
    retorno = f.get('consulta_relatorio','')
    return pagina(titulo,f'''<a href="{esc(destino_relatorio(retorno))}">← Voltar ao relatório</a><h1>{titulo}</h1>
    <form method="post" action="{acao}" class="nota"><input type="hidden" name="token" value="{usuario_ativo.get()["csrf"]}"><input type="hidden" name="chave" value="{esc(f.get('chave',secrets.token_hex(16)))}">
    <input type="hidden" name="consulta_relatorio" value="{esc(retorno)}"><input type="hidden" name="versao" value="{esc(f.get('versao',''))}">
    {resumo_erro}<p>Enter avança nos campos. Sem ARLA, pressione Enter em ARLA (L) vazio para salvar. Com ARLA, salve com Enter no valor total do ARLA.</p><h2>Veículo e nota</h2><div class="grade">'''
    +campo('data','Data','type=date required')+campo('placa','Placa','list=placas required data-placa placeholder="ABC-1234"')+campo('km','Hodômetro (km)','required inputmode=decimal')
    +campo('modelo','Modelo','list=modelos')+campo('motorista','Motorista','list=motoristas')+campo('posto','Posto','list=postos')+'</div>'
    +''.join(f'<datalist id="{k}s">{lista(k)}</datalist>' for k in ['placa','modelo','motorista','posto'])
    +f'<datalist id="historico-km">{dados_km}</datalist><p id="ultimo-km" aria-live="polite"></p>'
    +campo('documento','Número da nota ou referência (opcional)')
    +f'{aviso_duplicada}<label class="marcar"><input type="checkbox" name="reinicio" {"checked" if f.get("reinicio") else ""}>Reiniciar referência de consumo (nota ausente ou troca de hodômetro)</label>'
    +f'<input type="hidden" name="motorista_manual" value="{int(f.get("motorista_manual")=="1")}">'
    +r'''<script>
    const formNota = document.querySelector('form.nota');
    const ordemNota = ['data','placa','km','modelo','motorista','posto','documento','diesel','valor','arla','valorarla'];
    let selecaoLista = null;
    let confirmarLista = null;
    function avancarNota(campo) {
        if (!campo.reportValidity()) return;
        const proximos = ordemNota.slice(ordemNota.indexOf(campo.name) + 1);
        const proximo = proximos.find(nome => {
            if (nome === 'documento') return false;
            if (['modelo','motorista'].includes(nome) && formNota.elements[nome].value.trim()) return false;
            if (nome === 'valorarla' && !formNota.elements.arla.value.trim() && !formNota.elements.valorarla.value.trim()) return false;
            return true;
        });
        if (!proximo) {
            formNota.requestSubmit();
            return;
        }
        const destino = formNota.elements[proximo];
        destino.focus();
        if (destino.type === 'text') destino.select();
    }
    formNota.addEventListener('focusout', () => { selecaoLista = null; confirmarLista = null; });
    formNota.addEventListener('keydown', evento => {
        const campo = evento.target;
        if (!ordemNota.includes(campo.name) || evento.isComposing || evento.keyCode === 229) return;
        if (campo.list && ['ArrowUp','ArrowDown'].includes(evento.key)) selecaoLista = campo;
        if (evento.key === 'Escape') selecaoLista = null;
        if (evento.key !== 'Enter' || evento.altKey || evento.ctrlKey || evento.metaKey || evento.shiftKey) return;
        if (evento.repeat) { evento.preventDefault(); return; }
        if (selecaoLista === campo) {
            confirmarLista = campo;
            return;
        }
        evento.preventDefault();
        avancarNota(campo);
    });
    formNota.addEventListener('submit', evento => {
        if (confirmarLista) evento.preventDefault();
    });
    formNota.addEventListener('keyup', evento => {
        if (evento.key === 'Enter' && confirmarLista === evento.target) {
            confirmarLista = null;
            selecaoLista = null;
            avancarNota(evento.target);
        }
    });
    const placaNota = formNota.elements.placa;
    const motoristaNota = formNota.elements.motorista;
    const veiculos = new Map(Array.from(placaNota.list.options, o => [o.value.replace('-', ''), o.dataset]));
    const leituras = new Map(Array.from(document.querySelector('#historico-km').options, o => [o.value, o.dataset.leitura]));
    function atualizarLeitura() {
        const leitura = leituras.get(placaNota.value.toUpperCase().replace(/[-\s]/g, ''));
        document.querySelector('#ultimo-km').textContent = leitura ? 'Última leitura registrada: ' + leitura : '';
    }
    placaNota.addEventListener('input', atualizarLeitura);
    atualizarLeitura();
    formNota.addEventListener('input', atualizarPreco);
    function atualizarPreco() {
        const ler = campo => Number(campo.value.replaceAll('.', '').replace(',', '.'));
        const preco = ler(formNota.elements.valor) / ler(formNota.elements.diesel);
        document.querySelector('#preco-nota').textContent = Number.isFinite(preco) && preco>0 ? 'Diesel: ' + preco.toLocaleString('pt-BR', {minimumFractionDigits:2,maximumFractionDigits:3}) + ' R$/L' : '';
    }
    document.addEventListener('DOMContentLoaded', atualizarPreco);
    const manual = formNota.elements.motorista_manual;
    motoristaNota.addEventListener('input', () => { manual.value = '1'; });
    placaNota.addEventListener('input', () => {
        const chave = placaNota.value.toUpperCase().replace(/[-\s]/g, '');
        const veiculo = veiculos.get(chave);
        formNota.elements.modelo.value = veiculo?.modelo || '';
        if (manual.value !== '1') motoristaNota.value = veiculo?.motorista || '';
    });
    </script>'''
    +'<h2>Produtos da nota</h2><div class="grade produtos">'+''.join(campo(k,t,'inputmode=decimal') for k,t in [('diesel','Diesel (L)'),('valor','Total diesel (R$)'),('arla','ARLA (L)'),('valorarla','Total ARLA (R$)')])+f'</div><p id="preco-nota" aria-live="polite"></p><label class="marcar"><input type="checkbox" name="parcial" {"checked" if f.get("parcial") else ""}>Tanque de diesel parcial (não completei)</label><label>Observação<textarea name="observacao">'+esc(f.get('observacao',''))+f'</textarea></label><button>{botao}</button></form>')

COLUNAS=['Data','Placa','Modelo','Motorista','Posto','Hodômetro (km)','Distância (km)','Diesel (L)','Diesel (R$)','Diesel (R$/L)','Média (km/L)','ARLA (L)','ARLA (R$)','Observação','Tanque de diesel']
def linha(r):
    km=r['distancia']
    return [date.fromisoformat(r['data']).strftime('%d/%m/%Y'),r['placa'],r['modelo'],r['motorista'],r['posto'],fmt(r['km']/100),fmt(km/100 if km else None),fmt(r['diesel']/1000,3),fmt(r['valor']/100),fmt(r['valor']*10/r['diesel'] if r['diesel'] else None,3),fmt(km*10/r['litros_intervalo'] if km else None,3),fmt(r['arla']/1000,3),fmt(r['valorarla']/100),r['observacao'],('Parcial' if r['parcial'] else 'Completo') if r['diesel'] else '-']
def media_diesel(rows):
    validos=[r for r in rows if r['distancia']]
    litros=sum(r['litros_intervalo'] for r in validos)
    return sum(r['distancia'] for r in validos)*10/litros if litros else None

def relatorio(f,rows, salvo=False):
    def select(k,t):
        return '<label>'+t+'<select name="'+k+'"><option value="">Todos</option>'+''.join(f'<option {"selected" if f.get(k)==v else ""}>{esc(v)}</option>' for v in opcoes(k))+'</select></label>'
    media = media_diesel(rows)
    itens=[('Gasto no período','R$ '+fmt(sum(r['valor']+r['valorarla'] for r in rows)/100)),('Diesel abastecido',fmt(sum(r['diesel'] for r in rows)/1000,3)+' L'),('Média de diesel',fmt(media,3)+' km/L' if media else 'Sem referência'),('ARLA abastecido',fmt(sum(r['arla'] for r in rows)/1000,3)+' L')]
    link_painel = '/relatorios?' + esc(urlencode(f))
    view=f'<div class="top"><h1>Abastecimentos</h1><nav><a class="botao" href="{link_painel}">Relatórios e impressão A4</a><a class="botao" href="/novo">+ Novo abastecimento</a></nav></div><form class="filtros">'+''.join(select(k,k.capitalize()) for k in ('placa','modelo','posto','motorista'))
    for k,t in [('de','De'),('ate','Até')]: view+=f'<label>{t}<input type="date" name="{k}" value="{esc(f.get(k,""))}"></label>'
    if salvo:
        view = '<p role="status">Abastecimento salvo.</p>'+view
    view+='<button>Consultar</button><a href="/">Limpar</a></form><div class="cards">'+''.join(f'<section><small>{t}</small><strong>{v}</strong></section>' for t,v in itens)+'</div>'
    view+=f'<div class="top"><h2>Histórico <small>({len(rows)})</small></h2><nav><a href="/csv?{esc(urlencode(f))}">Baixar CSV</a> <button onclick="window.print()">Imprimir</button></nav></div>'
    if not rows: return pagina('Abastecimentos',view+'<article>Nenhum abastecimento encontrado. Cadastre uma nota ou ajuste os filtros.</article>')
    idx=[0,1,3,5,6,7,8,14,10,12]
    view+='<div class="tabela"><table><thead><tr>'+''.join('<th>'+COLUNAS[i]+'</th>' for i in idx)+'<th>Detalhes</th></tr></thead><tbody>'
    for r in rows:
        valores=linha(r)
        view+='<tr>'+''.join('<td>'+esc(valores[i] or '—')+'</td>' for i in idx)+'<td><details><summary>Ver nota</summary>'+''.join(f'<p>{COLUNAS[i]}: {esc(valores[i] or "—")}</p>' for i in [2,4,9,11,13])+f'</details><a href="/editar/{r["id"]}">Editar</a></td></tr>'
    return pagina('Abastecimentos',view+'</tbody></table></div><p class="rodape">A média usa a distância entre dois tanques completos e todo o diesel abastecido nesse intervalo. O período considera a data em que o tanque foi completado. O resumo usa a distância total dividida pelos litros dos intervalos válidos.</p>')
INDICADORES = {'consumo': ('Consumo médio', 'km/L', 3),
               'arla': ('Preço médio do ARLA', 'R$/L', 2),
               'conjunto': ('Custo de diesel + ARLA', 'R$/km', 3),
               'preco': ('Preço médio do diesel', 'R$/L', 2),
               'gasto': ('Gasto com diesel e ARLA', 'R$', 2)}

def preco_produto(notas, produto='diesel'):
    coluna_valor = 'valor' if produto=='diesel' else 'valorarla'
    litros = sum(r[produto] for r in notas)
    return sum(r[coluna_valor] for r in notas)*10/litros if litros else None

def grafico_periodo(rows, inicio, fim, indicador, papel=False):
    titulo, unidade, casas = INDICADORES[indicador]
    mensal = (fim-inicio).days > 62
    grupos = {}
    datas = {r['data'][:7] if mensal else r['data'] for r in rows}
    extensao = (fim-inicio).days
    datas_ordenadas = sorted(date.fromisoformat(x+'-01' if mensal else x) for x in datas)
    menor_espaco = min(((b-a).days for a,b in zip(datas_ordenadas,datas_ordenadas[1:])),default=extensao+1)
    agrupar = len(datas)>8 or (len(datas)>2 and menor_espaco*10 < (datas_ordenadas[-1]-datas_ordenadas[0]).days)
    faixa = extensao//8 + 1 if papel and agrupar else 0
    for r in rows:
        chave = r['data'][:7] if mensal else r['data']
        if faixa:
            dias = (date.fromisoformat(r['data'])-inicio).days
            chave = date.fromordinal(inicio.toordinal()+dias//faixa*faixa).isoformat()
        grupos.setdefault(chave, []).append(r)
    pontos = []
    for chave, notas in sorted(grupos.items()):
        dia = date.fromisoformat(chave+'-01' if mensal and not faixa else chave)
        if indicador == 'consumo':
            valor = media_diesel(notas)
        elif indicador == 'conjunto':
            valor = cobertura(notas)[3]
        elif indicador == 'arla':
            valor = preco_produto(notas,'arla')
        elif indicador == 'preco':
            valor = preco_produto(notas)
        else:
            valor = sum(r['valor']+r['valorarla'] for r in notas)/100
        if valor is not None:
            pontos.append((dia, valor))
    if not pontos:
        return f'<article><h2>{titulo}</h2><p>Sem dados suficientes para este indicador no período.</p></article>'
    def posicao(d):
        return d.year*12+d.month if mensal and not faixa else d.toordinal()
    primeiro, ultimo = posicao(pontos[0][0]), posicao(pontos[-1][0])
    indices = [posicao(dia) for dia,_ in pontos]
    passo = min((b-a for a,b in zip(indices,indices[1:])),default=1)
    amplitude = ultimo-primeiro
    escala_x = max(660/max(1,amplitude), 60/passo) if len(indices)>1 else 660/max(1,amplitude)
    largura_svg = int(140 + max(660, escala_x*amplitude))
    posicoes = [433 if primeiro==ultimo else 102+(i-primeiro)*escala_x for i in indices]
    teto = max(v for _,v in pontos) or 1
    escala = f'faixa de {faixa} dias (data inicial)' if faixa else ('mês' if mensal else 'dia')
    partes = [f'<article><h2>{titulo} ({unidade})</h2><p>Valores por {escala} com registros para este indicador.</p>',
              f'<div style="overflow-x:auto"><svg viewBox="0 0 {largura_svg} 220" style="display:block;width:100%;min-width:{largura_svg}px;height:auto" role="img" aria-label="{titulo} por período">']
    if indicador == 'gasto':
        partes.insert(1, '<p><span style="color:#933b16;font-weight:bold">━●━</span> Evolução do gasto entre as datas com compras</p>')
    for fracao in (0, 0.5, 1):
        y = 173 - fracao*143
        partes.append(f'<path d="M 96 {y} H {largura_svg-30}" stroke="#d6dfdc"/><text x="88" y="{y+5}" text-anchor="end" fill="#314c48" font-size="13">{fmt(teto*fracao,casas)}</text>')
    coordenadas = []
    barras = []
    marcas = []
    tabela = []
    largura = min(32, max(2, escala_x*0.65))
    for (dia, valor), x in zip(pontos, posicoes):
        y = 173-143*valor/teto
        data_txt = dia.strftime('%m/%Y' if mensal and not faixa else '%d/%m/%Y')
        descricao = f'<title>{data_txt} · {fmt(valor,casas)} {unidade}</title>'
        if indicador == 'gasto':
            barras.append(f'<rect x="{x-largura/2:.2f}" y="{y:.2f}" width="{largura:.2f}" height="{173-y:.2f}" fill="#19786a">{descricao}</rect>')
        coordenadas.append(f'{x:.2f},{y:.2f}')
        cor = '#933b16' if indicador=='gasto' else '#075c50'
        marcas.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="4" fill="{cor}">{descricao}</circle>')
        rotulo = dia.strftime('%m/%Y' if mensal and not faixa else '%d/%m')
        marcas.append(f'<path d="M {x:.2f} 174 v 6" stroke="#718680"/>'
                      f'<text x="{x:.2f}" y="199" text-anchor="middle" font-size="13" fill="#314c48">{rotulo}</text>')
        marcas.append(f'<text x="{x:.2f}" y="{y-9:.2f}" text-anchor="middle" font-size="13" font-weight="bold" fill="#173e3b">{fmt(valor,casas)}</text>')
        tabela.append(f'<tr><td>{data_txt}</td><td>{fmt(valor,casas)}</td></tr>')
    partes.extend(barras)
    if len(coordenadas)>1:
        partes.append(f'<polyline points="{" ".join(coordenadas)}" fill="none" stroke="{cor}" stroke-width="3"/>')
    partes.extend(marcas)
    partes.append('</svg></div>')
    partes.append(f'<details><summary>Ver valores do gráfico</summary><table><thead><tr><th>Data</th><th>{titulo} ({unidade})</th></tr></thead><tbody>')
    return ''.join(partes+tabela)+ '</tbody></table></details></article>'

def cobertura(rows):
    validos = [r for r in rows if r['distancia']]
    km = sum(r['distancia'] for r in validos)/100
    custo = sum(r['custo_intervalo'] for r in validos)/100
    arla = sum(r['arla_intervalo'] for r in validos)/100
    return len(validos), km, custo/km if km else None, (custo+arla)/km if km else None

def conferir_media(r):
    detalhes = [f'Motorista na nota: {esc(r["motorista"] or "não informado")}. Documento: {esc(r["documento"] or "não informado")}.']
    if r['distancia']:
        distancia = r['distancia']
        parciais = r['litros_intervalo']-r['diesel']
        detalhes += [f'Hodômetro de {fmt((r["km"]-distancia)/100)} a {fmt(r["km"]/100)} km.',
                     f'Diesel: {fmt(parciais/1000,3)} L parciais + {fmt(r["diesel"]/1000,3)} L no fechamento.',
                     f'{fmt(distancia/100)} km ÷ {fmt(r["litros_intervalo"]/1000,3)} L = {fmt(media_diesel([r]),3)} km/L.',
                     f'Média anterior: {fmt(r["media_anterior"],3)} km/L.']
    elif r['reinicio']: detalhes.append('Referência reiniciada nesta nota.')
    elif not r['diesel']: detalhes.append('Nota de ARLA.')
    elif r['parcial']: detalhes.append('Tanque parcial. O consumo fecha no próximo tanque completo com referência válida.')
    else: detalhes.append('Sem intervalo válido. Confira a leitura anterior e o histórico da placa.')
    return '<details><summary>Conferir média</summary>'+''.join('<p>'+d+'</p>' for d in detalhes)+'</details>'

def tabela_lancamentos(rows, papel=False, consulta=""):
    itens = ['<table><thead><tr><th>Data</th><th>Placa</th><th>Posto</th><th>Tanque</th><th>Diesel (L)</th><th>ARLA (L)</th><th>Total (R$)</th><th>km/L</th><th>Variação¹</th></tr></thead><tbody>']
    if papel:
        itens[0] = itens[0].replace('<th>Tanque', '<th>Motorista</th><th>Km válidos</th><th>Tanque')
    else:
        itens[0] = itens[0].replace('</tr>', '<th>Conferência</th></tr>')
    for r in rows:
        media = media_diesel([r])
        anterior = r['media_anterior']
        variacao = 100*(media/anterior-1) if media and anterior else None
        diferenca = ('+' if variacao>0 else '')+fmt(variacao,1)+'%' if variacao is not None else '—'
        tanque = ('Parcial' if r['parcial'] else 'Cheio') if r['diesel'] else 'Só ARLA'
        placa = r['placa']
        valores = (date.fromisoformat(r['data']).strftime('%d/%m/%y'), placa[:3]+'-'+placa[3:], r['posto'] or '—', tanque,
                   fmt(r['diesel']/1000,3), fmt(r['arla']/1000,3), fmt((r['valor']+r['valorarla'])/100), fmt(media,3), diferenca)
        if papel:
            valores = (*valores[:3], r['motorista'] or '—', fmt(r['distancia']/100 if r['distancia'] else None), *valores[3:])
        editar = f'/editar/{r["id"]}?'+urlencode({'retorno':consulta})
        extra = '' if papel else '<td>'+conferir_media(r)+f'<a href="{esc(editar)}">Editar esta nota</a></td>' 
        itens.append('<tr>'+''.join(f'<td>{esc(x)}</td>' for x in valores)+extra+'</tr>')
    return ''.join(itens)+'</tbody></table>'

NOTA_VARIACAO = 'Posto e motorista correspondem à nota de fechamento. ¹ Variação em relação à média anterior válida da mesma placa. O traço indica que faltou referência para calcular.'

def documento_a4(rows, filtros, indicador, inicio, fim, gerencial=False):
    css = """
    @page{size:A4 portrait;margin:12mm}*{box-sizing:border-box}
    body{background:#eceeea;margin:0;color:#1b302f;font:10pt Arial,sans-serif}
    main{width:186mm;margin:5mm auto;background:white;padding:8mm}
    nav{text-align:center;padding:12px}button{padding:9px 16px;cursor:pointer}
    header{border-top:3px solid #18564d;padding-top:8px}header small,footer{color:#47625e}
    h1{font:bold 23pt Georgia,serif;margin:5px 0}h2{font-size:12pt;margin:10px 0 4px}
    p{margin:4px 0}.numeros{padding:8px 0;border-block:1px solid #879d98;margin:9px 0;line-height:1.6}
    article div{overflow:visible!important}svg{min-width:0!important;width:100%!important;height:42mm!important}
    details{display:none}table{border-collapse:collapse;width:100%;font-size:8pt;font-variant-numeric:tabular-nums}
    td,th{text-align:right;padding:3px 2px;border-bottom:1px solid #d2dcd8;white-space:nowrap}td:nth-child(-n+4),th:nth-child(-n+4){text-align:left}
    td:nth-child(3),td:nth-child(4){max-width:25mm;white-space:normal;overflow-wrap:anywhere}
    th{color:#18564d}footer{margin-top:8px;font-size:8pt}.filtro{overflow-wrap:anywhere}
    @media print{body{background:white}nav{display:none}main{width:auto;margin:0;padding:0;break-after:page}main:last-child{break-after:auto}}
    """
    veiculos = {}
    for r in rows:
        veiculos.setdefault(r['placa'], []).append(r)
    linhas = sorted(veiculos) if gerencial else rows
    tamanho = 20
    paginas = [linhas[i:i+tamanho] for i in range(0,len(linhas),tamanho)] or [[]]
    saida = [f'<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>Relatório de abastecimentos</title><style>{css}</style><body><nav><button onclick="window.print()">Imprimir ou salvar PDF</button></nav>']
    diesel = sum(r['valor'] for r in rows)
    arla = sum(r['valorarla'] for r in rows)
    filtro = ' · '.join(f'{k.capitalize()} {v}' for k,v in filtros.items() if k in ('placa','modelo','posto','motorista')) or 'Toda a frota'
    for num, notas in enumerate(paginas,1):
        origem = 'FrotaGestor · Demonstração' if DB.name == "demonstracao.sqlite" else 'FrotaGestor'
        titulo = 'Resumo gerencial de abastecimentos' if gerencial else 'Conferência de abastecimentos'
        saida.append(f'<main><header><small>{origem} · Folha {num} de {len(paginas)}</small><h1>{titulo}</h1><p class="filtro">{inicio:%d/%m/%Y} a {fim:%d/%m/%Y} · {esc(filtro)}</p></header>')
        if num==1:
            quantidade, km, por_km, conjunto = cobertura(rows)
            saida.append(f'<div class="numeros"><b>Diesel e ARLA R$ {fmt((diesel+arla)/100)}</b> · Diesel R$ {fmt(diesel/100)} · ARLA R$ {fmt(arla/100)}<br>Média {fmt(media_diesel(rows),3)} km/L · Diesel {fmt(preco_produto(rows))} R$/L · ARLA {fmt(preco_produto(rows,"arla"))} R$/L · {len(rows)} lançamentos<br>{quantidade} intervalos válidos · {fmt(km)} km · Diesel {fmt(por_km,3)} R$/km · Diesel + ARLA {fmt(conjunto,3)} R$/km</div>')
            saida.append(grafico_periodo(rows,inicio,fim,indicador,papel=True))
        if gerencial:
            saida.append('<h2>Fechamento por veículo</h2><table><thead><tr><th>Placa</th><th>Intervalos</th><th>Km válidos</th><th>km/L</th><th>Diesel R$/km</th><th>Diesel + ARLA R$/km</th><th>Diesel + ARLA (R$)</th></tr></thead><tbody>')
            for placa in notas:
                grupo = veiculos[placa]
                n, km, custo, conjunto = cobertura(grupo)
                gasto = sum(r['valor']+r['valorarla'] for r in grupo)/100
                saida.append(f'<tr><td>{esc(placa[:3])}-{esc(placa[3:])}</td><td>{n}</td><td>{fmt(km)}</td><td>{fmt(media_diesel(grupo),3)}</td><td>{fmt(custo,3)}</td><td>{fmt(conjunto,3)}</td><td>{fmt(gasto)}</td></tr>')
            saida.append('</tbody></table><footer>Posto e motorista identificam a nota de fechamento. Consumo e custo por km consideram os intervalos válidos encerrados no período. Compras são somadas pela data da nota.</footer></main>')
            continue
        saida.append('<h2>Abastecimentos do período</h2>')
        saida.append(tabela_lancamentos(notas, papel=True) if notas else '<p>Nenhum lançamento neste período.</p>')
        saida.append(f'<footer>{NOTA_VARIACAO}</footer></main>')
    return ''.join(saida)+'</body></html>'

def painel_mensal(f, mes, papel=False):
    from calendar import monthrange
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}', mes):
        raise ValueError('Mês inválido')
    inicio = date.fromisoformat(mes + '-01')
    ultimo = monthrange(inicio.year, inicio.month)[1]
    filtros = {k: f[k] for k in ('placa', 'modelo', 'posto', 'motorista') if f.get(k)}
    fim = date.fromisoformat(f.get('ate') or inicio.replace(day=ultimo).isoformat())
    inicio = date.fromisoformat(f.get('de') or inicio.isoformat())
    filtros.update(de=inicio.isoformat(), ate=fim.isoformat())
    rows = consultar(filtros, por_placa=not filtros.get("placa"))
    indicador = f.get('indicador', 'consumo')
    if indicador not in INDICADORES:
        indicador = 'consumo'
    if papel:
        return documento_a4(rows, filtros, indicador, inicio, fim, gerencial=papel=="resumo")
    html = ['<div class="top"><h1>Relatório de abastecimentos</h1></div>',
            f'<form class="filtros"><label>De<input type="date" name="de" value="{inicio}" required></label>'
            f'<label>Até<input type="date" name="ate" value="{fim}" required></label>']
    if f.get('salvo'):
        html.insert(0,'<p role="status">Alterações salvas. Relatório recalculado.</p>')
    for k in ('placa', 'modelo', 'posto', 'motorista'):
        html.append(f'<label>{k.capitalize()}<select name="{k}"><option value="">Todos</option>')
        for v in opcoes(k):
            selected = ' selected' if filtros.get(k) == v else ''
            html.append(f'<option{selected}>{esc(v)}</option>')
        html.append('</select></label>')
    html.append('<label>Indicador do gráfico<select name="indicador">')
    for chave, (nome, unidade, _) in INDICADORES.items():
        selected = ' selected' if indicador==chave else ''
        html.append(f'<option value="{chave}"{selected}>{nome} ({unidade})</option>')
    html.append('</select></label><button>Consultar</button><button type="submit" formaction="/relatorios/resumo">Resumo gerencial A4</button><button type="submit" formaction="/relatorios/a4">Conferência A4</button><a href="/relatorios">Mês atual</a></form>')
    if not rows:
        html.append('<article>Nenhum abastecimento neste período para os filtros selecionados.</article>')
        return pagina('Relatório de abastecimentos', ''.join(html))

    diesel = sum(r['valor'] for r in rows)
    arla = sum(r['valorarla'] for r in rows)
    media = media_diesel(rows)
    por_placa = {}
    for r in rows:
        por_placa.setdefault(r['placa'], []).append(r)
    preco = preco_produto(rows)
    preco_arla = preco_produto(rows,'arla')
    cards = [('Preço médio do diesel', fmt(preco)+' R$/L' if preco is not None else 'Sem diesel'), ('Diesel + ARLA', 'R$ '+fmt((diesel+arla)/100)),
             ('Preço médio do ARLA', fmt(preco_arla)+' R$/L' if preco_arla is not None else 'Sem ARLA'), ('Diesel', 'R$ '+fmt(diesel/100)), ('ARLA', 'R$ '+fmt(arla/100)),
             ('Média da frota filtrada', fmt(media,3)+' km/L' if media else 'Sem referência')]
    html.append('<div class="cards">')
    for titulo, valor in cards:
        html.append(f'<section><small>{titulo}</small><strong>{valor}</strong></section>')
    html.append('</div>')
    n, km, custo, conjunto = cobertura(rows)
    html.append(f'<p>{len(por_placa)} veículo(s) · {n} intervalos válidos · {fmt(km)} km com referência · Diesel {fmt(custo,3)} R$/km · Diesel + ARLA {fmt(conjunto,3)} R$/km</p>')
    html.append(grafico_periodo(rows, inicio, fim, indicador))
    html.append('<h2>Consumo por placa</h2>'
                '<p>A média considera os intervalos encerrados no período entre dois tanques completos, incluindo os litros dos parciais. Clique na placa para conferir as notas.</p>')
    if filtros.get('posto') or filtros.get('motorista'):
        html.append('<p>O filtro identifica quem abasteceu ou onde o tanque foi fechado. A média inclui o percurso e os parciais anteriores da mesma placa.</p>')
    grupos = [(placa, notas, media_diesel(notas)) for placa, notas in por_placa.items()]
    grupos.sort(key=lambda item: (-(item[2] or 0), item[0]))
    maior = max((m or 0 for _, _, m in grupos), default=0)
    html.append('<div class="tabela"><table><thead><tr><th>Placa</th><th>Modelo</th><th>Média (km/L)</th>'
                '<th>Km com referência</th><th>Diesel (L)</th><th>ARLA (L)</th><th>Gasto total</th><th>Notas</th></tr></thead><tbody>')
    for placa, notas, media in grupos:
        link = esc(urlencode(dict(filtros, placa=placa)))
        distancia = sum(r['distancia'] or 0 for r in notas)
        consumo = (f'{fmt(media,3)} <meter aria-hidden="true" min="0" max="{maior}" value="{media}"></meter>'
                   if media else 'Sem referência')
        modelos = ', '.join(sorted({r['modelo'] for r in notas if r['modelo']}))
        html.append(f'<tr><td><a href="/?{link}">{esc(placa[:3])}-{esc(placa[3:])}</a></td>'
                    f'<td>{esc(modelos) or "–"}</td><td>{consumo}</td><td>{fmt(distancia/100) if distancia else "–"}</td>'
                    f'<td>{fmt(sum(r["diesel"] for r in notas)/1000,3)}</td>'
                    f'<td>{fmt(sum(r["arla"] for r in notas)/1000,3)}</td>'
                    f'<td>R$ {fmt(sum(r["valor"]+r["valorarla"] for r in notas)/100)}</td><td>{len(notas)}</td></tr>')
    html.append('</tbody></table></div><h2>Compras por posto</h2><div class="tabela"><table><thead><tr><th>Posto</th><th>Notas</th><th>Diesel (L)</th><th>Diesel (R$)</th><th>Diesel (R$/L)</th><th>ARLA (L)</th><th>ARLA (R$)</th><th>ARLA (R$/L)</th></tr></thead><tbody>')
    postos = {}
    for r in rows:
        postos.setdefault(r['posto'] or 'Sem posto informado', []).append(r)
    for posto, notas in sorted(postos.items()):
        html.append(f'<tr><td>{esc(posto)}</td><td>{len(notas)}</td><td>{fmt(sum(r["diesel"] for r in notas)/1000,3)}</td><td>{fmt(sum(r["valor"] for r in notas)/100)}</td><td>{fmt(preco_produto(notas),3)}</td><td>{fmt(sum(r["arla"] for r in notas)/1000,3)}</td><td>{fmt(sum(r["valorarla"] for r in notas)/100)}</td><td>{fmt(preco_produto(notas,"arla"),3)}</td></tr>')
    html.append(f'</tbody></table></div><p><a href="/csv?origem=relatorio&amp;{esc(urlencode(filtros))}">Baixar notas do período (CSV)</a></p>')
    html.append('<h2>Abastecimentos um por um</h2><div class="tabela">'+tabela_lancamentos(rows, consulta=urlencode(dict(filtros,indicador=indicador)))+'</div><p>'+NOTA_VARIACAO+'</p>')
    return pagina('Relatório de abastecimentos', ''.join(html))

class Handler(BaseHTTPRequestHandler):
    def enviar(self,body,tipo='text/html; charset=utf-8',status=200):
        data=body.encode()
        self.send_response(status); self.send_header('Content-Type',tipo); self.send_header('Content-Length',str(len(data))); self.send_header('Cache-Control','no-store')
        if tipo.startswith('text/csv'): self.send_header('Content-Disposition','attachment; filename="abastecimentos.csv"')
        self.end_headers(); self.wfile.write(data)
    def permitido(self):
        if self.headers.get('Host') not in {f'localhost:{PORT}',f'127.0.0.1:{PORT}'}:
            self.acesso_recusado('Abra o sistema pelo endereço local da janela do programa.'); return False
        return True
    def acesso_recusado(self, motivo):
        url = f'http://127.0.0.1:{PORT}/'
        return self.enviar(f'<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>Reabrir FrotaGestor</title><main><h1>Reabra o FrotaGestor</h1><p>{esc(motivo)}</p><a href="{url}">Abrir o sistema nesta janela</a></main></html>',status=403)

    def end_headers(self):
        self.send_header('X-Frame-Options','DENY')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','same-origin')
        super().end_headers()

    def redirecionar(self, destino, cookie=None):
        self.send_response(303)
        self.send_header('Location',destino)
        self.send_header('Cache-Control','no-store')
        if cookie is not None:
            self.send_header('Set-Cookie',f'{self.cookie_nome}={cookie}; Path=/; HttpOnly; SameSite=Strict'+('' if cookie else '; Max-Age=0'))
        self.end_headers()

    def login(self, cadastro, erro='', email=''):
        titulo = 'Criar conta' if cadastro else 'Entrar'
        acao = '/criar-conta' if cadastro else '/login'
        primeira = self.server.contas.primeira()
        extra = ''
        if cadastro:
            extra = '<label>Confirme a senha<input type="password" name="confirmacao" autocomplete="new-password" required></label>'
            if primeira:
                extra += '<label>Código da primeira conta (janela do programa)<input name="codigo" required></label>'
        senha = 'Nova senha (15 ou mais caracteres)' if cadastro else 'Senha'
        outra = '<a href="/login">Já tenho conta</a>' if cadastro else '<a href="/criar-conta">Criar minha conta</a>'
        mensagem = f'<p role="alert">{esc(erro)}</p>' if erro else ''
        ambiente = 'FrotaGestor · Demonstração' if self.server.contas.demo else 'FrotaGestor'
        return self.enviar(f'''<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{titulo} · FrotaGestor</title><link rel="stylesheet" href="/estilo.css"><main><p>{ambiente}</p><h1>{titulo}</h1>
            <form class="nota" method="post" action="{acao}">{mensagem}<input type="hidden" name="token" value="{self.server.contas.form_token}">
            <label>E-mail<input type="email" name="email" value="{esc(email)}" autocomplete="username" required maxlength="254"></label>
            <label>{senha}<input type="password" name="senha" autocomplete="{'new-password' if cadastro else 'current-password'}" maxlength="256" {'minlength="15"' if cadastro else ''} required></label>{extra}
            <button>{titulo}</button></form><p>{outra}</p></main></html>''',status=422 if erro else 200)

    def do_GET(self):
        self.despachar(False)

    def do_POST(self):
        self.despachar(True)

    def despachar(self, post):
        if not self.permitido(): return
        u = urlsplit(self.path)
        contas = self.server.contas
        self.cookie_nome = f'fg_{PORT}'
        if not post and u.path=='/estilo.css':
            return self.enviar((ROOT/'estilo.css').read_text(encoding='utf8'),'text/css')
        dados = {}
        if post:
            origem = self.headers.get('Origin')
            if origem and origem != 'http://'+self.headers['Host']:
                return self.acesso_recusado('Não foi possível confirmar a origem do formulário. Abra o sistema em uma aba normal do navegador e tente novamente.')
            try:
                n = int(self.headers.get('Content-Length','0'))
                if not 0<n<=32000: return self.send_error(413)
                dados = {k:v[-1] for k,v in parse_qs(self.rfile.read(n).decode(),keep_blank_values=True,max_num_fields=100).items()}
            except (ValueError,UnicodeError):
                return self.send_error(400)
        if u.path in ('/login','/criar-conta'):
            cadastro = u.path=='/criar-conta'
            if not post: return self.login(cadastro)
            if not secrets.compare_digest(dados.get('token','').encode(),contas.form_token.encode()):
                return self.login(cadastro,'Este formulário foi atualizado. Digite a senha novamente e, no primeiro cadastro, use o código da janela atual.',dados.get('email',''))
            try:
                token, arquivo = contas.autenticar(dados,self.client_address[0],cadastro)
            except ValueError as e:
                return self.login(cadastro,str(e),dados.get('email',''))
            contexto = base_ativa.set(arquivo)
            try:
                iniciar()
                if contas.demo and cadastro:
                    carregar_demonstracao()
            finally:
                base_ativa.reset(contexto)
            return self.redirecionar('/',token)
        sessao = contas.sessao(self.headers.get('Cookie',''),self.cookie_nome)
        if sessao is None:
            return self.redirecionar('/criar-conta' if contas.primeira() else '/login')
        if post and not secrets.compare_digest(dados.get('token','').encode(),sessao['csrf'].encode()):
            return self.acesso_recusado('Este formulário pertence a outra sessão. Abra o sistema novamente antes de salvar.')
        if post and u.path=='/sair':
            contas.sair(sessao['chave'])
            return self.redirecionar('/login','')
        contexto = base_ativa.set(contas.legado.parent/sessao['base'])
        identidade = usuario_ativo.set(sessao)
        try:
            if post: return self.gravar_pagina(dados)
            return self.ler_pagina(u)
        finally:
            base_ativa.reset(contexto)
            usuario_ativo.reset(identidade)

    def ler_pagina(self,u):
        tipo=u.path.removeprefix('/cadastros/')
        if u.path=='/cadastros' or (u.path.startswith('/cadastros/') and tipo in TIPOS):
            return self.enviar(tela_cadastros(tipo if tipo in TIPOS else 'placa',{'id':parse_qs(u.query).get('id',[''])[0]}))
        f={k:v[-1] for k,v in parse_qs(u.query).items() if k in ('placa','modelo','de','ate','posto','motorista')}
        if u.path in ('/relatorios','/relatorios/a4','/relatorios/resumo'):
            f['salvo'] = 'salvo' in parse_qs(u.query)
            f['indicador'] = parse_qs(u.query).get('indicador', ['consumo'])[-1]
            mes = parse_qs(u.query).get('mes', [date.today().isoformat()[:7]])[-1]
            try: return self.enviar(painel_mensal(f, mes, papel={'/relatorios/resumo':'resumo','/relatorios/a4':'conferencia'}.get(u.path)))
            except ValueError: return self.enviar(pagina('Relatório de abastecimentos','<p>Confira as datas e a ordem do período. <a href="/relatorios">Abrir mês atual</a></p>'),status=422)
        editar = re.fullmatch(r'/editar/([1-9][0-9]{0,17})', u.path)
        if editar:
            with banco() as con:
                nota = con.execute('SELECT * FROM notas WHERE id=?', (editar[1],)).fetchone()
            if nota is None: return self.send_error(404)
            dados = campos_nota(nota)
            dados['consulta_relatorio'] = parse_qs(u.query).get('retorno',[''])[-1]
            return self.enviar(formulario(dados, nota_id=int(editar[1])))
        if u.path=='/backup':
            with tempfile.TemporaryDirectory() as pasta:
                destino = Path(pasta)/'copia.sqlite'
                copia = sqlite3.connect(destino)
                try:
                    with banco() as con:
                        con.backup(copia)
                finally:
                    copia.close()
                tamanho = destino.stat().st_size
                nome = 'demonstracao' if DB.name == "demonstracao.sqlite" else 'abastecimentos'
                self.send_response(200)
                self.send_header('Content-Type','application/octet-stream')
                self.send_header('Content-Disposition',f'attachment; filename="{nome}-{date.today()}.sqlite"')
                self.send_header('Cache-Control','no-store')
                self.send_header('Content-Length',str(tamanho))
                self.end_headers()
                with destino.open('rb') as arquivo:
                    while bloco := arquivo.read(65536):
                        self.wfile.write(bloco)
            return
        if u.path=='/novo': return self.enviar(formulario())
        if u.path=='/estilo.css': return self.enviar((ROOT/'estilo.css').read_text(encoding='utf8'),'text/css')
        if u.path not in ('/','/csv'): return self.send_error(404)
        exportar_por_placa = u.path == "/csv" and parse_qs(u.query).get("origem") == ["relatorio"] and not f.get("placa")
        try: rows=consultar(f, por_placa=exportar_por_placa)
        except ValueError: return self.enviar(pagina('Consulta','<p>Confira o período informado.</p><a href="/">Voltar</a>'),status=422)
        if u.path=='/': return self.enviar(relatorio(f,rows, 'salvo' in parse_qs(u.query)))
        out=io.StringIO(); writer=csv.writer(out,delimiter=';'); writer.writerow(COLUNAS)
        for r in rows: writer.writerow(["'"+v if v.lstrip().startswith(('=','+','-','@')) else v for v in linha(r)])
        self.enviar('\ufeff'+out.getvalue(),'text/csv; charset=utf-8')
    def gravar_pagina(self,f):
        tipo=self.path.removeprefix('/cadastros/')
        cadastro=self.path.startswith('/cadastros/') and tipo in TIPOS
        editar = re.fullmatch(r'/editar/([1-9][0-9]{0,17})', self.path)
        nota_id = int(editar[1]) if editar else None
        if self.path!='/salvar' and not cadastro and not editar: return self.send_error(404)
        try:
            if cadastro: salvar_cadastro(tipo,f)
            else: gravar(f, nota_id)
        except (KeyError,ValueError,InvalidOperation) as e:
            return self.enviar(tela_cadastros(tipo,f,str(e)) if cadastro else formulario(f,e,nota_id),status=422)
        destino = self.path if cadastro else destino_relatorio(f.get('consulta_relatorio',''))
        if not cadastro:
            destino += ('&' if '?' in destino else '?')+'salvo=1'
        self.send_response(303); self.send_header('Location',destino); self.end_headers()
def carregar_demonstracao():
    veiculos = [('DEM1A01','Scania R 500',320000), ('DEM2B02','Volvo FH 460',410000),
                ('DEM3C03','Iveco Hi-Way',195000)]
    # Data, distância e litros desde a parada anterior do veículo.
    paradas = [('2026-10-28',0,300), ('2026-11-02',780,300), ('2026-11-06',350,90),
               ('2026-11-09',500,245), ('2026-11-14',900,330), ('2026-11-20',760,310),
               ('2026-11-26',860,320)]
    for indice, (placa_demo, modelo, km) in enumerate(veiculos):
        for i, (dia, distancia, litros) in enumerate(paradas):
            km += distancia
            volume = litros + 10*indice
            preco_centavos = (615,628,649,633,612,604,632)[i] + 3*indice
            arla = 14 + indice if i in (1,3,5) else 0
            gravar(dict(data=dia, placa=placa_demo, modelo=modelo, km=str(km), diesel=str(volume),
                        valor=fmt(Decimal(volume*preco_centavos)/100), arla=str(arla), valorarla=str(arla*3),
                        motorista=f'Motorista Demo {indice+1}', posto=f'Posto Demo {1+i%2}',
                        observacao='Lançamento fictício', parcial=(i==2), chave=f'demo-{placa_demo}-{dia}'))

class ServidorLocal(ThreadingHTTPServer):
    def server_bind(self):
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

def abrir_servidor(porta, demonstracao):
    try:
        return ServidorLocal(('127.0.0.1',porta),Handler)
    except OSError as erro:
        if not demonstracao or erro.errno not in (errno.EADDRINUSE,10048,10013):
            raise
        return ServidorLocal(('127.0.0.1',0),Handler)

if __name__=='__main__':
    demonstracao = '--demonstracao' in sys.argv
    if demonstracao:
        DB = ROOT / 'dados' / 'demonstracao.sqlite'
        PORT = 8012
    with abrir_servidor(PORT, demonstracao) as servidor:
        servidor.contas = Contas(DB,demonstracao)
        if servidor.contas.primeira():
            print('Código para configurar a primeira conta: '+servidor.contas.codigo,flush=True)
        PORT = servidor.server_port
        url=f'http://127.0.0.1:{PORT}'
        if demonstracao:
            url += '/relatorios?de=2026-11-01&ate=2026-11-30&indicador=gasto'
        print('FrotaGestor em '+url,flush=True)
        if os.environ.get('FROTA_SEM_NAVEGADOR')!='1': webbrowser.open(url)
        servidor.serve_forever()
