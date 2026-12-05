from contextlib import closing
"""Teste local sem GitHub real nem dados pessoais."""
import base64
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from github_sync import GitHubSync, SyncError


class GitHubFalso:
    def __init__(self):
        self.files = {}
        self.logs = {}
        self.version = 0

    def request(self, sync, method, endpoint, body=None):
        repo = sync.config['repository']
        if not endpoint:
            return {'private':True}
        if endpoint.startswith('contents/'):
            path = endpoint[len('contents/'):]
            ref = None
            if '?ref=' in path:
                path, ref = path.split('?ref=', 1)
            key = repo, path
            if method == 'GET':
                if ref:
                    entry = next((e for e in self.logs.get(key, []) if e['sha'] == ref), None)
                    if not entry:
                        return None
                    raw = entry['raw']
                else:
                    raw = self.files.get(key)
                if raw is None:
                    return None
                return {'sha': hashlib.sha1(raw).hexdigest(), 'size': len(raw),
                        'encoding': 'base64', 'content': base64.b64encode(raw).decode()}
            if method == 'PUT':
                current = self.files.get(key)
                current_sha = hashlib.sha1(current).hexdigest() if current else None
                if body.get('sha') != current_sha:
                    raise SyncError('Conflito falso de versão.')
                raw = base64.b64decode(body['content'])
                self.files[key] = raw
                self.version += 1
                commit = hashlib.sha1(str(self.version).encode()).hexdigest()
                self.logs.setdefault(key, []).insert(0, dict(sha=commit, raw=raw,
                    title=body['message'], date='2026-11-29T20:00:00Z'))
                return {'content': {'sha': hashlib.sha1(raw).hexdigest()}}
        if endpoint.startswith('commits?'):
            from urllib.parse import parse_qs
            path = parse_qs(endpoint.split('?',1)[1])['path'][0]
            return [{'sha': e['sha'], 'commit': {'message': e['title'],
                    'committer': {'date': e['date']}}} for e in self.logs.get((repo,path),[])]
        raise AssertionError((method,endpoint))


def create_db(path, label):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as con, con:
        from esquema import preparar
        con.row_factory = sqlite3.Row
        preparar(con)
        inserir(con,label)


def inserir(con,label):
    con.execute("""INSERT INTO notas(data,placa,modelo,motorista,posto,km,diesel,valor,arla,valorarla,observacao,chave)
                   VALUES('2026-11-01','TES1234','',?,'',10000,1000,500,0,0,'',?)""",(label,label))



class BackupTeste(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.key = 'b0'*32
        self.api = GitHubFalso()
        fake = lambda obj, method, endpoint, body=None: self.api.request(obj, method, endpoint, body)
        p = patch.object(GitHubSync, '_github', fake)
        p.start()
        self.addCleanup(p.stop)
        self.a = self.new('trabalho','Trabalho')
        self.b = self.new('casa','Casa')

    def new(self, folder, device):
        root = Path(self.tmp.name)/folder
        db = root/'dados'/'frota.sqlite'
        create_db(db, folder)
        sync = GitHubSync(root,'minha-conta@exemplo.com',db)
        sync.save_config('Guilherme2846/FrotaGestor-Backups','github_pat_'+'X'*32,self.key,device)
        return sync

    def names(self, sync):
        with closing(sqlite3.connect(sync.db)) as con, con:
            return [x[0] for x in con.execute('SELECT motorista FROM notas ORDER BY id')]

    def add(self, sync, val):
        with closing(sqlite3.connect(sync.db)) as con, con:
            inserir(con,val)

    def test_ciclo_entre_dois_computadores_e_conflito(self):
        self.a.upload()
        self.assertTrue(self.b.status()['exists'])
        with self.assertRaisesRegex(SyncError,'versão'):
            self.b.upload()
        self.b.restore('latest')
        self.assertEqual(self.names(self.b),['trabalho'])
        self.add(self.b,'novo lançamento de casa')
        self.b.upload()
        self.add(self.a,'lançamento novo trabalho')
        with self.assertRaisesRegex(SyncError,'versão'):
            self.a.upload()
        self.a.restore('latest')
        self.assertEqual(self.names(self.a),['trabalho','novo lançamento de casa'])
        self.assertEqual(len(list((self.a.root/'dados'/'backup-antes-restaurar').glob('*.sqlite'))),1)
        self.assertTrue(self.a.status()['synced'])

    def test_manter_copia_local(self):
        self.a.upload()
        visto = self.b.status()['sha']
        self.add(self.a, 'nota remota nova')
        self.a.upload()
        with self.assertRaises(SyncError):
            self.b.upload(substituir_sha=visto)
        antes = self.b.status()
        self.add(self.b, 'nota local nova')
        self.b.upload(substituir_sha=antes['sha'])
        self.assertEqual(self.names(self.b), ['casa','nota local nova'])
        with self.assertRaises(SyncError):
            self.a.upload()
        self.a.restore('latest')
        self.assertEqual(self.names(self.a), self.names(self.b))
        self.a.restore(antes['history'][0]['sha'])
        self.assertEqual(self.names(self.a), ['trabalho','nota remota nova'])

    def test_historico_e_chave_errada(self):
        self.a.upload()
        self.add(self.a,'segunda nota')
        self.a.upload()
        self.assertEqual(len(self.a.status()['history']),2)
        old = self.a.status()['history'][-1]['sha']
        self.a.restore(old)
        self.assertEqual(self.names(self.a),['trabalho'])
        with self.assertRaisesRegex(SyncError,'versão'):
            self.a.upload()
        self.b.save_config('Guilherme2846/FrotaGestor-Backups','github_pat_'+'X'*32,'c1'*32,'Casa',confirmar_troca=True)
        # Outra chave localiza outro arquivo (por conta), sem expor backup anterior.
        self.assertFalse(self.b.status()['exists'])

    def test_arquivo_corrompido_nao_destroi_banco_local(self):
        self.a.upload()
        key = (self.a.config['repository'], self.a.remote_path)
        self.api.files[key] = b'FROTAGES1' + b'0'*55
        with self.assertRaises(SyncError):
            self.a.restore('latest')
        self.assertEqual(self.names(self.a),['trabalho'])

    def test_credenciais_ficam_fora_do_backup(self):
        self.a.upload()
        key = (self.a.config['repository'],self.a.remote_path)
        raw = self.api.files[key]
        self.assertNotIn(b'trabalho',raw)
        self.assertNotIn(b'github_pat',raw)
        self.assertEqual(json.loads(self.a.config_file.read_text())['device'],'Trabalho')


if __name__ == '__main__':
    unittest.main()

class SincronizacaoHTTPTeste(unittest.TestCase):
    def setUp(self):
        import app
        from contas import Contas
        self.app = app
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root/'dados'/'abastecimentos.sqlite'
        self.contas = Contas(self.db)
        p=patch.object(app, 'ROOT', self.root)
        p.start()
        self.addCleanup(p.stop)
        self.api=GitHubFalso()
        api=self.api
        p2=patch.object(GitHubSync, '_github', lambda self, method, endpoint, body=None: api.request(self,method,endpoint,body))
        p2.start()
        self.addCleanup(p2.stop)

    def request(self, path, cookie='', data=None):
        import io
        from http.client import HTTPResponse
        from types import SimpleNamespace
        from urllib.parse import urlencode
        from test_contas import BufferSocket, HandlerTeste
        blob=urlencode(data or {}).encode('utf8')
        verb='POST' if data is not None else 'GET'
        request=(f'{verb} {path} HTTP/1.0\r\nHost: 127.0.0.1:{self.app.PORT}\r\nCookie: {cookie}\r\nContent-Length: {len(blob)}\r\n\r\n').encode()+blob
        sock=BufferSocket(request)
        HandlerTeste(sock, ('127.0.0.1',12345), SimpleNamespace(contas=self.contas))
        response=HTTPResponse(BufferSocket(sock.saida.getvalue()))
        response.begin()
        return response.status,response.headers,response.read()

    def test_tela_configuracao_envio_restauracao_protegidos(self):
        import re
        status,_,_=self.request('/sincronizacao')
        self.assertEqual(status,303)
        data={'email':'eu@exemplo.com','senha':'senha longa para o teste',
              'confirmacao':'senha longa para o teste','codigo':self.contas.codigo,
              'token':self.contas.form_token}
        status,headers,_=self.request('/criar-conta',data=data)
        self.assertEqual(status,303)
        cookie=headers['Set-Cookie'].split(';')[0]
        status,_,html=self.request('/sincronizacao',cookie)
        self.assertEqual(status,200)
        self.assertIn(b'Gerar chave nova',html)
        csrf=re.search(rb'name="token" value="([^"]+)"',html)[1].decode()
        cfg={'token':csrf, 'repository':'Guilherme2846/FrotaGestor-Backups',
             'github_token':'github_pat_'+'X'*32,'key':'a7'*32, 'device':'Trabalho'}
        status,_,_=self.request('/sincronizacao/configurar',cookie,cfg)
        self.assertEqual(status,303)
        status,_,html=self.request('/sincronizacao',cookie)
        self.assertEqual(status,200)
        self.assertIn(b'Enviar backup para GitHub',html)
        self.assertNotIn(('github_pat_'+'X'*32).encode(),html)
        status,_,_=self.request('/sincronizacao/enviar',cookie, {'token':'errado'})
        self.assertEqual(status,403)
        status,_,_=self.request('/sincronizacao/enviar',cookie, {'token':csrf})
        self.assertEqual(status,303)
        status,_,html=self.request('/sincronizacao',cookie)
        self.assertIn(b'Restaurar backup selecionado',html)
        status,_,_=self.request('/sincronizacao/restaurar',cookie, {'token':csrf, 'ref':'latest'})
        self.assertEqual(status,422)
        status,_,_=self.request('/sincronizacao/restaurar',cookie, {'token':csrf, 'ref':'latest', 'confirmar':'SIM'})
        self.assertEqual(status,303)

class RecuperacaoBaseExcluidaTeste(unittest.TestCase):
    def setUp(self):
        import app
        from contas import Contas
        self.app = app
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root/'dados'/'abastecimentos.sqlite'
        self.contas = Contas(self.db)
        p = patch.object(app, 'ROOT', self.root)
        p.start(); self.addCleanup(p.stop)
        api = GitHubFalso()
        p2 = patch.object(GitHubSync, '_github', lambda sync, method, endpoint, body=None: api.request(sync, method, endpoint, body))
        p2.start(); self.addCleanup(p2.stop)
        self.api = api

    def request(self, path, cookie='', data=None):
        import io
        from http.client import HTTPResponse
        from types import SimpleNamespace
        from urllib.parse import urlencode
        from test_contas import BufferSocket, HandlerTeste
        payload = urlencode(data or {}).encode('utf8')
        method = 'POST' if data is not None else 'GET'
        raw = (f'{method} {path} HTTP/1.0\r\nHost: 127.0.0.1:{self.app.PORT}\r\nCookie: {cookie}\r\nContent-Length: {len(payload)}\r\n\r\n').encode() + payload
        sock = BufferSocket(raw)
        HandlerTeste(sock, ('127.0.0.1', 12345), SimpleNamespace(contas=self.contas))
        reply = HTTPResponse(BufferSocket(sock.saida.getvalue()))
        reply.begin()
        return reply.status, reply.headers, reply.read()

    def test_reabrir_quando_banco_foi_excluido(self):
        import re
        user = {'email':'teste@local.test','senha':'uma senha muito longa valida',
                'confirmacao':'uma senha muito longa valida',
                'codigo':self.contas.codigo,'token':self.contas.form_token}
        code, headers, _ = self.request('/criar-conta', data=user)
        self.assertEqual(code, 303)
        cookie = headers['Set-Cookie'].split(';')[0]
        _,_,page = self.request('/sincronizacao',cookie)
        csrf = re.search(rb'name="token" value="([^"]+)"',page)[1].decode()
        config={'token':csrf,'repository':'Guilherme2846/FrotaGestor-Backups',
                'github_token':'github_pat_'+'X'*32,'key':'a7'*32,'device':'Trabalho'}
        self.assertEqual(self.request('/sincronizacao/configurar',cookie,config)[0],303)
        # adiciona dado real ao banco da conta
        path = self.root/'dados'/'abastecimentos.sqlite'
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("INSERT INTO notas(data,placa,modelo,motorista,posto,km,diesel,valor,arla,valorarla,observacao,chave) VALUES ('2026-11-29','TES1234','','Pessoa A','',100000,200000,120000,0,0,'','rec1')")
        self.assertEqual(self.request('/sincronizacao/enviar',cookie,{'token':csrf})[0],303)
        # apaga o banco local, mas mantém login e configuração
        path.unlink()
        code,headers,_=self.request('/',cookie)
        self.assertEqual(code,303)
        self.assertEqual(headers['Location'],'/sincronizacao')
        self.assertFalse(path.exists(),'Navegar não pode criar banco vazio')
        code,_,page=self.request('/sincronizacao',cookie)
        self.assertEqual(code,200)
        self.assertIn(b'Restaurar backup selecionado',page)
        self.assertNotIn(b'Enviar backup para GitHub',page)
        # envio direto também é recusado
        self.assertEqual(self.request('/sincronizacao/enviar',cookie,{'token':csrf})[0],422)
        self.assertEqual(self.request('/sincronizacao/restaurar',cookie,{'token':csrf,'ref':'latest','confirmar':'SIM'})[0],303)
        code,_,page=self.request('/',cookie)
        self.assertEqual(code,200)
        self.assertIn(b'Pessoa A',page)

    def test_arquivo_sqlite_vazio_apos_erro_tambem_recupera(self):
        s=GitHubSync(self.root,'eu@local.test',self.db)
        s.save_config('Guilherme2846/FrotaGestor-Backups','github_pat_'+'X'*32,'f1'*32,'Trabalho')
        create_db(self.db,'anterior')
        s.upload()
        self.db.write_bytes(b'')
        self.assertFalse(s.status()['local_ready'])
        self.assertRaisesRegex(SyncError,'ausente',s.upload)
        s.restore('latest')
        with closing(sqlite3.connect(self.db)) as conn, conn:
            self.assertEqual(conn.execute('SELECT motorista FROM notas').fetchone()[0], 'anterior')
        self.assertEqual(len(list((self.root/'dados'/'backup-antes-restaurar').glob('*.sqlite'))),1)
