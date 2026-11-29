# FrotaGestor · Abastecimentos

Aplicação local escrita do zero com Python 3.10+ e SQLite, sem bibliotecas adicionais. No Windows, abra **Abrir_FrotaGestor.cmd** e mantenha a janela aberta. O endereço é http://127.0.0.1:8011. Use Ctrl+C para encerrar.

Cadastre uma nota com diesel, ARLA ou ambos. Informe litros com até três casas decimais, km e valores com até duas. Use vírgula decimal. O relatório permite filtrar por placa, modelo ou período, imprimir e exportar o resultado completo para CSV.

A média em km/L utiliza os intervalos entre tanques completos da mesma placa. Os parciais entram nos litros e no custo do próximo fechamento. O botão Conferir média mostra as leituras e os litros considerados. Em caso de nota perdida ou troca de hodômetro, marque Reiniciar referência no lançamento correspondente. Uma leitura descendente em registros antigos interrompe a sequência válida.

Nos relatórios, filtre por datas, placa, modelo, posto e motorista. Os filtros de posto e motorista identificam a nota que encerra o intervalo. Use Resumo gerencial A4 para o fechamento por placa e Conferência A4 para as notas. O resumo mostra dois custos por km: diesel e diesel + ARLA. Ambos usam os gastos dos intervalos válidos, incluindo compras parciais e, no indicador conjunto, compras avulsas de ARLA.

## Login e dados de cada conta

Na primeira abertura, copie o código exibido na janela do programa e escolha **Criar conta**. Use seu e-mail e uma senha exclusiva com pelo menos 15 caracteres. A primeira conta assume a base que já existia nessa instalação. Contas seguintes têm bancos separados; na demonstração, cada uma recebe dados de exemplo. O cadastro usa o e-mail como identificador local, sem envio de mensagens ou verificação de e-mail.

O login protege as telas, alterações, relatórios, CSV e backup. A sessão expira após 30 minutos sem requisições ou 12 horas de uso. **Sair** encerra o acesso naquele navegador. O aplicativo continua escutando apenas em 127.0.0.1.

**Baixar backup** exporta apenas as notas e cadastros da conta conectada. Para guardar a instalação completa, feche todas as instâncias e copie a pasta dados inteira para um local privado. Essa pasta contém os arquivos de identidade e as bases individuais; mantenha-os juntos ao mudar de computador. O banco de frota e os backups não são criptografados. A proteção contra acesso direto aos arquivos depende da conta do Windows e das permissões da pasta.

Abra Abrir_Demonstracao.cmd para experimentar na aba que o atalho abrir. A demonstração tem contas e bases próprias.

## Primeira utilização

Extraia o ZIP em uma pasta permanente. Abra Abrir_FrotaGestor.cmd para usar a base real ou Abrir_Demonstracao.cmd para experimentar. Na primeira abertura, a base real começa vazia. No primeiro lançamento de uma placa, o tanque completo inicia a referência de consumo. Um parcial registra a compra e aguarda o próximo fechamento.

Para atualizar uma instalação existente, faça o backup no menu, feche a janela do sistema e copie os arquivos desta versão para a pasta da instalação. Os bancos ficam em dados/. A pasta em que você abre o programa determina qual base ele utiliza.
