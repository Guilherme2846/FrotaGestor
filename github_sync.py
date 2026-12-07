"""Backup por conta para um repositório PRIVADO do GitHub; nunca hospeda o app.

A mesma chave, repositório e e-mail geram o mesmo caminho remoto em dois PCs.
Apenas o banco SQLite da frota é sincronizado; contas/senhas ficam locais.
"""
from __future__ import annotations

import base64
import cofre
from esquema import validar_recuperacao
from threading import RLock
import gzip
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

MAX_BACKUP = 25 * 1024 * 1024
MAX_DB = 100 * 1024 * 1024
MAGIC = b'FROTAGES1'
CONFIG_NAME = 'github_backup.local.json'


class SyncError(Exception):
    """Erro exibível no Nodek Fleet, sem divulgar token ou chave."""


def banco_pronto(caminho: Path) -> bool:
    """Checa esquema SQLite sem criar um arquivo vazio por acidente."""
    caminho = Path(caminho)
    try:
        if not caminho.is_file() or caminho.stat().st_size == 0:
            return False
        with closing(sqlite3.connect(caminho.resolve().as_uri() + '?mode=ro', uri=True, timeout=10)) as con:
            tabelas = {r[0] for r in con.execute('SELECT name FROM sqlite_master WHERE type="table"')}
            return {'notas', 'cadastros'} <= tabelas
    except (sqlite3.Error, OSError, ValueError):
        return False


def _chave(valor):
    if not re.fullmatch(r'[0-9a-fA-F]{64}', valor or ''):
        raise SyncError('A chave de criptografia precisa ter 64 caracteres hexadecimais.')
    return bytes.fromhex(valor)


def _validar_config(config):
    repo = config.get('repository', '').strip()
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo):
        raise SyncError('Repositório inválido. Use usuario/repositorio.')
    token = config.get('token', '').strip()
    if not (token.startswith(('github_pat_', 'ghp_')) and 20 <= len(token) <= 300):
        raise SyncError('Informe o token do GitHub. Ele não será exibido novamente na tela.')
    _chave(config.get('key', ''))
    device = config.get('device', '').strip()
    if not device or len(device) > 40 or not re.fullmatch(r'[\wÀ-ÿ .-]+', device):
        raise SyncError('Informe o nome deste computador (até 40 caracteres).')
    return dict(repository=repo, token=token, key=config['key'].lower(), device=device)


TRAVA_BANCO = RLock()
TRAVA_SYNC = RLock()

class GitHubSync:
    def __init__(self, root: Path, email: str, db: Path, demo: bool = False):
        self.root = Path(root)
        self.db = Path(db)
        self.demo = demo
        self.email = email.strip().casefold()
        self.config_file = self.root / 'dados' / 'config-backup' / (hashlib.sha256(self.email.encode()).hexdigest()+'.json')
        self.config = None
        self.remote_path = None
        self.state_file = None

    def load(self):
        if self.demo:
            raise SyncError('A sincronização com GitHub está desativada na demonstração.')
        if not self.config_file.is_file():
            raise SyncError('Configure primeiro o GitHub nesta instalação.')
        try:
            data = json.loads(self.config_file.read_text(encoding='utf-8'))
            self.config = _validar_config(dict(data, **json.loads(cofre.abrir(data['protegido']))))
        except (ValueError, OSError, TypeError, KeyError) as e:
            raise SyncError('Configuração do GitHub ausente ou inválida.') from e
        key = _chave(self.config['key'])
        ident = hmac.new(key, ('frotagestor:' + self.email).encode('utf-8'), hashlib.sha256).hexdigest()[:40]
        self.remote_path = f'backups/{ident}.fgb'
        self.state_file = self.root / 'dados' / f'sync-{ident}.json'
        return self

    def save_config(self, repo, token, key, device, confirmar_troca=False):
        if self.demo:
            raise SyncError('Backup indisponível na demonstração.')
        anterior = self.load().config if self.config_file.exists() else {}
        config = _validar_config(dict(repository=repo, token=token.strip() or anterior.get('token',''),
                    key=key.strip() or anterior.get('key',''), device=device))
        troca = anterior and (anterior['key'] != config['key'] or anterior['repository'].casefold()!=repo.strip().casefold())
        if troca and not confirmar_troca:
            raise SyncError('Confirme a troca da chave ou do repositório. Guarde a chave anterior para recuperar as versões antigas.')
        try:
            protegido = cofre.selar(json.dumps({k:config[k] for k in ('token','key')}))
            if troca:
                self._write_json(self.config_file.with_suffix('.'+secrets.token_hex(8)+'.anterior.json'),
                                 json.loads(self.config_file.read_text(encoding='utf8')))
            self._write_json(self.config_file, dict(repository=config['repository'],device=config['device'],protegido=protegido))
        except OSError as e:
            raise SyncError('Não foi possível salvar a configuração neste computador. Verifique as permissões da pasta.') from e
        self.load()

    @staticmethod
    def _write_json(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, prefix='.tmp-sync-', delete=False) as t:
            tmp = Path(t.name)
            json.dump(data, t, ensure_ascii=False)
            t.flush()
            os.fsync(t.fileno())
        try:
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def _github(self, method, endpoint, body=None):
        url = 'https://api.github.com/repos/' + self.config['repository']  + ('/' + endpoint if endpoint else '')
        headers = {'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28',
                   'Authorization': 'Bearer ' + self.config['token'], 'User-Agent': 'Nodek-Fleet-Local-Backup'}
        if body is not None:
            body = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = Request(url, data=body, method=method, headers=headers)
        try:
            with urlopen(req, timeout=35) as response:
                raw = response.read(50 * 1024 * 1024)
                return json.loads(raw) if raw else None
        except HTTPError as e:
            if e.code == 404:
                return None
            if e.code in (401, 403):
                raise SyncError('O GitHub recusou o acesso. Confira o token, as permissões e o repositório privado.') from e
            if e.code == 409:
                raise SyncError('O GitHub detectou um conflito de edição. Consulte a versão mais recente antes de enviar novamente.') from e
            if e.code in (413, 422):
                raise SyncError('O GitHub recusou o arquivo ou a versão do backup. Confira o tamanho e atualize a página.') from e
            raise SyncError(f'O GitHub respondeu com erro HTTP {e.code}.') from e
        except (URLError, TimeoutError, OSError) as e:
            raise SyncError('Não foi possível conectar ao GitHub. Verifique a internet e tente novamente.') from e
        except (ValueError, UnicodeError) as e:
            raise SyncError('Resposta inválida do GitHub. Tente novamente.') from e

    def _content(self, ref=None):
        endpoint = 'contents/' + self.remote_path
        if ref:
            if not re.fullmatch(r'[0-9a-f]{40}', ref):
                raise SyncError('Identificador da versão inválido.')
            endpoint += '?' + urlencode({'ref': ref})
        return self._github('GET', endpoint)

    def _blob(self, data):
        if not data:
            raise SyncError('Backup não encontrado no GitHub.')
        if data.get('size', MAX_BACKUP+1) > MAX_BACKUP:
            raise SyncError('O backup no GitHub excede o limite de 25 MB deste módulo.')
        if data.get('encoding') == 'base64' and data.get('content'):
            result = base64.b64decode(data['content'], validate=False)
        else:
            sha = data.get('sha', '')
            if not re.fullmatch(r'[0-9a-f]{40}', sha):
                raise SyncError('Arquivo remoto inválido.')
            item = self._github('GET', 'git/blobs/'+sha)
            if not item or item.get('encoding') != 'base64':
                raise SyncError('Não foi possível ler o arquivo criptografado no GitHub.')
            result = base64.b64decode(item['content'])
        if len(result) > MAX_BACKUP:
            raise SyncError('Backup remoto muito grande.')
        return result

    def _history(self):
        api = 'commits?' + urlencode({'path': self.remote_path, 'per_page': 15})
        items = self._github('GET', api) or []
        return [{'sha': c['sha'], 'title': c['commit']['message'].splitlines()[0][:120],
                 'date': c['commit']['committer']['date']} for c in items]

    def _state(self):
        try:
            state = json.loads(self.state_file.read_text(encoding='utf-8'))
            if state.get('repository') != self.config['repository'] or state.get('path') != self.remote_path:
                return {}
            return state
        except (OSError, ValueError):
            return {}

    def _save_state(self, sha, digest):
        self._write_json(self.state_file, {'repository': self.config['repository'], 'path': self.remote_path,
                                           'confirmado_em': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'remote_sha': sha, 'local_digest': digest})

    def _db_snapshot(self):
        with TRAVA_BANCO:
            return self._copiar()

    def _copiar(self):
        if not self.db.is_file():
            raise SyncError('O banco desta conta ainda não foi criado. Entre no sistema e tente novamente.')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'copia.sqlite'
            with closing(sqlite3.connect(str(path))) as dest:
                with closing(sqlite3.connect(str(self.db), timeout=20)) as source:
                    source.backup(dest)
            return path.read_bytes()

    @staticmethod
    def _validate_database(content):
        if len(content) > MAX_DB or not content.startswith(b'SQLite format 3\x00'):
            raise SyncError('O backup não contém um banco SQLite válido ou excede 100 MB.')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'verificacao.sqlite'
            path.write_bytes(content)
            with closing(sqlite3.connect(f'file:{quote(str(path))}?mode=ro', uri=True)) as conn:
                if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise SyncError('Falha de integridade no banco de dados recuperado.')
                schema = {r[0] for r in conn.execute('SELECT name FROM sqlite_master WHERE type="table"')}
                if not {'notas', 'cadastros'} <= schema or 'contas' in schema:
                    raise SyncError('Arquivo incompatível com o banco de abastecimentos.')

    @staticmethod
    def _digest(content):
        # Hash físico preserva alterações ao voltar de um PC para o outro.
        return hashlib.sha256(content).hexdigest()

    def _encrypt(self, content):
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except ImportError as e:
            raise SyncError('Instale a biblioteca de criptografia: python -m pip install cryptography') from e
        packed = gzip.compress(content, compresslevel=6)
        nonce = secrets.token_bytes(12)
        return MAGIC + nonce + AESGCM(_chave(self.config['key'])).encrypt(nonce, packed, self.remote_path.encode())

    def _decrypt(self, content):
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            from cryptography.exceptions import InvalidTag
        except ImportError as e:
            raise SyncError('Instale a biblioteca de criptografia: python -m pip install cryptography') from e
        if not content.startswith(MAGIC) or len(content) < len(MAGIC)+12+16:
            raise SyncError('Backup inválido ou formato não reconhecido.')
        nonce = content[len(MAGIC):len(MAGIC)+12]
        try:
            compressed = AESGCM(_chave(self.config['key'])).decrypt(nonce, content[len(MAGIC)+12:], self.remote_path.encode())
        except InvalidTag as e:
            raise SyncError('Não foi possível descriptografar o backup. Confira se a chave é a mesma dos dois computadores.') from e
        try:
            # Limita tamanho descompactado contra ZIP-bomb.
            import zlib
            obj = zlib.decompressobj(wbits=31)
            result = obj.decompress(compressed, MAX_DB + 1)
            if len(result) > MAX_DB or not obj.eof or obj.unused_data:
                raise SyncError('O backup descompactado é inválido ou muito grande.')
        except (OSError, zlib.error) as e:
            raise SyncError('Conteúdo compactado inválido.') from e
        self._validate_database(result)
        return result

    def status(self):
        self.load()
        remote = self._content()
        state = self._state()
        local_ready = banco_pronto(self.db)
        local = self._db_snapshot() if local_ready else None
        # SQLite backup gera um arquivo consistente, mas é normal que páginas e metadados
        # mudem após modificações; igualdade não é pressuposta para permitir backup.
        return {'exists': bool(remote), 'sha': remote['sha'] if remote else None,
                'synced': bool(remote and state.get('remote_sha') == remote['sha']),
                'local_changed': bool(state and (local is None or state.get('local_digest') != self._digest(local))),
                'local_ready': local_ready,
                'history': self._history() if remote else [], 'device': self.config['device']}

    def upload(self, *, substituir_sha=None):
        self.load()
        metadata = self._github('GET','')
        if not metadata or metadata.get('private') is not True:
            raise SyncError('Envio permitido apenas a um repositório privado confirmado pelo GitHub.')
        state = self._state()
        remote = self._content()
        sha = remote['sha'] if remote else None
        if substituir_sha is not None:
            if not re.fullmatch(r'[0-9a-f]{40}', substituir_sha) or sha != substituir_sha:
                raise SyncError('O backup remoto mudou. Confira a nova versão antes de confirmar novamente.')
        elif sha and state.get('remote_sha') != sha:
            raise SyncError('Existe outra versão no GitHub. Escolha restaurar a versão remota ou manter a base deste computador.')
        if not banco_pronto(self.db):
            raise SyncError('Banco local ausente ou não inicializado. Restaure primeiro o backup do GitHub; o sistema não enviará um banco vazio.')
        content = self._db_snapshot()
        self._validate_database(content)
        if sha:
            with closing(sqlite3.connect(self.db.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
                if conn.execute('SELECT COUNT(*) FROM notas').fetchone()[0] == 0:
                    raise SyncError('Envio bloqueado: este banco não tem abastecimentos e já existe uma cópia no GitHub. Restaure primeiro para evitar perder dados.')
        encrypted = self._encrypt(content)
        if len(encrypted) > MAX_BACKUP:
            raise SyncError('Backup criptografado maior que 25 MB. Guarde uma cópia local e use outro destino de backup.')
        timestamp = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
        body = {'message': f"Backup Nodek Fleet | {self.config['device']} | {timestamp}",
                'content': base64.b64encode(encrypted).decode('ascii')}
        if sha:
            body['sha'] = sha
        result = self._github('PUT', 'contents/'+self.remote_path, body)
        if not result or not result.get('content', {}).get('sha'):
            raise SyncError('O GitHub não confirmou o novo backup. Confira antes de tentar novamente.')
        self._save_state(result['content']['sha'], self._digest(content))
        return f'Backup enviado com sucesso por {self.config["device"]} em {timestamp}.'

    def _estado_local(self):
        with TRAVA_BANCO:
            if not self.db.is_file():
                return None
            try:
                return self._db_snapshot()
            except sqlite3.Error:
                return self.db.read_bytes()

    def restore(self, ref):
        inicial = self._estado_local()
        self.load()
        current = self._content()
        if not current:
            raise SyncError('Não existem backups para esta conta no repositório.')
        if ref == 'latest':
            selected = current
        else:
            history = self._history()
            if ref not in {h['sha'] for h in history}:
                raise SyncError('Versão não localizada entre os backups disponíveis.')
            selected = self._content(ref)
        raw = self._blob(selected)
        recovered = self._decrypt(raw)
        self.db.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.db.parent, suffix='.sqlite', delete=False) as tmp:
            target = Path(tmp.name)
        archived_name = None
        try:
            target.write_bytes(recovered)
            try:
                validar_recuperacao(target)
            except (sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, ArithmeticError) as e:
                raise SyncError('Backup incompatível com esta versão. O banco local foi preservado.') from e
            with TRAVA_BANCO:
                local = self._estado_local()
                if local != inicial:
                    raise SyncError('Houve alteração local durante a recuperação. Confira as notas e tente novamente.')
                if local is not None:
                    archive_dir = self.root / 'dados' / 'backup-antes-restaurar'
                    archive_dir.mkdir(parents=True, exist_ok=True)
                    archived_name = datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(4)+'.sqlite'
                    (archive_dir / archived_name).write_bytes(local)
                os.replace(target, self.db)
                digest = self._digest(self._db_snapshot())
        finally:
            target.unlink(missing_ok=True)
        # Uma restauração antiga NÃO deve permitir sobrescrever a versão atual remota.
        self._save_state(selected['sha'], digest)
        anterior = (' Cópia do estado anterior salva em ' + archived_name + '.' if archived_name else ' Não existia banco local anterior.')
        return 'Dados recuperados do GitHub com sucesso.' + anterior + ' Abra Abastecimentos para conferir os registros.'

def migrar_config_legada(root, contas):
    antigo = root / CONFIG_NAME
    if contas.demo or not antigo.is_file():
        return
    with closing(sqlite3.connect(contas.arquivo)) as con:
        existentes = con.execute('SELECT email,base FROM contas').fetchall()
    if not existentes:
        return
    config = _validar_config(json.loads(antigo.read_text(encoding='utf-8-sig')))
    for email,base in existentes:
        sync = GitHubSync(root,email,contas.legado.parent/base)
        if not sync.config_file.exists():
            sync.save_config(config['repository'],config['token'],config['key'],config['device'])
        sync.load()
    antigo.unlink()
