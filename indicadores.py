"""Indicadores por intervalo fechado. Dinheiro em centavos, km em centésimos e litros em milésimos."""
from datetime import date
from itertools import groupby


def limpar_modelo(valor):
    return ' '.join((valor or '').split())


def comparar_modelos(a, b):
    a, b = limpar_modelo(a).casefold(), limpar_modelo(b).casefold()
    return (a > b) - (a < b)


MODELO_NOTA = "COALESCE(NULLIF(modelo_limpo(veiculo.detalhe),''),modelo_limpo(notas.modelo))"
JUNCAO_VEICULO = """LEFT JOIN (SELECT chave AS placa_chave, detalhe FROM cadastros WHERE tipo='placa') veiculo
                    ON veiculo.placa_chave=lower(notas.placa)"""


def intervalos(notas):
    """Anota os trechos antes de aplicar filtros de período, motorista ou posto."""
    ancora = ultima = anterior = None
    litros = custo = arla = 0
    pendentes = []
    motoristas = set()
    for r in notas:
        r.update(distancia=None, litros_intervalo=None, custo_intervalo=None, arla_intervalo=None,
                 media_anterior=None, situacao='', misto=False)
        if r['reinicio'] or (ultima is not None and r['km'] < ultima):
            for item in pendentes:
                item['situacao'] = 'Trecho interrompido; referência reiniciada'
            ancora = anterior = None
            litros = custo = arla = 0
            pendentes.clear()
            motoristas.clear()
        ultima = r['km']
        if ancora is not None:
            litros += r['diesel']
            custo += r['valor']
            arla += r['valorarla']
            if r['motorista']:
                motoristas.add(r['motorista'].strip().casefold())
        if not r['diesel']:
            continue
        if r['parcial'] or (ancora is not None and r['km'] == ancora):
            if ancora is None:
                r['situacao'] = 'Sem tanque cheio de abertura'
            else:
                r['situacao'] = ('Parcial' if r['parcial'] else 'Mesmo hodômetro') + ' · aguardando o próximo tanque cheio com avanço de km'
                pendentes.append(r)
            continue
        if ancora is not None:
            distancia = r['km'] - ancora
            r.update(distancia=distancia, litros_intervalo=litros, custo_intervalo=custo,
                     arla_intervalo=arla, media_anterior=anterior, misto=len(motoristas)>1)
            anterior = distancia*10/litros
            for item in pendentes:
                prefixo = 'Parcial' if item['parcial'] else 'Mesmo hodômetro'
                item['situacao'] = prefixo+' · incluído em '+date.fromisoformat(r['data']).strftime('%d/%m/%Y')
        else:
            r['situacao'] = 'Abertura da referência'
        ancora = r['km']
        motoristas = {r['motorista'].strip().casefold()} if r['motorista'] else set()
        litros = custo = arla = 0
        pendentes.clear()


def consultar_conexao(con, f, por_placa=False):
    for k in ('de','ate'):
        if f.get(k):
            date.fromisoformat(f[k])
    if f.get('de') and f.get('ate') and f['de']>f['ate']:
        raise ValueError('Confira a ordem das datas.')
    where, args = ('WHERE notas.placa=?', (f['placa'].upper(),)) if f.get('placa') else ('', ())
    query = f"""SELECT notas.*, {MODELO_NOTA} AS modelo_efetivo FROM notas {JUNCAO_VEICULO}
                {where} ORDER BY notas.placa, notas.data, notas.km, notas.id"""
    resultado = []
    for _, grupo in groupby(con.execute(query,args),key=lambda r:r['placa']):
        notas = [dict(r) for r in grupo]
        trocas = {r['data'] for r in notas if r['reinicio']}
        for r in notas:
            r['modelo'] = r.pop('modelo_efetivo')
            r['ordem_dia'] = r['id'] if r['data'] in trocas else r['km']
        if trocas:
            notas.sort(key=lambda r:(r['data'],r['ordem_dia'],r['id']))
        intervalos(notas)
        for r in notas:
            if f.get('de') and r['data']<f['de'] or f.get('ate') and r['data']>f['ate']:
                continue
            if any(f.get(k) and r[k].casefold()!=f[k].casefold() for k in ('motorista','posto')):
                continue
            if f.get('modelo') and comparar_modelos(r['modelo'],f['modelo']):
                continue
            resultado.append(r)
    if not por_placa:
        resultado.sort(key=lambda r:(r['data'],r['ordem_dia'],r['id']), reverse=True)
    return resultado

def media_diesel(rows):
    validos=[r for r in rows if r['distancia']]
    litros=sum(r['litros_intervalo'] for r in validos)
    return sum(r['distancia'] for r in validos)*10/litros if litros else None


def preco_produto(notas, produto='diesel'):
    coluna_valor = 'valor' if produto=='diesel' else 'valorarla'
    litros = sum(r[produto] for r in notas)
    return sum(r[coluna_valor] for r in notas)*10/litros if litros else None


def cobertura(rows):
    validos = [r for r in rows if r['distancia']]
    km = sum(r['distancia'] for r in validos)/100
    custo = sum(r['custo_intervalo'] for r in validos)/100
    arla = sum(r['arla_intervalo'] for r in validos)/100
    return len(validos), km, custo/km if km else None, (custo+arla)/km if km else None

