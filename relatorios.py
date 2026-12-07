"""Apresentação dos indicadores de abastecimento em tela, papel e mensagem."""
import html
import json
from datetime import date
from urllib.parse import urlencode
from indicadores import media_diesel, preco_produto, cobertura

def esc(v):
    return html.escape(str(v),quote=True)

def fmt(v,casas=2):
    return '—' if v is None else f'{v:,.{casas}f}'.translate(str.maketrans(',.','.,'))

INDICADORES = {'consumo': ('Consumo médio', 'km/L', 3),
               'arla': ('Preço médio do ARLA', 'R$/L', 2),
               'conjunto': ('Custo de diesel + ARLA', 'R$/km', 3),
               'preco': ('Preço médio do diesel', 'R$/L', 2),
               'gasto': ('Gasto com diesel e ARLA', 'R$', 2)}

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

def conferir_media(r):
    detalhes = [f'Motorista na nota: {esc(r["motorista"] or "não informado")}. Documento: {esc(r["documento"] or "não informado")}.']
    if r['situacao']: detalhes.append(esc(r['situacao']))
    if r['misto']: detalhes.append('Mais de um motorista registrado no intervalo.')
    if r['distancia']:
        distancia = r['distancia']
        parciais = r['litros_intervalo']-r['diesel']
        detalhes += [f'Hodômetro de {fmt((r["km"]-distancia)/100)} a {fmt(r["km"]/100)} km.',
                     f'Diesel: {fmt(parciais/1000,3)} L acumulados antes do fechamento + {fmt(r["diesel"]/1000,3)} L no fechamento.',
                     f'{fmt(distancia/100)} km ÷ {fmt(r["litros_intervalo"]/1000,3)} L = {fmt(media_diesel([r]),3)} km/L.',
                     f'Média anterior: {fmt(r["media_anterior"],3)} km/L.']
    elif r['reinicio']: detalhes.append('Referência reiniciada nesta nota.')
    elif not r['diesel']: detalhes.append('Nota sem diesel.')
    elif r['parcial'] and not r['situacao']: detalhes.append('Tanque parcial. O consumo fecha no próximo tanque completo com referência válida.')
    elif not r['situacao']: detalhes.append('Sem intervalo válido. Confira a leitura anterior e o histórico da placa.')
    return '<details><summary>Conferir média</summary>'+''.join('<p>'+d+'</p>' for d in detalhes)+'</details>'

def historico_itens(rows):
    linhas = []
    for nota in rows:
        for item in json.loads(nota['itens']):
            qtd, total = item['quantidade'], item['valor']
            valores = (date.fromisoformat(nota['data']).strftime('%d/%m/%Y'), nota['placa'], nota['posto'],
                       item['nome'], fmt(qtd/1000,3) if qtd is not None else '—', item['unidade'],
                       fmt(total/100) if total is not None else '—')
            linhas.append('<tr>'+''.join('<td>'+esc(v)+'</td>' for v in valores)+'</tr>')
    if not linhas:
        return ''
    return ('<table><thead><tr><th>Data</th><th>Placa</th><th>Posto</th><th>Item</th><th>Quantidade</th>'
            '<th>Unidade</th><th>Total (R$)</th></tr></thead><tbody>'+''.join(linhas)+'</tbody></table>')

def tabela_lancamentos(rows, papel=False, consulta=""):
    itens = ['<table><thead><tr><th>Data</th><th>Placa</th><th>Posto</th><th>Tanque</th><th>Diesel (L)</th><th>ARLA (L)</th><th>Diesel + ARLA (R$)</th><th>km/L</th><th>Variação¹</th></tr></thead><tbody>']
    if papel:
        itens[0] = itens[0].replace('<th>Tanque', '<th>Motorista</th><th>Km válidos</th><th>Tanque')
    else:
        itens[0] = itens[0].replace('</tr>', '<th>Conferência</th></tr>')
    for r in rows:
        media = media_diesel([r])
        anterior = r['media_anterior']
        variacao = 100*(media/anterior-1) if media and anterior else None
        diferenca = ('+' if variacao>0 else '')+fmt(variacao,1)+'%' if variacao is not None else '—'
        tanque = ('Parcial' if r['parcial'] else 'Cheio') + (' · '+r['tipo_diesel'] if r['tipo_diesel'] else '') if r['diesel'] else ('ARLA' if r['arla'] else 'Outros itens')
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

def periodo_relatorio(inicio, fim):
    from calendar import monthrange
    meses = 'janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro'.split()
    mes = meses[inicio.month-1]
    if inicio == fim:
        return f'{inicio.day} de {mes} de {inicio.year}'
    if inicio == fim.replace(day=1) and fim.day == monthrange(fim.year,fim.month)[1]:
        return f'{mes.capitalize()} de {inicio.year}'
    return f'Período de {inicio:%d/%m/%Y} a {fim:%d/%m/%Y}'

def documento_periodo(rows, filtros, inicio, fim, tipo, demonstracao=False):
    periodo = periodo_relatorio(inicio,fim)
    grupos = {}
    for nota in sorted(rows,key=lambda r:(r['placa'],r['data'],r['ordem_dia'],r['id'])):
        grupos.setdefault(nota['placa'],[]).append(nota)
    def rotulo(p):
        return p[:3]+'-'+p[3:]
    def gasto(notas):
        return sum(r['valor']+r['valorarla'] for r in notas)/100
    def medida(valor,unidade):
        return fmt(valor)+' '+unidade if valor is not None else 'Sem média'
    selecao=' · '.join(f'{k.capitalize()} {v}' for k,v in filtros.items() if k in ('placa','modelo','posto','motorista') and v)
    if tipo=='zap':
        linhas=['*Médias de diesel*',periodo]
        if selecao: linhas.append(selecao)
        linhas.append('')
        for p,notas in grupos.items():
            linhas.append(rotulo(p)+' · '+medida(media_diesel(notas),'km/L'))
        if not grupos: linhas.append('Nenhum lançamento no período.')
        if filtros.get('motorista') or filtros.get('posto'):
            linhas.append('Filtro pela nota de fechamento. A média é do veículo.')
        if any(r['misto'] for r in rows):
            linhas.append('Há trecho com mais de um motorista registrado.')
        mensagem=esc('\n'.join(linhas))
        return f'''<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Médias para WhatsApp</title>
        <style>body{{font:16px system-ui;color:#193c32;max-width:540px;margin:40px auto;padding:0 16px}}textarea{{box-sizing:border-box;width:100%;padding:14px;font:inherit;line-height:1.6}}button{{padding:10px 16px;cursor:pointer}}</style>
        <h1>Médias para WhatsApp</h1><textarea id="texto" aria-label="Mensagem para copiar" readonly rows="{min(24,max(7,len(linhas)))}">{mensagem}</textarea><p><button onclick="copiar()">Copiar mensagem</button> <span id="aviso" role="status"></span></p>
        <script>async function copiar(){{const t=document.getElementById('texto');let ok=false;try{{await navigator.clipboard.writeText(t.value);ok=true}}catch{{t.focus();t.select();ok=document.execCommand('copy')}}document.getElementById('aviso').textContent=ok?'Mensagem copiada.':'Texto selecionado. Use Ctrl+C.'}}</script></html>'''
    titulo='Relatório de abastecimentos' if tipo=='resumo' else 'Conferência de abastecimentos'
    css="""@page{size:A4 portrait;margin:13mm}*{box-sizing:border-box}body{margin:0;background:#edf1ee;color:#193b32;font:10pt Arial,sans-serif}
    main{background:white;width:210mm;max-width:100%;margin:auto;padding:13mm}header,.destaque{display:flex;justify-content:space-between}
    header{border-bottom:1px solid #bacbc2;padding-bottom:12px}h1{font-size:25pt;margin:24px 0 8px}h2{font-size:14pt;margin:22px 0 8px;break-after:avoid}
    .destaque{padding:16px;background:#eaf2ec;margin-top:20px}.destaque div{width:50%}.destaque b{display:block;font-size:19pt;margin-top:5px}
    table{border-collapse:collapse;width:100%;font-size:9pt}td,th{text-align:right;padding:7px 3px;border-bottom:1px solid #d5ded7}td:first-child,th:first-child,td:nth-child(2),th:nth-child(2){text-align:left}
    small{display:block;color:#435c4e}thead{display:table-header-group}footer{margin-top:20px;color:#435c4e;font-size:9pt}nav{text-align:center;padding:8px}button{padding:7px 14px}
    @media print{nav{display:none}main{margin:0;width:auto;padding:0}body{background:white}tr{break-inside:avoid}.destaque{print-color-adjust:exact}}"""
    if tipo=='resumo':
        css += """
        body{font-size:11.5pt}header{color:#265b49}
        h1{font-size:27pt;margin:16px 0 6px}h2{font-size:15pt;margin:16px 0 6px}
        .destaque{padding:12px 15px;margin-top:12px}.destaque b{font-size:22pt}
        table{font-size:11pt;font-variant-numeric:tabular-nums}
        td,th{padding:4px 4px}td:first-child,td:nth-child(n+3){white-space:nowrap}
        td:nth-child(2){overflow-wrap:anywhere}th{font-size:10pt}
        tbody tr:last-child{background:#edf3ee;font-weight:bold}
        footer{font-size:10pt;margin-top:12px}
        @media print{@page{margin:10mm}header{padding-bottom:6px}p{margin:5px 0}
        .destaque{margin-top:8px}thead{display:table-header-group}tbody tr:last-child{break-before:avoid}}
        """
        if len(grupos)>15:
            css += """@media print{td,th{padding:1.5px 4px}td{line-height:1.12}
                h1{margin-top:10px}.destaque{padding:7px 12px}h2{margin-top:10px}}"""
    css += """
    .destaque{display:grid;grid-template-columns:32% 38% 30%;padding:0;border:1px solid #c4d8ce;border-radius:5px;overflow:hidden;break-inside:avoid}
    .destaque div{width:auto;padding:10px 12px;font-size:10pt}
    .destaque b{font-size:16pt;letter-spacing:-.03em;white-space:nowrap}
    .destaque .principal{background:#164b41;color:white;font-weight:bold}
    .principal b{font-size:20pt}
    .custos{display:flex;flex-wrap:wrap;justify-content:space-between;gap:4px 12px;font-size:10pt;margin:10px 0}
    .media{font-weight:bold;background:#e3f1eb;color:#104f42;border-left:2px solid #7fae99;padding-right:7px;print-color-adjust:exact}
    th.media{background:#ceE6da}
    td.media{font-size:1.07em}
    .veiculo{display:flex;gap:10px;align-items:center;justify-content:space-between;border-bottom:1px solid #94b5a6;margin:16px 0 4px;padding-bottom:4px}
    .veiculo span{overflow-wrap:anywhere}
    .veiculo strong{white-space:nowrap;color:#105347;font-size:14pt}
    .trecho{font-size:10pt;margin:4px 0 7px;break-after:avoid}
    table{font-variant-numeric:tabular-nums}
    th,td{overflow-wrap:normal}
    td:nth-child(2),td small{overflow-wrap:anywhere}
    @media print{.destaque{padding:0}.destaque div{padding:7px 9px}.destaque .principal{border-left:4px solid #164b41}
    .veiculo,thead{break-after:avoid}table{break-before:avoid}}
    """
    if tipo=='conferencia':
        css += 'td:nth-child(5) small{max-width:28mm;margin-left:auto;line-height:1.2}th,td{padding:5px 3px}td:first-child{white-space:nowrap}'
    coluna_media=3 if tipo=='resumo' else 7
    demo='Simulação com dados fictícios' if demonstracao else ''
    custo_geral=cobertura(rows)[3]
    partes=[f'''<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>{titulo}</title><style>{css}</style><nav><button onclick="window.print()">Imprimir ou salvar PDF</button></nav><main><header><b>Nodek Fleet</b>{demo}</header><h1>{titulo}</h1><p>{periodo} · {esc(selecao or "Toda a frota")} · {len(rows)} lançamentos</p><div class="destaque">
    <div class="principal">Média geral de diesel<b>{medida(media_diesel(rows),"km/L")}</b></div>
    <div>Gasto com diesel + ARLA<b>R$ {fmt(gasto(rows))}</b></div>
    <div>Preço médio do diesel<b>{medida(preco_produto(rows),"R$/L")}</b></div></div>
    <div class="custos"><span>Diesel <b>R$ {fmt(sum(r["valor"] for r in rows)/100)}</b></span><span>ARLA <b>R$ {fmt(sum(r["valorarla"] for r in rows)/100)}</b></span><span>Custo por km (diesel + ARLA) <b>{medida(custo_geral,"R$/km") if custo_geral is not None else "—"}</b></span></div>''']
    def cab(colunas):
        return '<table><thead><tr>'+''.join(('<th class="media">' if i==coluna_media else '<th>')+c+'</th>' for i,c in enumerate(colunas))+'</tr></thead><tbody>'
    def linha(valores):
        return '<tr>'+''.join(('<td class="media">' if i==coluna_media else '<td>')+v+'</td>' for i,v in enumerate(valores))+'</tr>'
    if filtros.get('motorista') or filtros.get('posto'):
        partes.append('<p>O filtro identifica a nota de fechamento. A média pertence ao veículo no trecho completo.</p>')
    if any(r['misto'] for r in rows):
        partes.append('<p>Há trechos com mais de um motorista registrado.</p>')
    if tipo=='resumo':
        partes.append('<h2>Consumo e custo por veículo</h2>'+cab(['Placa','Modelo','Distância<br>km','Média<br>km/L','Diesel + ARLA<br>R$','Custo por km<br>R$/km']))
        for p,notas in [*grupos.items(),('',rows)]:
            modelos=', '.join(sorted({r['modelo'] for r in notas if r['modelo']})) if p else ''
            _,km,_,custo=cobertura(notas)
            partes.append(linha([esc(rotulo(p)) if p else '<b>Frota</b>',esc(modelos),fmt(km),fmt(media_diesel(notas)),fmt(gasto(notas)),fmt(custo)]))
        partes.append('</tbody></table>')
    else:
        for p,notas in grupos.items():
            modelos=', '.join(sorted({r['modelo'] for r in notas if r['modelo']}))
            custo=cobertura(notas)[3]
            partes.append(f'<h2 class="veiculo"><span>{esc(rotulo(p))} {esc(modelos)}</span><strong>Média · {medida(media_diesel(notas),"km/L")}</strong></h2>'
                          f'<p class="trecho">Gasto com diesel + ARLA <b>R$ {fmt(gasto(notas))}</b> · Custo por km <b>{medida(custo,"R$/km") if custo is not None else "—"}</b></p>')
            partes.append(cab(['Data','Posto / motorista','Hodômetro<br>km','Trecho<br>km','Diesel<br>L','ARLA<br>L','Diesel + ARLA<br>R$','Média<br>km/L','Variação<br>%']))
            for r in notas:
                m=media_diesel([r]); anterior=r['media_anterior']
                tanque=('Parcial' if r['parcial'] else 'Cheio') if r['diesel'] else ''
                situacao=r['situacao']
                if tanque=='Parcial' and situacao.startswith('Parcial'):
                    situacao=situacao[len('Parcial'):].lstrip(' ·–—-')
                partes.append(linha([date.fromisoformat(r['data']).strftime('%d/%m/%y'),esc(r['posto'] or '—')+'<small>'+esc(r['motorista'] or '—')+(' · trecho misto' if r['misto'] else '')+'</small>',fmt(r['km']/100),fmt(r['distancia']/100 if r['distancia'] else None),fmt(r['diesel']/1000,3)+'<small>'+esc(' · '.join(filter(None,[tanque,r['tipo_diesel'],situacao])))+'</small>',fmt(r['arla']/1000,3),fmt(gasto([r])),fmt(m,3),fmt((m/anterior-1)*100 if anterior and m else None,1)]))
            partes.append('</tbody></table>')
    if not rows: partes.append('<p>Nenhum lançamento para os filtros selecionados.</p>')
    partes.append('<footer>Média (km/L) = distância ÷ litros de diesel. Custo por km (R$/km) = gasto com diesel e ARLA ÷ distância. Ambos usam trechos entre tanques cheios, incluindo parciais. O gasto total soma as compras do período.</footer></main></html>')
    return ''.join(partes)


