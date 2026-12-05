"""Testes de isolamento com requisições HTTP e arquivos SQLite temporários."""
import io
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from http.client import HTTPResponse
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode

import app
from contas import Contas


class BufferSocket:
    def __init__(self, dados):
        self.entrada = io.BytesIO(dados)
        self.saida = io.BytesIO()

    def makefile(self, *args):
        return self.entrada

    def sendall(self, dados):
        self.saida.write(dados)


class HandlerTeste(app.Handler):
    def log_message(self, *args):
        pass


class ContasTeste(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        from unittest.mock import patch
        contexto = patch.object(app,'ROOT',Path(pasta.name))
        contexto.start()
        self.addCleanup(contexto.stop)
        legado = Path(pasta.name)/'abastecimentos.sqlite'
        self.contas = Contas(legado)
        self.senha = 'senha para teste temporário'

    def requisicao(self, rota, cookie='', dados=None, origem=None):
        corpo = urlencode(dados or {}).encode()
        metodo = 'POST' if dados is not None else 'GET'
        cab_origem = f'Origin: {origem}\r\n' if origem is not None else ''
        pedido = (f'{metodo} {rota} HTTP/1.0\r\nHost: 127.0.0.1:{app.PORT}\r\nCookie: {cookie}\r\n'
                  f'{cab_origem}Content-Length: {len(corpo)}\r\n\r\n').encode()+corpo
        sock = BufferSocket(pedido)
        HandlerTeste(sock, ('127.0.0.1',12345), SimpleNamespace(contas=self.contas))
        resposta = HTTPResponse(BufferSocket(sock.saida.getvalue()))
        resposta.begin()
        return resposta.status, resposta.headers, resposta.read()

    def conta(self, email, codigo=''):
        dados = dict(email=email,senha=self.senha,confirmacao=self.senha,codigo=codigo,token=self.contas.form_token)
        status, cab, _ = self.requisicao('/criar-conta',dados=dados)
        self.assertEqual(status,303)
        cookie = cab['Set-Cookie'].split(';')[0]
        _,_,pagina = self.requisicao('/novo',cookie)
        return cookie,re.search(rb'name="token" value="([^"]+)',pagina)[1].decode()

    def test_edicao_exclusao_e_diagnostico(self):
        cookie,token=self.conta('a@d.test',self.contas.codigo)
        f=dict(token=token,data='2026-11-01',placa='TES1234',km='1500',diesel='10',valor='60',arla='',valorarla='',motorista='A',modelo='',posto='',observacao='',chave='teste')
        self.assertEqual(self.requisicao('/salvar',cookie,f)[0],303)
        def versao(path):
            return re.search(rb'name="versao" value="([^"]+)',self.requisicao(path,cookie)[2])[1].decode()
        self.assertEqual(self.requisicao('/editar/1',cookie,dict(f,versao=versao('/editar/1'),valor='70',motivo='Valor da nota'))[0],303)
        self.assertEqual(self.requisicao('/excluir/nota/1',cookie,dict(token=token,versao=versao('/excluir/nota/1'),motivo='Nota cancelada'))[0],303)
        status,_,html=self.requisicao('/diagnostico',cookie)
        self.assertEqual(status,200)
        self.assertIn(b'Valor da nota',html)
        self.assertIn(b'Nota cancelada',html)
        self.assertNotIn(b'TES1234',self.requisicao('/csv',cookie)[2])

    def test_isolamento_e_legado(self):
        for url in ('/', '/csv','/backup','/cadastros','/relatorios/a4','/editar/1'):
            self.assertEqual(self.requisicao(url)[0],303)
        self.assertEqual(self.requisicao('/criar-conta',dados=dict(email='a@d.test',senha=self.senha,confirmacao=self.senha,token=self.contas.form_token))[0],422)
        ctx=app.base_ativa.set(self.contas.legado)
        try:
            app.iniciar()
            nota=dict(data='2026-11-01',placa='TES1234',km='1500',diesel='10',valor='60',arla='',valorarla='',motorista='Pessoa A',modelo='',posto='',observacao='',chave='nota-A',salvar_motorista='1')
            app.gravar(nota)
        finally:
            app.base_ativa.reset(ctx)
        a,csrf_a=self.conta('a@d.test',self.contas.codigo)
        b,csrf_b=self.conta('b@d.test',self.contas.codigo)
        for url in ('/','/csv','/cadastros/motorista','/relatorios/a4?mes=2026-11'):
            self.assertIn(b'Pessoa A',self.requisicao(url,a)[2])
            self.assertNotIn(b'Pessoa A',self.requisicao(url,b)[2])
        self.assertEqual(self.requisicao('/editar/1',b)[0],404)
        self.assertEqual(self.requisicao('/editar/1',b,dict(nota,token=csrf_a))[0],403)
        self.assertEqual(self.requisicao('/salvar',b,dict(nota,token=csrf_b,motorista='Pessoa B'))[0],303)
        self.assertNotIn(b'Pessoa B',self.requisicao('/csv',a)[2])
        for cookie,pessoa in [(a,'Pessoa A'),(b,'Pessoa B')]:
            destino=self.contas.arquivo.parent/'restaurado.sqlite'
            destino.write_bytes(self.requisicao('/backup',cookie)[2])
            with closing(sqlite3.connect(destino)) as con:
                self.assertEqual(con.execute('select motorista from notas').fetchall(),[(pessoa,)])
                self.assertFalse(con.execute("select 1 from sqlite_master where name='contas'").fetchone())
        self.assertEqual(self.requisicao('/sair',a,dict(token=csrf_a))[0],303)
        self.assertEqual(self.requisicao('/csv',a)[0],303)
        self.assertEqual(self.requisicao('/csv',b)[0],200)
        with closing(self.contas.conectar()) as con:
            con.execute('update sessoes set atividade=0');con.commit()
        self.assertEqual(self.requisicao('/backup',b)[0],303)

    def test_formulario_reaberto(self):
        _, cab, pagina = self.requisicao('/criar-conta')
        self.assertEqual(cab['Referrer-Policy'],'same-origin')
        antigo = self.contas.form_token
        self.contas = Contas(self.contas.legado)
        dados = dict(email='a@d.test',senha=self.senha,confirmacao=self.senha,codigo=self.contas.codigo,token=antigo)
        origem = f'http://127.0.0.1:{app.PORT}'
        status, _, pagina = self.requisicao('/criar-conta',dados=dados,origem=origem)
        self.assertEqual(status,422)
        self.assertIn(self.contas.form_token.encode(),pagina)
        self.assertNotIn(self.senha.encode(),pagina)
        dados['token']=self.contas.form_token
        for bloqueada in ('null','https://example.org'):
            self.assertEqual(self.requisicao('/criar-conta',dados=dados,origem=bloqueada)[0],403)
        self.assertTrue(self.contas.primeira())
        self.assertEqual(self.requisicao('/criar-conta',dados=dados,origem=origem)[0],303)

    def test_senha_e_limite(self):
        self.conta('teste@d.test',self.contas.codigo)
        f=dict(email='teste@d.test',senha=self.senha,token=self.contas.form_token)
        self.assertEqual(self.requisicao('/login',dados=f)[0],303)
        for _ in range(10):
            self.assertIn(b'incorretos',self.requisicao('/login',dados=dict(f,senha='errada'))[2])
        self.assertIn(b'Muitas tentativas',self.requisicao('/login',dados=f)[2])


if __name__=='__main__':
    unittest.main()
