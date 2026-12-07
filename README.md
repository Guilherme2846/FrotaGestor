# Nodek Fleet · Abastecimentos

[Histórico de atualizações por versão e data](CHANGELOG.md)

Aplicação local em Python 3.10+ e SQLite; o módulo de backup do GitHub requer a biblioteca `cryptography`. No Windows, extraia o ZIP e dê dois cliques em **`00_INSTALAR_E_ABRIR.cmd`**. O instalador aproveita Python já existente ou instala a versão oficial 3.13.17 se não houver Python compatível; prepara um ambiente isolado na pasta do programa. Quando estiver pronto, inicia o sistema em http://127.0.0.1:8011 e cria um atalho na Área de Trabalho (quando possível). O primeiro preparo requer internet. Nas próximas vezes, abra **`Abrir_Nodek_Fleet.cmd`** ou o atalho. Mantenha a janela do programa aberta; Ctrl+C encerra.

Cadastre uma nota com diesel, ARLA ou ambos. Informe litros com até três casas decimais, km e valores com até duas. Use vírgula decimal. O relatório permite filtrar por placa, modelo ou período, imprimir e exportar o resultado completo para CSV.

A média em km/L utiliza os intervalos entre tanques completos da mesma placa. Os parciais entram nos litros e no custo do próximo fechamento. O botão Conferir média mostra as leituras e os litros considerados. Em caso de nota perdida ou troca de hodômetro, marque Reiniciar referência no lançamento correspondente. Uma leitura descendente em registros antigos interrompe a sequência válida.

Nos relatórios, filtre por datas, placa, modelo, posto e motorista. Os filtros de posto e motorista identificam a nota que encerra o intervalo. Use Resumo gerencial A4 para o fechamento por placa e Conferência A4 para as notas. O resumo mostra dois custos por km: diesel e diesel + ARLA. Ambos usam os gastos dos intervalos válidos, incluindo compras parciais e, no indicador conjunto, compras avulsas de ARLA.

## Login e dados de cada conta

Na primeira abertura, copie o código exibido na janela do programa e escolha **Criar conta**. Use seu e-mail e uma senha exclusiva com pelo menos 15 caracteres. A primeira conta assume a base que já existia nessa instalação. Contas seguintes têm bancos separados; na demonstração, cada uma recebe dados de exemplo. O cadastro usa o e-mail como identificador local, sem envio de mensagens ou verificação de e-mail.

O login protege as telas, alterações, relatórios, CSV e backup. A sessão expira após 30 minutos sem requisições ou 12 horas de uso. **Sair** encerra o acesso naquele navegador. O aplicativo continua escutando apenas em 127.0.0.1.

**Baixar backup** exporta apenas as notas e cadastros da conta conectada. Para guardar a instalação completa, feche todas as instâncias e copie a pasta dados inteira para um local privado. Essa pasta contém os arquivos de identidade e as bases individuais; mantenha-os juntos ao mudar de computador. O banco de frota e os backups não são criptografados. A proteção contra acesso direto aos arquivos depende da conta do Windows e das permissões da pasta.

Abra Abrir_Demonstracao.cmd para experimentar na aba que o atalho abrir. A demonstração tem contas e bases próprias.

## Primeira utilização

Extraia o ZIP em uma pasta permanente. Abra Abrir_Nodek_Fleet.cmd para usar a base real ou Abrir_Demonstracao.cmd para experimentar. Na primeira abertura, a base real começa vazia. No primeiro lançamento de uma placa, o tanque completo inicia a referência de consumo. Um parcial registra a compra e aguarda o próximo fechamento.

Para atualizar uma instalação existente, faça o backup no menu, feche a janela do sistema e copie os arquivos desta versão para a pasta da instalação. Os bancos ficam em dados/. A pasta em que você abre o programa determina qual base ele utiliza.

## Sincronização manual criptografada pelo GitHub (opcional)

**O sistema continua totalmente local.** A sincronização copia apenas o banco SQLite de
abastecimentos e cadastros da conta conectada para um repositório privado do GitHub,
criptografado com AES-256-GCM. O login e a senha são mantidos localmente em `dados/contas.sqlite`.

### Primeira instalação

1. Feche o Nodek Fleet e faça uma cópia de toda a pasta do programa, **inclusive `dados/`**.
2. Extraia o pacote na pasta onde quer manter o sistema. Execute **`00_INSTALAR_E_ABRIR.cmd`** (com internet na primeira vez). Ele prepara os requisitos sem precisar de XAMPP.
3. Faça login e clique em **Sincronização GitHub** no menu.
4. Informe o nome do repositório usado nos dois computadores no formato `usuario/repositorio` (repositório **privado**), o token fine-grained
   com permissão `Contents: Read and write` **somente nesse repositório**, e um nome para o PC,
   por exemplo `Trabalho`.
5. Clique em **Gerar chave nova** e copie a chave de 64 caracteres para um local seguro. **Sem
   essa chave você não conseguirá recuperar os backups já enviados.** Salve a configuração.
6. Clique em **Enviar backup para GitHub**. O banco vai criptografado; não vai sua senha de login.

### No outro computador

1. Extraia esta mesma versão e execute **`00_INSTALAR_E_ABRIR.cmd`**. A biblioteca `cryptography` será instalada automaticamente, se necessário.
2. Crie sua conta *local* no Nodek Fleet usando **o mesmo e-mail** da conta do primeiro PC.
   A senha pode ser diferente, porque as contas de login não são sincronizadas.
3. Em **Sincronização GitHub**, configure o mesmo repositório, o token e **a mesma chave
   de criptografia**, mas coloque o nome do segundo computador como `Casa`.
4. Clique em **Restaurar backup selecionado**, marque a confirmação e restaure o mais recente.
   Isso **substitui** os dados dessa conta naquele computador, sem misturar lançamentos.
5. Depois de registrar dados em casa, clique em **Enviar backup**. Ao chegar ao trabalho,
   clique em **Restaurar backup** antes de registrar novos dados e enviar outra cópia.

### Cuidados essenciais

- **Não envie** o token nem a chave em chats ou ao repositório público do código.
- As configurações ficam em `dados/config-backup/`, separadas por conta. Token e chave são protegidos pelo perfil Windows via DPAPI.
- O aplicativo recusa enviar quando existe versão remota que este PC ainda não recuperou.
  Se houver lançamentos não enviados nos dois PCs, **não restaure antes de baixar um backup
  local** pela opção *Baixar backup*. A sincronização não faz mesclagem automática.
- Antes de substituir o banco local na restauração, uma cópia é salva em
  `dados/backup-antes-restaurar/` (essa cópia é SQLite local sem criptografia).
- O GitHub mantém o histórico de alterações desse arquivo, e a tela permite selecionar
  versões recentes. Restaurar uma antiga não autoriza sobrescrever a última no GitHub.
- O banco de usuários (`dados/contas.sqlite`) **não** vai para o GitHub. Para preservar as
  contas de login e outros bancos locais, copie `dados/` separadamente quando necessário.
- O módulo limita cada backup criptografado a 25 MB. Para bancos maiores, use outro método.
- Se o token expirar, gere outro token com a mesma permissão e atualize-o na tela.
- Acesso ao GitHub requer internet; o restante do Nodek Fleet funciona sem conexão.
- Se quiser executar os testes, use `python -m unittest discover` no ambiente Python do programa com o app fechado.

## Recuperar quando o banco local foi apagado

Se a pasta `dados/` ainda tem `contas.sqlite` e a configuração desta conta está disponível no mesmo perfil Windows, feche o Nodek Fleet e reabra **Abrir_Nodek_Fleet.cmd**. Com a sessão existente, a aplicação redirecionará automaticamente para **Sincronização GitHub** quando detectar ausência das tabelas da conta. Com o login novo, também abrirá a tela de sincronização. Use **Restaurar backup selecionado** para baixar os abastecimentos e cadastros.

Se a configuração não existir mais, informe o mesmo repositório, token e **a mesma chave de criptografia** usados no envio anterior. Faça login usando a conta local correspondente ao e-mail do backup. Não clique em Enviar antes de confirmar que os dados voltaram. Caso `contas.sqlite` também tenha sido apagado, será necessário recriar a conta local usando **o mesmo e-mail**, configurar novamente a sincronização e restaurar.

A restauração salva uma cópia prévia sempre que algum arquivo SQLite local existir, mesmo que esteja vazio ou sem tabelas. Se não existir arquivo local, não há arquivo anterior a preservar.


## Instalação automática no Windows

- **Iniciar tudo com um clique:** `00_INSTALAR_E_ABRIR.cmd`.
- **Uso normal:** `Abrir_Nodek_Fleet.cmd` ou atalho `Nodek Fleet` na Área de Trabalho.
- **Demonstração:** `Abrir_Demonstracao.cmd`.
- **Somente preparar (sem abrir):** `Somente_Instalar.cmd`.
- O bootstrap é **online na primeira instalação**: se não houver Python compatível, baixa e instala **Python 3.13.17** a partir de `python.org`, verificando o SHA-256 e a assinatura da Python Software Foundation. Instala apenas no perfil do usuário, sem exigir alterações no PATH global. Verifica depois a criptografia e instala `cryptography==51.0.1` num ambiente isolado, apenas se ela estiver indisponível.
- Se Python e dependências já estiverem preparados, **não baixa nem reinstala** nada. No trabalho, as políticas corporativas podem impedir a instalação automática: nesse caso, consulte o suporte de TI.
- O pacote **não inclui `dados/` nem `github_backup.local.json`**. Não os exclua ao atualizar. O ambiente Python é recriado se mudar de PC ou ficar inválido.
- A sincronização pelo GitHub é manual. O primeiro preparo precisa de internet, mas o cadastro e consultas locais funcionam offline depois de preparados.
- As versões 3.13.17 (Python) e 51.0.1 (`cryptography`) foram escolhidas para instalação reproduzível, mas esta instalação não substitui futuras atualizações de segurança. Revise as versões periodicamente.

## Relatórios

Na aba Relatórios, selecione o período e os filtros. Abra o Relatório de abastecimentos A4 para consultar gastos e consumo por veículo, a Conferência A4 para revisar cada nota ou Médias para WhatsApp para copiar a mensagem por placa.

## Atualização 1.2.3 e recuperação

1. Feche a janela do servidor. Copie a pasta da instalação para um local privado antes da atualização. Ela contém o banco de identidade e pode conter segredos antigos.
2. Extraia o ZIP na pasta que contém o app.py existente, substitua os arquivos do programa e abra 00_INSTALAR_E_ABRIR.cmd. A atualização da dependência precisa de internet. O menu Diagnóstico informa a versão, o esquema, a versão efetiva da biblioteca, a última sincronização confirmada e as alterações recentes.
3. Entre com a conta habitual. Compare quantidade de notas, última placa/data e gastos para o mesmo período. Abra o relatório de conferência. Para reverter, pare o servidor e reabra a cópia completa da instalação anterior.
4. O código exibido no terminal autoriza cada novo cadastro da base real. Uma configuração antiga compartilhada é migrada para as contas já existentes. Os backups mantêm os mesmos endereços. Guarde a chave de recuperação em um gerenciador de senhas. Ao mudar o destino ou a chave, o sistema solicita confirmação e preserva a configuração anterior protegida no mesmo perfil. Para acessar as versões antigas volte a configurar o destino e a chave originais.
5. Em um PC novo, crie a conta com o mesmo e-mail, informe a chave original e um token com acesso ao repositório privado. Restaure, confira os totais e só depois envie. Se perder a chave e ainda tiver a base local, faça uma cópia local e configure um novo destino. Se só restar o arquivo remoto e faltar a chave original, a recuperação desse arquivo é inviável.
6. Se perder contas.sqlite, preserve a instalação inteira. Use uma pasta nova para recriar o login e restaurar o remoto. Uma reinstalação sobre uma pasta com bancos antigos pode associar a primeira conta à base legada. Bancos locais baixados e cópias anteriores à restauração contêm dados legíveis de motoristas, postos e veículos. Restrinja a pasta ao responsável da frota e ao suporte autorizado. Use perfis Windows separados quando o computador for compartilhado.
7. O responsável da frota deve definir o prazo de guarda conforme a finalidade e as regras da empresa. Revise mensalmente as cópias locais, inclusive Downloads e instalações antigas. Descarte cópias vencidas após confirmar a recuperação de uma cópia válida. O histórico de alterações permanece no banco da conta e nos backups feitos enquanto esses dados existiam. As versões antigas no GitHub continuam no histórico do repositório.
