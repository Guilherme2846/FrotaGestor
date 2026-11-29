# FrotaGestor · Abastecimentos

Aplicação local escrita do zero com Python 3.10+ e SQLite, sem dependências externas. No Windows, abra **Abrir_FrotaGestor.cmd** e mantenha a janela aberta. O endereço é http://127.0.0.1:8011. Use Ctrl+C para encerrar.

Cadastre uma nota com diesel, ARLA ou ambos. Informe litros com até três casas decimais, km e valores com até duas. Use vírgula decimal. O relatório permite filtrar por placa, modelo ou período, imprimir e exportar o resultado completo para CSV.

A média em km/L utiliza os intervalos entre tanques completos da mesma placa. Os parciais entram nos litros e no custo do próximo fechamento. O botão Conferir média mostra as leituras e os litros considerados. Em caso de nota perdida ou troca de hodômetro, marque Reiniciar referência no lançamento correspondente. Uma leitura descendente em registros antigos interrompe a sequência válida.

Nos relatórios, filtre por datas, placa, modelo, posto e motorista. Os filtros de posto e motorista identificam a nota que encerra o intervalo. Use Resumo gerencial A4 para o fechamento por placa e Conferência A4 para as notas. O custo por km considera somente o diesel dos intervalos válidos.

Os dados locais ficam em dados/abastecimentos.sqlite, fora do Git. Baixar backup gera uma cópia SQLite consistente durante o uso. Para recuperar uma cópia, feche o sistema, guarde o banco atual separadamente e coloque a cópia com o nome abastecimentos.sqlite na pasta dados. O arquivo de backup contém os cadastros e notas em texto recuperável: guarde-o em local privado.

Abra Abrir_Demonstracao.cmd para testar com dados fictícios no endereço http://127.0.0.1:8012. A demonstração usa dados/demonstracao.sqlite.
