"""Contas da instalação local. O banco de identidade é separado dos bancos de frota."""
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from contextlib import closing
from http.cookies import CookieError, SimpleCookie

ITERACOES = 600_000
INATIVIDADE = 30 * 60
DURACAO = 12 * 3600


class Contas:
    def __init__(self, legado, demo=False):
        self.legado = legado
        self.demo = demo
        legado.parent.mkdir(parents=True, exist_ok=True)
        self.arquivo = legado.parent / ('contas-demo.sqlite' if demo else 'contas.sqlite')
        self.codigo = secrets.token_urlsafe(12)
        self.form_token = secrets.token_urlsafe(32)
        with closing(self.conectar()) as con:
            con.executescript("""
                CREATE TABLE IF NOT EXISTS contas(
                    id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, salt BLOB NOT NULL,
                    senha BLOB NOT NULL, rodadas INTEGER NOT NULL, base TEXT NOT NULL UNIQUE);
                CREATE TABLE IF NOT EXISTS sessoes(
                    chave TEXT PRIMARY KEY, conta INTEGER NOT NULL REFERENCES contas(id),
                    criada INTEGER NOT NULL, atividade INTEGER NOT NULL, csrf TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tentativas(
                    grupo TEXT PRIMARY KEY, inicio INTEGER NOT NULL, quantidade INTEGER NOT NULL);
            """)

    def conectar(self):
        con = sqlite3.connect(self.arquivo, timeout=15)
        con.row_factory = sqlite3.Row
        return con

    def primeira(self):
        with closing(self.conectar()) as con:
            return not con.execute('SELECT 1 FROM contas LIMIT 1').fetchone()

    def limitar(self, email, ip):
        agora = int(time.time())
        with closing(self.conectar()) as con, con:
            con.execute('BEGIN IMMEDIATE')
            con.execute('DELETE FROM tentativas WHERE inicio<=?', (agora-600,))
            grupos = [('ip:'+ip,60), ('email:'+email,10)]
            for grupo, limite in grupos:
                linha = con.execute('SELECT quantidade FROM tentativas WHERE grupo=?',(grupo,)).fetchone()
                if linha and linha[0]>=limite:
                    raise ValueError('Muitas tentativas. Aguarde dez minutos e tente novamente.')
            for grupo, _ in grupos:
                con.execute('INSERT INTO tentativas VALUES(?,?,1) ON CONFLICT(grupo) DO UPDATE SET quantidade=quantidade+1',(grupo,agora))

    def autenticar(self, dados, ip, cadastro):
        email = dados.get('email','').strip().casefold()
        senha = dados.get('senha','')
        self.limitar(email[:254],ip)
        if len(senha)>256 or len(email)>254:
            raise ValueError('Confira o tamanho do e-mail e da senha.')
        with closing(self.conectar()) as con, con:
            if cadastro:
                if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',email):
                    raise ValueError('Informe um endereço de e-mail válido.')
                if len(senha.strip())<15 or senha!=dados.get('confirmacao'):
                    raise ValueError('Use uma senha com pelo menos 15 caracteres e repita-a na confirmação.')
                con.execute('BEGIN IMMEDIATE')
                primeiro = not con.execute('SELECT 1 FROM contas LIMIT 1').fetchone()
                if (primeiro or not self.demo) and not hmac.compare_digest(self.codigo.encode(),dados.get('codigo','').encode()):
                    raise ValueError('Confira o código exibido na janela do Nodek Fleet.')
                base = self.legado.name if primeiro else ('demo-' if self.demo else 'frota-')+secrets.token_hex(16)+'.sqlite'
                salt = secrets.token_bytes(16)
                hash_senha = hashlib.pbkdf2_hmac('sha256',senha.encode(),salt,ITERACOES)
                try:
                    uid = con.execute('INSERT INTO contas(email,salt,senha,rodadas,base) VALUES(?,?,?,?,?)',
                                      (email,salt,hash_senha,ITERACOES,base)).lastrowid
                except sqlite3.IntegrityError:
                    raise ValueError('Não foi possível criar a conta com esses dados.') from None
            else:
                linha = con.execute('SELECT * FROM contas WHERE email=?',(email,)).fetchone()
                tentativa = hashlib.pbkdf2_hmac('sha256',senha.encode(),linha['salt'] if linha else bytes(16),
                                                   linha['rodadas'] if linha else ITERACOES)
                if not hmac.compare_digest(tentativa,linha['senha'] if linha else bytes(32)) or not linha:
                    raise ValueError('E-mail ou senha incorretos.')
                uid, base = linha['id'], linha['base']
            agora = int(time.time())
            con.execute('DELETE FROM sessoes WHERE criada<=? OR atividade<=?',(agora-DURACAO,agora-INATIVIDADE))
            token = secrets.token_urlsafe(32)
            con.execute('INSERT INTO sessoes VALUES(?,?,?,?,?)',(self.digest(token),uid,agora,agora,secrets.token_urlsafe(32)))
            con.execute('DELETE FROM tentativas WHERE grupo=?',('email:'+email,))
        return token,self.legado.parent/base

    @staticmethod
    def digest(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def sessao(self, cookie, nome):
        jar = SimpleCookie()
        try:
            jar.load(cookie)
        except CookieError:
            return None
        if nome not in jar:
            return None
        chave = self.digest(jar[nome].value)
        agora = int(time.time())
        with closing(self.conectar()) as con, con:
            linha = con.execute("""SELECT s.chave,s.csrf,c.base,c.email,s.atividade FROM sessoes s
                JOIN contas c ON c.id=s.conta WHERE s.chave=? AND s.criada>? AND s.atividade>?""",
                (chave,agora-DURACAO,agora-INATIVIDADE)).fetchone()
            if linha and linha['atividade']<agora:
                con.execute('UPDATE sessoes SET atividade=? WHERE chave=?',(agora,chave))
            return linha

    def sair(self, chave):
        with closing(self.conectar()) as con, con:
            con.execute('DELETE FROM sessoes WHERE chave=?',(chave,))
