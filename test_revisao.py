import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from unittest.mock import patch

import app
from github_sync import GitHubSync, SyncError, migrar_config_legada
from test_github_sync import GitHubFalso, create_db, inserir


class IndicadoresTeste(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.db = Path(pasta.name)/'base.sqlite'
        ctx = app.base_ativa.set(self.db)
        self.addCleanup(app.base_ativa.reset,ctx)
        ctx = app.usuario_ativo.set({'email':'teste@local.test','csrf':'teste'})
        self.addCleanup(app.usuario_ativo.reset,ctx)
        app.iniciar()

    def nota(self,dia,km,litros,pessoa='A',**extras):
        with app.banco() as con:
            chave=str(con.execute('SELECT COUNT(*) FROM notas').fetchone()[0])
        f=dict(data=dia,km=str(km),diesel=str(litros),valor=str(litros*6),placa='ABC1234',
               motorista=pessoa,modelo='Modelo A',posto='Posto A',observacao='',arla='',valorarla='',chave=chave)
        app.gravar(dict(f,**extras))

    def test_modelo_atual_em_notas_antigas(self):
        self.nota('2026-11-01',100000,200,modelo='FH')
        self.assertEqual(app.opcoes('modelo'),['FH'])
        app.salvar_cadastro('placa',dict(nome='ABC1234',detalhe='FH'))
        cadastro=app.registros('placa')[0]
        app.salvar_cadastro('placa',dict(id=cadastro['id'],nome='ABC1234',detalhe='FH380',
            motivo='Completar modelo',versao=app.versao_nota(cadastro)))
        self.nota('2026-11-02',100500,200,modelo='FH380')
        self.assertEqual(app.opcoes('modelo'),['FH380'])
        self.assertEqual(app.consultar({'modelo':'FH'}),[])
        rows=app.consultar({'modelo':'fh380'})
        self.assertEqual([app.linha(r)[2] for r in rows],['FH380','FH380'])
        self.assertEqual(app.media_diesel(rows),2.5)
        for tipo in ['resumo','conferencia']:
            doc=app.documento_periodo(rows,{},date(2026,11,1),date(2026,11,30),tipo)
            self.assertIn('FH380',doc)
            self.assertNotIn('FH, FH380',doc)
        with app.banco() as con:
            self.assertEqual(con.execute('SELECT modelo FROM notas WHERE id=1').fetchone()[0],'FH')
            con.execute("UPDATE cadastros SET detalhe='  ' WHERE tipo='placa'")
        self.assertEqual(app.consultar({},True)[0]['modelo'],'FH')

    def test_parcial_entre_meses_e_saidas(self):
        self.nota('2026-10-29',100000,200)
        self.nota('2026-10-30',100300,50,parcial=True)
        self.assertIn('aguardando',app.consultar({})[0]['situacao'])
        self.nota('2026-11-01',100400,0,arla='10',valorarla='30')
        self.nota('2026-11-02',100800,270,'B')
        f=dict(de='2026-11-02',ate='2026-11-02',motorista='B')
        rows=app.consultar(f)
        self.assertEqual(app.media_diesel(rows),2.5)
        self.assertEqual(app.preco_produto(rows),6)
        self.assertEqual(app.cobertura(rows),(1,800,2.4,2.4375))
        self.assertTrue(rows[0]['misto'])
        self.assertEqual(app.linha(rows[0])[10],'2,500')
        self.assertIn('2,500',app.relatorio(f,rows))
        for tipo in ('resumo','conferencia','zap'):
            with self.subTest(tipo=tipo):
                doc=app.documento_periodo(rows,f,date(2026,11,2),date(2026,11,2),tipo)
                self.assertIn('2,50',doc)
                self.assertIn('motorista',doc.lower())
        self.assertIn('2,500',app.painel_mensal(dict(f,indicador='consumo'),'2026-11'))

    def test_complemento_mesmo_km_e_reinicio(self):
        for km,l in [(100000,200),(100400,150),(100400,10),(100800,160)]:
            self.nota('2026-11-01',km,l)
        self.assertEqual(app.media_diesel(app.consultar({})),2.5)
        self.nota('2026-11-01',12,200,reinicio=True)
        self.nota('2026-11-01',212,100)
        rows=app.consultar({},True)
        self.assertEqual([r['km']//100 for r in rows], [100000,100400,100400,100800,12,212])
        self.assertIsNone(rows[-2]['distancia'])
        self.assertEqual(app.media_diesel(rows[-1:]),2)

    def test_auditoria_e_conflito(self):
        app.salvar_cadastro('posto',{'nome':'A'})
        r=app.registros('posto')[0]
        f=dict(id=r['id'],nome='B',versao=app.versao_nota(r),motivo='Correção de nome')
        app.salvar_cadastro('posto',f)
        with self.assertRaises(ValueError):
            app.salvar_cadastro('posto',dict(f,nome='C'))
        with app.banco() as con:
            r=con.execute('SELECT * FROM alteracoes').fetchone()
            self.assertEqual(json.loads(r['anterior'])['nome'],'A')
            self.assertEqual(r['operador'],'teste@local.test')


class ProtecaoTeste(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.db=self.root/'base.sqlite'
        create_db(self.db,'original')
        self.sync=GitHubSync(self.root,'a@test.local',self.db)
        self.config=dict(repo='empresa/backup',token='github_pat_'+'x'*32,key='a1'*32,device='Casa')
        self.sync.save_config(**self.config)
        self.api=GitHubFalso()
        mock=patch.object(GitHubSync,'_github',lambda sync,m,e,b=None:self.api.request(sync,m,e,b))
        mock.start()
        self.addCleanup(mock.stop)

    def test_segregacao_troca_e_migracao(self):
        self.assertNotIn(self.config['key'],self.sync.config_file.read_text())
        self.assertNotIn(self.config['token'],self.sync.config_file.read_text())
        b=GitHubSync(self.root,'b@test.local',self.root/'b.sqlite')
        self.assertRaises(SyncError,b.load)
        self.assertRaises(SyncError,self.sync.save_config,**dict(self.config,key='b2'*32))
        from contas import Contas
        contas=Contas(self.root/'dados'/'abastecimentos.sqlite')
        contas.autenticar({'email':b.email,'senha':'senha comprida para testes','confirmacao':'senha comprida para testes','codigo':contas.codigo},'127.0.0.1',True)
        antigo=self.root/'github_backup.local.json'
        antigo.write_text(json.dumps(dict(repository='empresa/backup',token=self.config['token'],key=self.config['key'],device='Casa')))
        migrar_config_legada(self.root,contas)
        self.assertFalse(antigo.exists())
        b.save_config(**dict(self.config,key='b2'*32),confirmar_troca=True)
        self.assertEqual(self.sync.load().config['key'],self.config['key'])

    def test_recusa_repositorio_publico(self):
        with patch.object(self.sync,'_github',return_value={'private':False}):
            self.assertRaisesRegex(SyncError,'privado',self.sync.upload)
        self.assertEqual(self.api.files,{})

    def test_edicao_durante_transferencia(self):
        self.sync.upload()
        entrou,prosseguir=threading.Event(),threading.Event()
        original=self.sync._blob
        def lento(d):
            entrou.set()
            if not prosseguir.wait(5):
                raise RuntimeError('Tempo esgotado')
            return original(d)
        from concurrent.futures import ThreadPoolExecutor
        with patch.object(self.sync,'_blob',lento), ThreadPoolExecutor(1) as pool:
            futuro=pool.submit(self.sync.restore,'latest')
            self.assertTrue(entrou.wait(3))
            with app.DB_ACCESS_LOCK,closing(sqlite3.connect(self.db)) as con,con:
                inserir(con,'nova')
            prosseguir.set()
            with self.assertRaisesRegex(SyncError,'alteração local'):
                futuro.result(timeout=5)
        with closing(sqlite3.connect(self.db)) as con:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM notas').fetchone()[0],2)

    def test_restore_rejeita_esquema_e_preserva_base(self):
        self.sync.upload()
        destino=self.sync.config['repository'],self.sync.remote_path
        for sql in ('PRAGMA user_version=999','ALTER TABLE notas RENAME COLUMN km TO outro','UPDATE notas SET itens="{}"'):
            with self.subTest(sql=sql), tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)/'temp.sqlite'
                create_db(p,'invalido')
                with closing(sqlite3.connect(p)) as con,con:
                    con.execute(sql)
                self.api.files[destino]=self.sync._encrypt(p.read_bytes())
                antes=self.db.read_bytes()
                self.assertRaises(SyncError,self.sync.restore,'latest')
                self.assertEqual(self.db.read_bytes(),antes)
    def test_restore_legado_sem_auditoria(self):
        self.sync.upload()
        p=self.root/'antigo.sqlite'
        create_db(p,'base antiga')
        with closing(sqlite3.connect(p)) as con,con:
            con.execute('DROP TABLE alteracoes')
            con.execute('PRAGMA user_version=0')
        self.api.files[self.sync.config['repository'],self.sync.remote_path]=self.sync._encrypt(p.read_bytes())
        self.sync.restore('latest')
        with closing(sqlite3.connect(self.db)) as con:
            self.assertEqual(con.execute('SELECT motorista FROM notas').fetchone()[0],'base antiga')
            self.assertEqual(con.execute('PRAGMA user_version').fetchone()[0],app.VERSAO)
            self.assertEqual(con.execute('SELECT COUNT(*) FROM alteracoes').fetchone()[0],0)
