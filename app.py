import csv
import json
from relatorios import (esc, fmt, INDICADORES, grafico_periodo, conferir_media, tabela_lancamentos,
                        historico_itens, documento_periodo, NOTA_VARIACAO, periodo_relatorio)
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
from indicadores import (MODELO_NOTA, JUNCAO_VEICULO, limpar_modelo, comparar_modelos, consultar_conexao, media_diesel, preco_produto, cobertura)
from esquema import EXTRAS, preparar, VERSAO
from contas import Contas
from github_sync import GitHubSync, SyncError, banco_pronto, TRAVA_BANCO, TRAVA_SYNC, migrar_config_legada
from contextvars import ContextVar
from contextlib import contextmanager
from datetime import date
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import RLock
from urllib.parse import parse_qs, urlencode, urlsplit

ROOT = Path(__file__).resolve().parent
DB = ROOT / "dados" / "abastecimentos.sqlite"
base_ativa = ContextVar('base_ativa', default=None)
usuario_ativo = ContextVar('usuario_ativo', default=None)
PORT = 8011
DB_ACCESS_LOCK = TRAVA_BANCO
@contextmanager
def banco():
    with DB_ACCESS_LOCK:
        arquivo = base_ativa.get() or DB
        arquivo.parent.mkdir(exist_ok=True)
        con = sqlite3.connect(arquivo)
        con.row_factory = sqlite3.Row
        con.create_function('modelo_limpo', 1, limpar_modelo, deterministic=True)
        con.create_collation('MODELO', comparar_modelos)
        try:
            with con:
                yield con
        finally:
            con.close()

def atualizar_config_antiga(contas):
    try:
        migrar_config_legada(ROOT, contas)
    except (ValueError, OSError, SyncError, KeyError, TypeError, sqlite3.Error):
        print('Configuração antiga de backup preservada. Confira as permissões da pasta e configure a sincronização na sua conta.', file=sys.stderr)


def iniciar():
    with banco() as con:
        preparar(con)


def registrar_alteracao(con, entidade, registro, acao, motivo):
    sessao = usuario_ativo.get()
    operador = sessao['email'] if sessao else 'local'
    motivo = motivo.strip()
    if not 1 <= len(motivo) <= 200:
        raise ValueError('Informe um motivo de até 200 caracteres.')
    con.execute("INSERT INTO alteracoes(operador,entidade,registro,acao,motivo,anterior) VALUES(?,?,?,?,?,?)",
                (operador,entidade,registro['id'],acao,motivo,json.dumps(dict(registro),ensure_ascii=False)))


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
    for i,item in enumerate(json.loads(nota['itens'])):
        dados.update({f'item_{i}':item['nome'], f'un_{i}':item['unidade'],
                      f'qtd_{i}':fmt(item['quantidade']/1000,3) if item['quantidade'] is not None else '',
                      f'total_{i}':fmt(item['valor']/100) if item['valor'] is not None else ''})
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

def seletor_diesel(titulo, valor):
    opcoes = ''.join(f'<option value="{v}" {"selected" if v==valor else ""}>{v or "Não informado"}</option>' for v in ('','S10','S500'))
    return f'<label>{titulo}<select name="tipo_diesel">{opcoes}</select></label>'

def indices_itens(f):
    return sorted(int(k[5:]) for k in f if re.fullmatch(r'item_[0-9]+',k))

def ler_itens(f):
    itens = []
    for i in indices_itens(f):
        nome, qtd, unidade, total = (f.get(k+str(i),'').strip() for k in ('item_','qtd_','un_','total_'))
        if not any((nome,qtd,unidade,total)):
            continue
        if not nome:
            raise ValueError('Informe a descrição do outro item da nota.')
        itens.append(dict(nome=nome, quantidade=numero(qtd,3) if qtd else None, unidade=unidade,
                          valor=numero(total,2) if total else None))
    return itens

def campos_itens(f):
    def linha(i):
        def campo(chave, titulo, decimal=False):
            return f'<label>{titulo}<input name="{chave}{i}" value="{esc(f.get(chave+str(i),""))}" '+('inputmode="decimal"' if decimal else '')+'></label>'
        return '<fieldset class="grade">'+campo('item_','Descrição')+campo('qtd_','Quantidade',True)+campo('un_','Unidade (L, un, caixa…)')+campo('total_','Total do item (R$)',True)+ '<button type="button" class="remover-item">Remover item</button></fieldset>'
    indices = indices_itens(f)
    return ('<details id="outros" '+('open' if indices and any(f.get(k+str(i)) for i in indices for k in ('item_','qtd_','un_','total_')) else '')+
            '><summary>Outros itens da nota (opcional)</summary><div id="linhas-itens">'+
            ''.join(linha(i) for i in (indices or [0]))+'</div><button type="button" id="mais-item">Adicionar outro item</button></details>')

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
    itens = ler_itens(f)
    tipo_diesel = f.get('tipo_diesel','') if diesel else ''
    if tipo_diesel not in ('','S10','S500'):
        raise ValueError('Selecione S10 ou S500.')
    if not itens and not any((diesel, valor, arla, va)):
        raise ErroCampo('diesel','Informe diesel, ARLA ou outro item da nota.')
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
            registrar_alteracao(con,'nota',nota,'editar',f.get('motivo',''))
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
                con.execute('INSERT INTO cadastros(tipo,nome,chave,detalhe,tipo_diesel) VALUES (?,?,?,?,?)',
                            (tipo,nome,nome.casefold(),modelo if tipo=='placa' else '',tipo_diesel if tipo=='placa' else ''))
            valores[tipo] = nome
        valores_nota = (d,p,modelo,valores['motorista'],valores['posto'],km,diesel,valor,arla,va,
                        f['observacao'].strip(),int(bool(diesel and f.get('parcial'))),reinicio,f.get('documento','').strip(),tipo_diesel,json.dumps(itens,ensure_ascii=False))
        if nota_id is None:
            con.execute("""INSERT INTO notas(data,placa,modelo,motorista,posto,km,diesel,valor,arla,valorarla,observacao,parcial,reinicio,documento,tipo_diesel,itens,chave)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (*valores_nota, f['chave']))
        else:
            con.execute("""UPDATE notas SET data=?,placa=?,modelo=?,motorista=?,posto=?,km=?,diesel=?,
                valor=?,arla=?,valorarla=?,observacao=?,parcial=?,reinicio=?,documento=?,tipo_diesel=?,itens=? WHERE id=?""", (*valores_nota, nota_id))


        if verificar_media:
            for ident, intervalo in medias_excepcionais().items():
                if anteriores.get(ident) != intervalo:
                    distancia, litros = intervalo
                    raise ValueError(f'Confira a leitura: o intervalo da nota #{ident} sugere {fmt(distancia*10/litros,2)} km/L. Revise km e litros antes de confirmar.')

def consultar(f, por_placa=False):
    with banco() as con:
        return consultar_conexao(con, f, por_placa)

def opcoes(col):
    with banco() as con:
        if col=='modelo':
            return [r[0] for r in con.execute(f"""SELECT MIN(nome) FROM (
                SELECT {MODELO_NOTA} AS nome FROM notas {JUNCAO_VEICULO}
                ) WHERE nome<>'' GROUP BY nome COLLATE MODELO ORDER BY nome COLLATE MODELO""")]
        return [r[0] for r in con.execute(f"SELECT DISTINCT {col} FROM notas WHERE {col}<>'' ORDER BY 1")]
TIPOS = {'placa':('Veículos','Placa','Modelo'), 'motorista':('Motoristas','Nome do motorista','Telefone'),
         'posto':('Postos','Nome do posto','Cidade / UF')}

def registros(tipo):
    with banco() as con:
        return con.execute('SELECT * FROM cadastros WHERE tipo=? ORDER BY chave',(tipo,)).fetchall()

TRACOES = ('4x2','4x4','6x2','6x4','6x6','8x2','8x4','8x6','8x8')

def lista(col):
    if col == 'placa':
        with banco() as con:
            veiculos = con.execute("""SELECT v.nome, v.tipo_diesel, v.detalhe AS modelo, COALESCE(m.nome,'') AS habitual
                FROM cadastros v LEFT JOIN cadastros m ON m.id=v.motorista_id AND m.tipo='motorista'
                WHERE v.tipo='placa' ORDER BY v.chave""")
            return ''.join(f'<option value="{esc(r["nome"][:3])}-{esc(r["nome"][3:])}" data-diesel="{esc(r["tipo_diesel"])}" data-modelo="{esc(r["modelo"])}" data-motorista="{esc(r["habitual"])}"></option>' for r in veiculos)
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
    if dados.get('tipo_diesel','') not in ('','S10','S500'):
        raise ValueError('Selecione S10 ou S500.')
    if dados.get('potencia') and not re.fullmatch(r'[1-9][0-9]{0,4}',dados['potencia']):
        raise ValueError('Informe a potência em cv como número inteiro positivo.')
    with banco() as con:
        try:
            con.execute('BEGIN IMMEDIATE')
            if tipo == 'placa' and 'motorista_id' in f:
                motorista_id = f['motorista_id'] or None
                if motorista_id and not con.execute("SELECT 1 FROM cadastros WHERE tipo='motorista' AND id=?", (motorista_id,)).fetchone():
                    raise ValueError('Selecione um motorista cadastrado.')
                dados['motorista_id'] = motorista_id
            if f.get('id'):
                atual=con.execute('SELECT * FROM cadastros WHERE tipo=? AND id=?',(tipo,f['id'])).fetchone()
                if atual is None or versao_nota(atual)!=f.get('versao'):
                    raise ValueError('Cadastro alterado. Reabra a edição antes de salvar.')
                registrar_alteracao(con,tipo,atual,'editar',f.get('motivo',''))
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
        f=next((dict(r,versao=versao_nota(r)) for r in rows if str(r['id'])==f['id']),{})
    url='/cadastros/'+tipo
    bloco=f'<h1>Cadastros</h1><nav class="abas">{tabs}</nav><h2>{titulo}</h2>'
    bloco+=f'<form class="nota" action="{url}" method="post"><h3>{"Editar cadastro" if f.get("id") else "Novo cadastro"}</h3>'
    if erro: bloco+=f'<p role="alert">{esc(erro)}</p>'
    bloco+=f'<input type="hidden" name="token" value="{usuario_ativo.get()["csrf"]}"><input type="hidden" name="id" value="{esc(f.get("id",""))}"><div class="grade">'
    if f.get('id'):
        bloco+=f'<input type="hidden" name="versao" value="{esc(f.get("versao",""))}"><label>Motivo da edição<input name="motivo" maxlength="200" required></label>'
    campos=[('nome',ident),('detalhe',detalhe),*EXTRAS[tipo],('observacao','Observação')]
    atributos={'nome':'required','potencia':'type="number" min="1" max="99999" step="1"',
               'tracao':'list="tracoes" placeholder="Ex.: 6x2"','telefone_posto':'type="tel"'}
    for k,label in campos:
        if k=='tipo_diesel':
            bloco+=seletor_diesel(label,f.get(k,''))
            continue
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
            bloco+='<tr>'+''.join('<td>'+esc(r[k] or '—')+'</td>' for k,_ in campos)+f'<td><a href="{url}?id={r["id"]}">Editar</a> · <a href="/excluir/{tipo}/{r["id"]}">Excluir</a></td></tr>'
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
    return f'''<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{titulo} · Nodek Fleet</title><link rel="stylesheet" href="/estilo.css"><header><div><a href="/"><b>Nodek Fleet</b></a><nav class="menu"><a href="/">Abastecimentos</a><a href="/relatorios">Relatórios</a><a href="/cadastros">Cadastros</a><a href="/backup">Baixar backup</a><a href="/sincronizacao">Sincronização GitHub</a><a href="/diagnostico">Diagnóstico</a><form method="post" action="/sair"><input type="hidden" name="token" value="{usuario_ativo.get()["csrf"]}"><button>Sair · {esc(usuario_ativo.get()["email"])}</button></form></nav></div></header><main>{body}</main></html>'''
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
    {('<label>Motivo da edição<input name="motivo" maxlength="200" required></label>') if nota_id else ''}{('<p role="status">Nota salva. Pronto para o próximo lançamento.</p>') if f.get('continuar') else ''}{resumo_erro}<p>Enter avança nos campos. Sem ARLA, pressione Enter em ARLA (L) vazio para salvar. Com ARLA, salve com Enter no valor total do ARLA.</p><h2>Veículo e nota</h2><div class="grade">'''
    +campo('data','Data','type=date required')+campo('placa','Placa','list=placas required data-placa placeholder="ABC-1234"'+(' autofocus' if f.get('continuar') else ''))+campo('km','Hodômetro (km)','required inputmode=decimal')
    +campo('modelo','Modelo','list=modelos')+campo('motorista','Motorista','list=motoristas')+campo('posto','Posto','list=postos')+'</div>'
    +''.join(f'<datalist id="{k}s">{lista(k)}</datalist>' for k in ['placa','modelo','motorista','posto'])
    +f'<datalist id="historico-km">{dados_km}</datalist><p id="ultimo-km" aria-live="polite"></p>'
    +campo('documento','Número da nota ou referência (opcional)')
    +f'{aviso_duplicada}<label class="marcar"><input type="checkbox" name="reinicio" {"checked" if f.get("reinicio") else ""}>Reiniciar referência de consumo (nota ausente ou troca de hodômetro)</label>'
    +f'<input type="hidden" name="motorista_manual" value="{int(f.get("motorista_manual")=="1")}">'
    +r'''<script>
    const formNota = document.querySelector('form.nota');
    formNota.addEventListener('click', evento => {
        if (evento.target.matches('.remover-item')) {
            const linha = evento.target.closest('fieldset');
            if (linha.parentElement.children.length > 1) linha.remove();
            else for (const campo of linha.querySelectorAll('input')) campo.value = '';
            return;
        }
        if (evento.target.id !== 'mais-item') return;
        const linhas = formNota.querySelector('#linhas-itens');
        const copia = linhas.lastElementChild.cloneNode(true);
        const indice = Number(copia.querySelector('input').name.split('_')[1])+1;
        for (const campo of copia.querySelectorAll('input')) {
            campo.value = '';
            campo.name = campo.name.replace(/\d+$/, String(indice));
        }
        linhas.append(copia);
        copia.querySelector('input').focus();
    });
    formNota.addEventListener('keydown', evento => {
        if (evento.key === 'Enter' && evento.target.matches('#linhas-itens input')) evento.preventDefault();
    });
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
        formNota.elements.tipo_diesel.value = veiculo?.diesel || '';
        if (manual.value !== '1') motoristaNota.value = veiculo?.motorista || '';
    });
    </script>'''
    +'<h2>Produtos da nota</h2>'+seletor_diesel('Diesel desta nota',f.get('tipo_diesel',''))+'<div class="grade produtos">'+''.join(campo(k,t,'inputmode=decimal') for k,t in [('diesel','Diesel (L)'),('valor','Total diesel (R$)'),('arla','ARLA (L)'),('valorarla','Total ARLA (R$)')])+f'</div><p id="preco-nota" aria-live="polite"></p><label class="marcar"><input type="checkbox" name="parcial" {"checked" if f.get("parcial") else ""}>Tanque de diesel parcial (não completei)</label>'+campos_itens(f)+'<label>Observação<textarea name="observacao">'+esc(f.get('observacao',''))+f'</textarea></label><button>{botao}</button></form>')

COLUNAS=['Data','Placa','Modelo','Motorista','Posto','Hodômetro (km)','Distância (km)','Diesel (L)','Diesel (R$)','Diesel (R$/L)','Média (km/L)','ARLA (L)','ARLA (R$)','Observação','Tanque de diesel','Tipo de diesel']
def linha(r):
    km=r['distancia']
    return [date.fromisoformat(r['data']).strftime('%d/%m/%Y'),r['placa'],r['modelo'],r['motorista'],r['posto'],fmt(r['km']/100),fmt(km/100 if km else None),fmt(r['diesel']/1000,3),fmt(r['valor']/100),fmt(preco_produto([r]),3),fmt(media_diesel([r]),3),fmt(r['arla']/1000,3),fmt(r['valorarla']/100),r['observacao'],('Parcial' if r['parcial'] else 'Completo') if r['diesel'] else '-',r['tipo_diesel']]
def opcao_filtro(campo, valor, atual):
    igual = comparar_modelos(valor,atual)==0 if campo=='modelo' else valor==atual
    selecionado = ' selected' if igual else ''
    return f'<option value="{esc(valor)}"{selecionado}>{esc(valor)}</option>'

def relatorio(f,rows, salvo=False, numero_pagina=1):
    def select(k,t):
        return '<label>'+t+'<select name="'+k+'"><option value="">Todos</option>'+''.join(opcao_filtro(k,v,f.get(k,'')) for v in opcoes(k))+'</select></label>'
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
    paginas=max(1,(len(rows)+49)//50)
    numero_pagina=min(max(1,numero_pagina),paginas)
    if paginas>1:
        view+=f'<nav aria-label="Páginas do histórico">Página {numero_pagina} de {paginas} '
        for destino,texto in ((numero_pagina-1,'Anterior'),(numero_pagina+1,'Próxima')):
            if 1<=destino<=paginas:
                view+=f'<a href="/?{esc(urlencode(dict(f,pagina=destino)))}">{texto}</a> '
        view+='</nav>'
    rows=rows[(numero_pagina-1)*50:numero_pagina*50]
    idx=[0,1,3,5,6,7,8,14,10,12]
    view+='<div class="tabela"><table><thead><tr>'+''.join('<th>'+COLUNAS[i]+'</th>' for i in idx)+'<th>Detalhes</th></tr></thead><tbody>'
    for r in rows:
        valores=linha(r)
        view+='<tr>'+''.join('<td>'+esc(valores[i] or '—')+'</td>' for i in idx)+f'<td><details><summary>Ver nota</summary><p>Diesel: {esc(r["tipo_diesel"] or "Não informado")}</p>'+''.join(f'<p>{COLUNAS[i]}: {esc(valores[i] or "—")}</p>' for i in [2,4,9,11,13])+historico_itens([r])+f'</details><a href="/editar/{r["id"]}">Editar</a> · <a href="/excluir/nota/{r["id"]}">Excluir</a></td></tr>'
    return pagina('Abastecimentos',view+'</tbody></table></div><p class="rodape">A média usa a distância entre dois tanques completos e todo o diesel abastecido nesse intervalo. O período considera a data em que o tanque foi completado. O resumo usa a distância total dividida pelos litros dos intervalos válidos.</p>')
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
        return documento_periodo(rows, filtros, inicio, fim, papel, DB.name=="demonstracao.sqlite")
    html = ['<div class="top"><h1>Relatório de abastecimentos</h1></div>',
            f'<form class="filtros"><label>De<input type="date" name="de" value="{inicio}" required></label>'
            f'<label>Até<input type="date" name="ate" value="{fim}" required></label>']
    if f.get('salvo'):
        html.insert(0,'<p role="status">Alterações salvas. Relatório recalculado.</p>')
    for k in ('placa', 'modelo', 'posto', 'motorista'):
        html.append(f'<label>{k.capitalize()}<select name="{k}"><option value="">Todos</option>')
        for v in opcoes(k):
            html.append(opcao_filtro(k,v,filtros.get(k,'')))
        html.append('</select></label>')
    html.append('<label>Indicador do gráfico<select name="indicador">')
    for chave, (nome, unidade, _) in INDICADORES.items():
        selected = ' selected' if indicador==chave else ''
        html.append(f'<option value="{chave}"{selected}>{nome} ({unidade})</option>')
    html.append('</select></label><button>Consultar</button><button type="submit" formaction="/relatorios/resumo">Relatório de abastecimentos A4</button><button type="submit" formaction="/relatorios/a4">Conferência A4</button><button type="submit" formaction="/relatorios/zap">Médias para WhatsApp</button><a href="/relatorios">Mês atual</a></form>')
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
    extras = historico_itens(rows)
    if extras:
        html.append('<h2>Outros itens das notas</h2><div class="tabela">'+extras+'</div>')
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
        return self.enviar(f'<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>Reabrir Nodek Fleet</title><main><h1>Reabra o Nodek Fleet</h1><p>{esc(motivo)}</p><a href="{url}">Abrir o sistema nesta janela</a></main></html>',status=403)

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
            if primeira or not self.server.contas.demo:
                extra += '<label>Código de cadastro (janela do programa)<input name="codigo" required></label>'
        senha = 'Nova senha (15 ou mais caracteres)' if cadastro else 'Senha'
        outra = '<a href="/login">Já tenho conta</a>' if cadastro else '<a href="/criar-conta">Criar minha conta</a>'
        mensagem = f'<p role="alert">{esc(erro)}</p>' if erro else ''
        ambiente = 'Nodek Fleet · Demonstração' if self.server.contas.demo else 'Nodek Fleet'
        return self.enviar(f'''<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{titulo} · Nodek Fleet</title><link rel="stylesheet" href="/estilo.css"><main><p>{ambiente}</p><h1>{titulo}</h1>
            <form class="nota" method="post" action="{acao}">{mensagem}<input type="hidden" name="token" value="{self.server.contas.form_token}">
            <label>E-mail<input type="email" name="email" value="{esc(email)}" autocomplete="username" required maxlength="254"></label>
            <label>{senha}<input type="password" name="senha" autocomplete="{'new-password' if cadastro else 'current-password'}" maxlength="256" {'minlength="15"' if cadastro else ''} required></label>{extra}
            <button>{titulo}</button></form><p>{outra}</p></main></html>''',status=422 if erro else 200)

    def sync_service(self):
        return GitHubSync(ROOT, usuario_ativo.get()['email'], base_ativa.get(), self.server.contas.demo)

    def sync_page(self, message='', error=''):
        sync = self.sync_service()
        config = {}
        if sync.config_file.exists():
            try:
                import json
                config = json.loads(sync.config_file.read_text(encoding='utf8'))
            except (OSError, ValueError):
                pass
        title = '<h1>Backup e sincronização pelo GitHub</h1>'
        info = ('<p>Os abastecimentos e os cadastros desta conta continuam no seu computador. '
                'O GitHub privado guarda apenas uma cópia criptografada. '
                '<strong>O login e a senha são locais e não são transferidos.</strong></p>')
        notice = f'<p role="status">{esc(message)}</p>' if message else ''
        if error:
            notice += f'<p role="alert">{esc(error)}</p>'
        if self.server.contas.demo:
            return pagina('Sincronização GitHub', title+info+'<article>Não disponível na demonstração.</article>')
        csrf = esc(usuario_ativo.get()['csrf'])
        repo = esc(config.get('repository',''))
        device = esc(config.get('device','Trabalho'))
        key_help = ('Chave já salva nesta instalação. Deixe em branco para mantê-la.' if config.get('protegido') else
                    'Clique em Gerar chave e guarde-a em local seguro. Use exatamente a mesma no outro PC.')
        setup = f'''<article><h2>1. Configurar este computador</h2>
          <p>Informe seu repositório privado e o token de acesso. A configuração fica somente neste computador.</p>
          <form class="nota" method="post" action="/sincronizacao/configurar" autocomplete="off">
          <input type="hidden" name="token" value="{csrf}">
          <label>Repositório privado no GitHub<input name="repository" placeholder="usuario/repositorio-privado" required value="{repo}"></label>
          <label>Nome deste computador<input name="device" required maxlength="40" value="{device}" placeholder="Trabalho ou Casa"></label>
          <label>Token de acesso ao GitHub<input type="password" name="github_token" placeholder="{'Deixe em branco para manter o token salvo' if config.get('protegido') else 'Cole seu token github_pat_...'}" autocomplete="new-password"></label>
          <label>Chave de criptografia (64 caracteres)<input type="text" id="chave-backup" name="key" maxlength="64" minlength="64" pattern="[0-9a-fA-F]{{64}}" placeholder="{'Deixe em branco para manter a chave salva' if config.get('protegido') else 'Gere uma chave segura abaixo'}" autocomplete="off" spellcheck="false"></label>
          <button type="button" onclick="gerarChaveBackup()">Gerar chave nova</button>
          <p><small>{esc(key_help)}</small> <strong>Não gere outra chave se já tiver backups anteriores.</strong></p>
          <label><input type="checkbox" name="troca" value="SIM">Confirmo a troca de chave ou repositório, caso tenha alterado esses campos.</label>
          <button type="submit">Salvar configuração</button></form></article>
          <script>function gerarChaveBackup(){{const arr=new Uint8Array(32);crypto.getRandomValues(arr);
          document.getElementById('chave-backup').value=Array.from(arr,b=>b.toString(16).padStart(2,'0')).join('');}}</script>'''
        content = title+info+notice+setup
        if not config.get('protegido') or not config.get('protegido'):
            content += '<article><h2>2. Enviar ou recuperar</h2><p>Salve primeiro a configuração acima.</p></article>'
            return pagina('Sincronização GitHub', content)
        try:
            status = sync.status()
        except SyncError as exc:
            content += '<article><h2>2. Conexão com GitHub</h2><p role="alert">'+esc(exc)+'</p></article>'
            return pagina('Sincronização GitHub', content)
        if status['exists']:
            if status['synced']:
                resumo = 'Esta instalação está vinculada à versão mais recente no GitHub.'
            else:
                resumo = ('O GitHub possui um backup que este computador ainda não recuperou. '
                          'Escolha qual base deve ficar como a versão atual.')
        else:
            resumo = 'Ainda não existe backup desta conta neste repositório.'
        if not status['local_ready']:
            resumo += ' ATENÇÃO: o banco de abastecimentos desta conta está ausente ou não foi inicializado. A restauração do GitHub continua disponível.'
        elif status['local_changed']:
            resumo += ' Você tem alterações locais desde a última sincronização.'
        content += '<article><h2>2. Estado da sincronização</h2><p>'+esc(resumo)+'</p>'
        conflito = status['exists'] and not status['synced']
        if status['local_ready'] and conflito:
            content += f'''<form class="nota" method="post" action="/sincronizacao/manter-local">
                     <input type="hidden" name="token" value="{csrf}">
                     <input type="hidden" name="sha_visto" value="{esc(status['sha'])}">
                     <p>Os dados deste computador serão a nova versão no GitHub. As notas exclusivas do backup anterior continuarão disponíveis no histórico.</p>
                     <label class="marcar"><input type="checkbox" name="confirmar" value="SIM" required>Conferi a base deste PC e quero usá-la como versão atual.</label>
                     <button>Manter este PC e enviar ao GitHub</button></form></article>'''
        elif status['local_ready']:
            content += f'''<form method="post" action="/sincronizacao/enviar">
                      <input type="hidden" name="token" value="{csrf}"><button>Enviar backup para GitHub</button>
                      </form><p><small>O GitHub mantém versões anteriores do arquivo pelo histórico de commits.</small></p></article>'''
        else:
            content += '<p><strong>Envio desativado:</strong> recupere um backup antes de enviar novos dados.</p></article>'
        if status['exists']:
            history = status['history']
            rows = '<label class="marcar"><input type="radio" name="ref" value="latest" checked> Último backup (mais recente)</label>'
            for entry in history[1:]:
                rows += f'<label class="marcar"><input type="radio" name="ref" value="{esc(entry["sha"])}"> {esc(entry["title"])} · {esc(entry["date"])}</label>'
            content += f'''<article><h2>3. Recuperar dados do GitHub</h2>
                <p><strong>Atenção:</strong> a restauração substitui os abastecimentos e cadastros desta conta. Se existir um banco local, o sistema salva uma cópia na pasta <code>dados/backup-antes-restaurar</code> antes da substituição.</p>
                <p>Se tiver novos lançamentos neste computador que ainda não enviou, use primeiro <a href="/backup">Baixar backup</a>, pois a restauração não combina bancos diferentes.</p>
                <form class="nota" action="/sincronizacao/restaurar" method="post">
                  <input type="hidden" name="token" value="{csrf}">
                  {rows}
                  <label class="marcar"><input type="checkbox" name="confirmar" value="SIM" required> Entendo que meus dados locais desta conta serão substituídos pelo backup escolhido.</label>
                  <button type="submit">Restaurar backup selecionado</button>
                </form></article>'''
        return pagina('Sincronização GitHub', content)

    def sync_post(self, path, data):
        sync = self.sync_service()
        try:
            if path == '/sincronizacao/configurar':
                sync.save_config(data.get('repository',''), data.get('github_token',''), data.get('key',''), data.get('device',''),data.get('troca')=='SIM')
                msg = 'Configuração salva neste computador.'
            elif path == '/sincronizacao/enviar':
                msg = sync.upload()
            elif path == '/sincronizacao/manter-local':
                if data.get('confirmar') != 'SIM':
                    raise SyncError('Confirme que deseja manter a base deste computador.')
                msg = sync.upload(substituir_sha=data.get('sha_visto',''))
            elif path == '/sincronizacao/restaurar':
                if data.get('confirmar') != 'SIM':
                    raise SyncError('É necessário confirmar a substituição dos dados locais.')
                msg = sync.restore(data.get('ref',''))
            else:
                return self.send_error(404)
            return self.redirecionar('/sincronizacao?resultado='+urlencode({'texto':msg}).split('=',1)[1])
        except SyncError as error:
            return self.enviar(self.sync_page(error=str(error)), status=422)

    def do_GET(self):
        self.atender(False)

    def do_POST(self):
        self.atender(True)

    def atender(self, post):
        try:
            self.despachar(post)
        except (sqlite3.Error, OSError, ValueError) as erro:
            print("Falha de armazenamento ou leitura:", type(erro).__name__, file=sys.stderr)
            self.enviar("<meta charset=utf-8><h1>Falha ao acessar os dados</h1><p>Confira o histórico antes de repetir o lançamento. Verifique espaço livre e permissões da pasta.</p>",status=503)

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
                dados = {k:v[-1] for k,v in parse_qs(self.rfile.read(n).decode(),keep_blank_values=True,max_num_fields=4100).items()}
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
                pronta = banco_pronto(arquivo)
                if cadastro:
                    with TRAVA_SYNC:
                        atualizar_config_antiga(contas)
                    iniciar()
                    if contas.demo:
                        carregar_demonstracao()
                elif pronta:
                    iniciar()  # aplica migrações de versões anteriores
            finally:
                base_ativa.reset(contexto)
            return self.redirecionar('/' if cadastro or pronta else '/sincronizacao',token)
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
            if u.path != '/sincronizacao' and not (post and u.path.startswith('/sincronizacao/')) and not banco_pronto(base_ativa.get()):
                # Sessões antigas podem continuar válidas após o banco local ser removido.
                return self.redirecionar('/sincronizacao')
            if post and u.path.startswith('/sincronizacao/'):
                with TRAVA_SYNC:
                    return self.sync_post(u.path, dados)
            if u.path != '/sincronizacao':
                with banco() as con:
                    migrar = con.execute('PRAGMA user_version').fetchone()[0]!=VERSAO
                if migrar:
                    iniciar()
            exclusao = re.fullmatch(r'/excluir/(nota|motorista|placa|posto)/([1-9][0-9]{0,17})', u.path)
            if exclusao:
                return self.excluir(exclusao[1], int(exclusao[2]), dados if post else None)
            if not post and u.path=='/diagnostico':
                import cryptography
                with banco() as con:
                    esquema = con.execute('PRAGMA user_version').fetchone()[0]
                    linhas = list(con.execute('SELECT instante,operador,entidade,registro,acao,motivo FROM alteracoes ORDER BY id DESC LIMIT 100'))
                confirmado = 'Sem confirmação neste PC'
                sync = self.sync_service()
                if sync.config_file.is_file():
                    try:
                        confirmado = sync.load()._state().get('confirmado_em',confirmado)
                    except SyncError:
                        confirmado = 'Configuração indisponível neste perfil Windows'
                corpo = f'<h1>Diagnóstico local</h1><p>Versão 1.2.3 · esquema {esquema} · criptografia {esc(cryptography.__version__)} · última sincronização confirmada (UTC) {esc(confirmado)}</p>'
                corpo += '<h2>Últimas 100 alterações desta conta</h2><table><tr><th>Data UTC</th><th>Operador</th><th>Tipo</th><th>Registro</th><th>Ação</th><th>Motivo</th></tr>'
                corpo += ''.join('<tr>'+''.join('<td>'+esc(v)+'</td>' for v in r)+'</tr>' for r in linhas)+'</table>'
                return self.enviar(pagina('Diagnóstico',corpo))
            if post: return self.gravar_pagina(dados)
            return self.ler_pagina(u)
        finally:
            base_ativa.reset(contexto)
            usuario_ativo.reset(identidade)

    def excluir(self,tipo,ident,dados):
        nota = tipo == 'nota'
        tabela = 'notas' if nota else 'cadastros'
        condicao = 'id=?' if nota else 'id=? AND tipo=?'
        args = (ident,) if nota else (ident,tipo)
        volta = '/' if nota else '/cadastros/'+tipo
        with banco() as con:
            if dados is not None:
                con.execute('BEGIN IMMEDIATE')
            registro = con.execute(f'SELECT * FROM {tabela} WHERE {condicao}',args).fetchone()
            if registro is None:
                return self.send_error(404)
            versao = versao_nota(registro)
            if dados is not None:
                if versao != dados.get('versao'):
                    return self.enviar(pagina('Exclusão','<p>O registro mudou. Abra a confirmação novamente.</p>'),status=409)
                motivo=dados.get('motivo','').strip()
                if not 1 <= len(motivo) <= 200:
                    return self.enviar(pagina('Exclusão','<p>Informe o motivo da exclusão.</p>'),status=422)
                registrar_alteracao(con,tipo,registro,'excluir',motivo)
                if tipo=='motorista':
                    con.execute("UPDATE cadastros SET motorista_id=NULL WHERE tipo='placa' AND motorista_id=?", (ident,))
                con.execute(f'DELETE FROM {tabela} WHERE {condicao}',args)
            else:
                nome = (f"Nota #{ident} · {registro['placa']} · {date.fromisoformat(registro['data']):%d/%m/%Y}"
                        if nota else registro['nome'])
                aviso = ('Os itens desta nota também serão excluídos e as médias serão recalculadas.'
                         if nota else 'As notas já lançadas manterão os dados registrados.')
                corpo = (f'<h1>Excluir {esc(nome)}?</h1><p>{aviso}</p><form method="post">'
                         f'<input type="hidden" name="token" value="{usuario_ativo.get()["csrf"]}">'
                         f'<input type="hidden" name="versao" value="{versao}">'
                         f'<label>Motivo da exclusão<input name="motivo" required maxlength="200"></label><button>Confirmar exclusão</button> <a href="{volta}">Cancelar</a></form>')
                return self.enviar(pagina('Confirmar exclusão',corpo))
        return self.redirecionar(volta)

    def ler_pagina(self,u):
        if u.path == '/sincronizacao':
            message = parse_qs(u.query).get('resultado',[''])[-1]
            return self.enviar(self.sync_page(message=message))
        tipo=u.path.removeprefix('/cadastros/')
        if u.path=='/cadastros' or (u.path.startswith('/cadastros/') and tipo in TIPOS):
            return self.enviar(tela_cadastros(tipo if tipo in TIPOS else 'placa',{'id':parse_qs(u.query).get('id',[''])[0]}))
        f={k:v[-1] for k,v in parse_qs(u.query).items() if k in ('placa','modelo','de','ate','posto','motorista')}
        if u.path in ('/relatorios','/relatorios/a4','/relatorios/resumo','/relatorios/zap'):
            f['salvo'] = 'salvo' in parse_qs(u.query)
            f['indicador'] = parse_qs(u.query).get('indicador', ['consumo'])[-1]
            mes = parse_qs(u.query).get('mes', [date.today().isoformat()[:7]])[-1]
            try: return self.enviar(painel_mensal(f, mes, papel={'/relatorios/resumo':'resumo','/relatorios/a4':'conferencia','/relatorios/zap':'zap'}.get(u.path)))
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
        if u.path=='/novo':
            info = parse_qs(u.query)
            ultimo = info.get('data',[''])[0]
            try: ultimo = date.fromisoformat(ultimo).isoformat()
            except ValueError: ultimo = date.today().isoformat()
            return self.enviar(formulario({'data':ultimo,'continuar':'salvo' in info}))
        if u.path=='/estilo.css': return self.enviar((ROOT/'estilo.css').read_text(encoding='utf8'),'text/css')
        if u.path not in ('/','/csv'): return self.send_error(404)
        exportar_por_placa = u.path == "/csv" and parse_qs(u.query).get("origem") == ["relatorio"] and not f.get("placa")
        try: rows=consultar(f, por_placa=exportar_por_placa)
        except ValueError: return self.enviar(pagina('Consulta','<p>Confira o período informado.</p><a href="/">Voltar</a>'),status=422)
        if u.path=='/':
            pagina_n = parse_qs(u.query).get('pagina',['1'])[-1]
            pagina_n = int(pagina_n) if re.fullmatch('[0-9]{1,9}',pagina_n) else 1
            return self.enviar(relatorio(f,rows,'salvo' in parse_qs(u.query),pagina_n))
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
        if self.path=='/salvar':
            destino = '/novo?'+urlencode({'data':f['data']})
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
        atualizar_config_antiga(servidor.contas)
        if not demonstracao or servidor.contas.primeira():
            print('Código para autorizar cadastro de conta: '+servidor.contas.codigo,flush=True)
        PORT = servidor.server_port
        url=f'http://127.0.0.1:{PORT}'
        if demonstracao:
            url += '/relatorios?de=2026-11-01&ate=2026-11-30&indicador=gasto'
        print('Nodek Fleet em '+url,flush=True)
        if os.environ.get('FROTA_SEM_NAVEGADOR')!='1': webbrowser.open(url)
        servidor.serve_forever()
